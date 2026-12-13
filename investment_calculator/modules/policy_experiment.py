"""
Expériences de politique fiscale : un régime contrefactuel, et la réponse d'un
agent FinancYou à ce régime.

Une réforme n'est pas un millésime : elle ne passe pas par un fichier de
``tax_regimes/`` (qu'on ne modifie jamais) ni par le chargeur, qui refuse un
régime non validé. Elle se construit en mémoire à partir d'un régime validé,
par :func:`counterfactual_catalog`, et son identifiant le dit
(``fr-2026+reforme:<label>``). Les valeurs de la réforme sont des choix
d'expérience de l'appelant, pas des valeurs réglementaires.

La réponse d'un agent (:func:`reform_effect`) est l'écart d'équivalent certain
entre l'optimum sous le régime de référence et l'optimum sous la réforme, à
mêmes scénarios, mêmes versements et même aversion au risque.
"""

from __future__ import annotations

import copy
import logging
from collections.abc import Mapping
from dataclasses import dataclass, replace

import pandas as pd

from investment_calculator.modules.net_returns import TaxProfile, build_net_returns
from investment_calculator.modules.placement_optimizer import (
    optimize_horizon,
    placement_constraints,
)
from investment_calculator.placement_catalog import PlacementCatalog
from investment_calculator.tax_regime import TaxRegime

logger = logging.getLogger(__name__)

__all__ = ["KNOWN_GAPS", "ReformEffect", "counterfactual_catalog", "reform_effect"]

KNOWN_GAPS = [
    "Épargne existante : les versements déjà faits sur un PEA ne sont pas connus par agent "
    "(l'enquête Patrimoine donne la détention, pas l'encours) ; reform_effect les accepte "
    "(existing_contributions) mais run_reform_experiment les suppose nuls, faute de "
    "source : le plafond y mord donc moins souvent que dans la réalité.",
    "Coût budgétaire de la réforme non calculé : seul le gain des ménages, en équivalent "
    "certain, est mesuré.",
    "Comportement : l'agent réoptimise son allocation, pas son montant d'épargne, qui reste "
    "celui de son budget.",
]


def counterfactual_catalog(
    catalog: PlacementCatalog,
    label: str,
    *,
    contribution_limits: Mapping[str, float | None] | None = None,
    allowance_factors: Mapping[str, float] | None = None,
) -> PlacementCatalog:
    """
    Le catalogue ``catalog`` sous un régime fiscal réformé, en mémoire.

    Args:
        label: nom court de la réforme, repris dans l'identifiant du régime.
        contribution_limits: nouveau plafond de versement par enveloppe
            (``{"pea": 300000}``) ; ``None`` supprime le plafond.
        allowance_factors: facteur appliqué aux abattements de retrait d'une
            enveloppe (``{"assurance_vie": 0.5}``), seul et couple.

    Raises:
        KeyError: enveloppe absente du régime, ou sans abattement à modifier.
        ValueError: facteur négatif ou plafond non positif.
    """
    document = copy.deepcopy(catalog.regime.document)
    wrappers = {w["id"]: w for w in document["wrappers"]}
    for wrapper_id, limit in (contribution_limits or {}).items():
        if wrapper_id not in wrappers:
            raise KeyError(f"Enveloppe {wrapper_id!r} absente du régime {catalog.regime.id} : "
                           f"choisissez parmi {sorted(wrappers)}.")
        if limit is not None and limit <= 0:
            raise ValueError(f"Plafond {limit} pour {wrapper_id} : donnez un montant positif, "
                             "ou None pour le supprimer.")
        wrappers[wrapper_id]["contribution_limit"] = limit
    for wrapper_id, factor in (allowance_factors or {}).items():
        if wrapper_id not in wrappers:
            raise KeyError(f"Enveloppe {wrapper_id!r} absente du régime {catalog.regime.id}.")
        if factor < 0:
            raise ValueError(f"Facteur {factor} sur l'abattement de {wrapper_id} : donnez un "
                             "facteur positif ou nul.")
        rules = [r for r in wrappers[wrapper_id].get("withdrawal_rules", []) if "allowance" in r]
        if not rules:
            raise KeyError(f"L'enveloppe {wrapper_id!r} n'a pas d'abattement de retrait.")
        for rule in rules:
            for key in ("amount_single", "amount_couple"):
                rule["allowance"][key] = rule["allowance"][key] * factor
    document["id"] = f"{catalog.regime.id}+reforme:{label}"
    regime = TaxRegime(document=document, source=catalog.regime.source)
    logger.info("Régime contrefactuel %s construit", document["id"])
    return replace(catalog, regime=regime)


@dataclass(frozen=True)
class ReformEffect:
    """Optimum d'un agent sous le régime de référence et sous la réforme."""

    horizon: int
    total_contributions: float
    weights_base: pd.Series
    weights_reform: pd.Series
    certainty_equivalent_base: float
    certainty_equivalent_reform: float

    @property
    def gain(self) -> float:
        """Gain d'équivalent certain annualisé dû à la réforme (0,001 = 10 pb)."""
        return self.certainty_equivalent_reform - self.certainty_equivalent_base


def _optimum(gross: pd.DataFrame, catalog: PlacementCatalog, profile: TaxProfile,
             horizon: int, total: float, risk_aversion: float,
             existing: Mapping[str, float] | None) -> tuple[pd.Series, float]:
    net = build_net_returns(gross, catalog, profile, [horizon])
    constraints = placement_constraints(catalog, net.placement_ids, total_contributions=total,
                                        n_periods=horizon, existing_contributions=existing)
    best = optimize_horizon(net, horizon, constraints, objective="mean_variance",
                            risk_aversion=risk_aversion)
    ce = best.expected_return - 0.5 * risk_aversion * horizon * best.volatility**2
    return best.weights, ce


def reform_effect(gross: pd.DataFrame, base: PlacementCatalog, reform: PlacementCatalog,
                  profile: TaxProfile, *, horizon: int, total_contributions: float,
                  risk_aversion: float,
                  existing_contributions: Mapping[str, float] | None = None) -> ReformEffect:
    """
    Optimum moyenne-variance (λ = ``risk_aversion``, ADR 0004) d'un agent sous
    les deux régimes, à mêmes scénarios (``gross``, GSE+) et mêmes versements.

    ``profile.invested_amount`` fixe la part des gains couverte par les
    abattements ; ``total_contributions`` les plafonds d'enveloppe.
    ``existing_contributions`` (``{"pea": 40000}``) : versements déjà faits par
    enveloppe, imputés sur les plafonds à vie sous les deux régimes ; absent,
    ils sont supposés nuls (voir ``KNOWN_GAPS``).

    Raises:
        ValueError: versement existant négatif.
    """
    for wrapper_id, paid in (existing_contributions or {}).items():
        if paid < 0:
            raise ValueError(f"Versements existants {paid} sur {wrapper_id} : donnez un montant "
                             "positif ou nul.")
    w_base, ce_base = _optimum(gross, base, profile, horizon, total_contributions,
                               risk_aversion, existing_contributions)
    w_reform, ce_reform = _optimum(gross, reform, profile, horizon, total_contributions,
                                   risk_aversion, existing_contributions)
    return ReformEffect(horizon=horizon, total_contributions=total_contributions,
                        weights_base=w_base, weights_reform=w_reform,
                        certainty_equivalent_base=ce_base,
                        certainty_equivalent_reform=ce_reform)
