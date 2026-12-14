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
mêmes scénarios, mêmes versements et même aversion au risque. Le coût pour
les finances publiques (:attr:`ReformEffect.fiscal_cost`) est l'écart d'impôt
espéré payé sur ces placements entre les deux optima.
"""

from __future__ import annotations

import copy
import logging
from collections.abc import Mapping
from dataclasses import dataclass, replace

import numpy as np
import pandas as pd

from investment_calculator.modules.net_returns import TaxProfile, build_net_returns
from investment_calculator.modules.placement_optimizer import (
    optimize_horizon,
    placement_constraints,
)
from investment_calculator.placement_catalog import PlacementCatalog
from investment_calculator.tax_regime import TaxRegime

logger = logging.getLogger(__name__)

__all__ = [
    "KNOWN_GAPS", "ReformEffect", "aggregate_fiscal_cost", "counterfactual_catalog",
    "optimal_allocation", "reform_effect", "wrapper_weights",
]

KNOWN_GAPS = [
    "Épargne existante : les versements déjà faits sur un PEA ne sont pas connus par agent "
    "(l'enquête Patrimoine donne la détention, pas l'encours) ; seuls les versements à "
    "venir comptent contre le plafond, qui mord donc moins souvent que dans la réalité.",
    "Coût budgétaire : impôt et prélèvements sociaux sur les placements de l'épargne du "
    "budget seulement (ni l'épargne existante, ni l'impôt sur le revenu d'activité) ; "
    "sommés en euros courants sur l'horizon, sans actualisation ; agrégés en supposant que "
    "chaque année ressemble à la cohorte tirée (état stationnaire, foyers MEN1 2023), sans "
    "effet de second tour sur les prix ni sur l'épargne.",
    "Comportement : l'agent réoptimise son allocation, pas son montant d'épargne, qui reste "
    "celui de son budget.",
    "Assurance-vie : avec at_wrapper_scale, sa part est cherchée sur une grille de 1 % ; "
    "le nombre de rachats annuels (TaxProfile.withdrawal_years) est un choix de "
    "comportement : pour les agents, la durée de retraite du foyer "
    "(agent_household.retirement_duration, choix de seb du 2026-12-14) ; pendant les "
    "rachats la valeur n'est pas revalorisée ni le seuil de primes réduit par le capital "
    "remboursé (impôt surestimé).",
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
    expected_tax_base: float
    expected_tax_reform: float

    @property
    def gain(self) -> float:
        """Gain d'équivalent certain annualisé dû à la réforme (0,001 = 10 pb)."""
        return self.certainty_equivalent_reform - self.certainty_equivalent_base

    @property
    def fiscal_cost(self) -> float:
        """
        Recette publique perdue par la réforme sur l'horizon, en euros courants
        (négatif : recette gagnée). Impôt espéré sous la référence moins impôt
        espéré sous la réforme.
        """
        return self.expected_tax_base - self.expected_tax_reform


# Grille de la part de l'enveloppe dont l'impôt dépend du montant (paramètres
# numériques, pas des hypothèses) : pas de 5 % des versements, puis de 1 % autour
# du meilleur point.
_SCALE_COARSE_STEP = 0.05
_SCALE_FINE_STEP = 0.01


def _solve(gross: pd.DataFrame, catalog: PlacementCatalog, profile: TaxProfile,
           horizon: int, total: float, risk_aversion: float,
           fixed_share: tuple[str, float] | None = None) -> tuple[pd.Series, float, float]:
    net = build_net_returns(gross, catalog, profile, [horizon])
    constraints = placement_constraints(catalog, net.placement_ids, total_contributions=total,
                                        n_periods=horizon)
    if fixed_share is not None:
        wrapper, share = fixed_share
        row = np.array([float(catalog.placement(pid)["wrapper"] == wrapper)
                        for pid in net.placement_ids])
        constraints = replace(constraints,
                              a_ub=np.vstack([constraints.a_ub.reshape(-1, len(row)),
                                              row, -row]),
                              b_ub=np.concatenate([constraints.b_ub, [share, -share]]))
    best = optimize_horizon(net, horizon, constraints, objective="mean_variance",
                            risk_aversion=risk_aversion)
    ce = best.expected_return - 0.5 * risk_aversion * horizon * best.volatility**2
    assert net.taxes_paid is not None  # rempli par build_net_returns
    tax_per_euro = pd.Series(net.taxes_paid[:, 0, :].mean(axis=0), index=net.placement_ids)
    weights = best.weights.reindex(net.placement_ids, fill_value=0.0)
    return best.weights, ce, float(total * (weights * tax_per_euro).sum())


def wrapper_weights(catalog: PlacementCatalog, weights: pd.Series) -> pd.Series:
    """Poids de chaque enveloppe : somme des poids de ses placements."""
    wrappers = [catalog.placement(str(pid))["wrapper"] for pid in weights.index]
    return weights.groupby(wrappers).sum()


def scale_dependent_wrappers(catalog: PlacementCatalog) -> list[str]:
    """
    Enveloppes dont l'impôt par euro dépend du montant placé : un abattement en
    euros ou un seuil de primes dans leurs règles de retrait (assurance-vie).
    """
    found = []
    for wrapper in catalog.regime.document["wrappers"]:
        rules = wrapper.get("withdrawal_rules") or []
        if any("allowance" in r or "premiums_paid" in (r.get("when") or {}) for r in rules):
            found.append(str(wrapper["id"]))
    return found


def optimal_allocation(gross: pd.DataFrame, catalog: PlacementCatalog, profile: TaxProfile,
                       horizon: int, total: float, risk_aversion: float,
                       at_wrapper_scale: bool) -> tuple[pd.Series, float, float]:
    """
    Optimum moyenne-variance d'un agent : poids, équivalent certain annualisé,
    impôt espéré sur l'horizon (euros). Voir :func:`reform_effect` pour
    ``at_wrapper_scale``.

    Raises:
        NotImplementedError: ``at_wrapper_scale`` avec plus d'une enveloppe dont
            l'impôt dépend du montant placé.
    """
    if not at_wrapper_scale:
        return _solve(gross, catalog, profile, horizon, total, risk_aversion)
    held = {str(catalog.placement(str(pid))["wrapper"]) for pid in gross.columns}
    scaled = [w for w in scale_dependent_wrappers(catalog) if w in held]
    if not scaled:
        return _solve(gross, catalog, profile, horizon, total, risk_aversion)
    if len(scaled) > 1:
        raise NotImplementedError(
            f"Plusieurs enveloppes dont l'impôt dépend du montant placé ({scaled}) : la "
            "recherche de leur part n'est faite que pour une seule. Retirez les autres "
            "placements de GSE+ ou évaluez sans at_wrapper_scale."
        )
    wrapper = scaled[0]
    results: dict[float, tuple[pd.Series, float, float]] = {}

    def at(share: float) -> tuple[pd.Series, float, float]:
        share = round(min(max(share, 0.0), 1.0), 6)
        if share not in results:
            amount = max(share, _SCALE_FINE_STEP) * total
            results[share] = _solve(
                gross, catalog, replace(profile, wrapper_amounts={wrapper: amount}),
                horizon, total, risk_aversion, fixed_share=(wrapper, share))
        return results[share]

    def best() -> float:
        return max(results, key=lambda k: results[k][1])

    for k in range(round(1 / _SCALE_COARSE_STEP) + 1):
        at(k * _SCALE_COARSE_STEP)
    centre = best()
    for k in range(-4, 5):
        at(centre + k * _SCALE_FINE_STEP)
    return results[best()]


def reform_effect(gross: pd.DataFrame, base: PlacementCatalog, reform: PlacementCatalog,
                  profile: TaxProfile, *, horizon: int, total_contributions: float,
                  risk_aversion: float, at_wrapper_scale: bool = False) -> ReformEffect:
    """
    Optimum moyenne-variance (λ = ``risk_aversion``, ADR 0004) d'un agent sous
    les deux régimes, à mêmes scénarios (``gross``, GSE+) et mêmes versements.

    ``total_contributions`` fixe les plafonds d'enveloppe. Par défaut,
    ``profile.invested_amount`` fixe la part des gains couverte par les
    abattements, comme si chaque placement recevait ce montant. Avec
    ``at_wrapper_scale``, l'enveloppe dont l'impôt dépend du montant placé
    (assurance-vie : abattement annuel, seuil de primes) est évaluée au montant
    qu'elle reçoit : sa part s est cherchée sur une grille (pas de 5 %, puis
    1 % autour du meilleur point), chaque point imposant ``part = s`` et
    évaluant l'impôt sur ``s × total_contributions`` ; l'optimum retenu est
    celui de meilleur équivalent certain. Un point fixe simple ne converge pas :
    l'optimum moyenne-variance saute d'une part nulle à une part pleine.
    """
    w_base, ce_base, tax_base = optimal_allocation(gross, base, profile, horizon,
                                         total_contributions, risk_aversion,
                                         at_wrapper_scale)
    w_reform, ce_reform, tax_reform = optimal_allocation(gross, reform, profile, horizon,
                                               total_contributions, risk_aversion,
                                               at_wrapper_scale)
    return ReformEffect(horizon=horizon, total_contributions=total_contributions,
                        weights_base=w_base, weights_reform=w_reform,
                        certainty_equivalent_base=ce_base,
                        certainty_equivalent_reform=ce_reform,
                        expected_tax_base=tax_base, expected_tax_reform=tax_reform)


def aggregate_fiscal_cost(costs: pd.DataFrame, households: pd.Series) -> pd.DataFrame:
    """
    Coût budgétaire annuel par CSP, en euros, à partir des coûts par foyer tiré.

    Args:
        costs: une ligne par foyer tiré (y compris ceux qui n'épargnent pas, à
            coût nul), colonnes ``csp``, ``horizon`` et une colonne de coût sur
            l'horizon (:attr:`ReformEffect.fiscal_cost`) par variante.
        households: nombre de foyers par CSP (personne de référence), par
            exemple :func:`agent_household.household_counts`.

    Returns:
        Par CSP et par variante : coût moyen par foyer et par an (coût sur
        l'horizon divisé par l'horizon), multiplié par le nombre de foyers de
        la CSP ; une ligne ``total``. Voir ``KNOWN_GAPS`` pour la portée.

    Raises:
        KeyError: CSP tirée absente de ``households``.
    """
    missing = sorted(set(costs["csp"]) - set(households.index))
    if missing:
        raise KeyError(f"CSP {missing} sans effectif de foyers : complétez ``households``.")
    variants = [c for c in costs.columns if c not in ("csp", "horizon", "agent")]
    per_year = costs[variants].div(costs["horizon"], axis=0).fillna(0.0)
    per_year["csp"] = costs["csp"]
    mean = per_year.groupby("csp")[variants].mean()
    total = mean.mul(households.reindex(mean.index), axis=0)
    total.loc["total"] = total.sum()
    return total
