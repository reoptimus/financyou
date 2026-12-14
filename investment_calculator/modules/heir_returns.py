"""
Ce que reçoivent les enfants, par euro placé jusqu'au décès (ADR 0007).

Pendant de GSE++ (:mod:`net_returns`) pour les sommes gardées jusqu'au
dernier âge de la projection. Pour chaque placement, chaque scénario et
chaque durée H, un euro versé au début est suivi comme dans GSE++ (frais
d'entrée, frais annuels, impôt annuel des revenus distribués d'un
compte-titres), puis, au lieu d'être liquidé :

1. aucun impôt de sortie n'est dû : les plus-values sont purgées au décès ;
2. les prélèvements sociaux dus au décès sont retirés des gains des
   enveloppes que le régime désigne (assurance-vie, PEA), si leur règle est
   validée (:func:`estate_tax.load_death_social_contributions`) ;
3. les droits sont retirés au **taux marginal** de l'enveloppe
   (:class:`HeirTaxRates`) : barème de la succession pour tout ce qui n'est
   pas de l'assurance-vie ; pour l'assurance-vie versée avant l'âge limite,
   0 % sous l'abattement par bénéficiaire et le taux de la tranche atteinte
   au-delà. Chaque support d'assurance-vie apparaît donc deux fois : sous
   l'abattement (son identifiant) et au-delà (:func:`beyond_allowance_id`).
   Versée après l'âge limite, l'assurance-vie transmet ses gains sans droits
   et ses primes au taux de la succession.

Le multiple obtenu est l'entrée de Markowitz pour les sommes transmises,
comme le multiple net de GSE++ l'est pour les sommes retirées.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from investment_calculator.modules.estate_tax import (
    DeathSocialContributions,
    InheritanceRules,
)
from investment_calculator.modules.net_returns import (
    NetReturns,
    TaxProfile,
    _distributed_yield,
    _paths,
    distributes_rental_income,
    fund_distribution_rate,
    rental_income_tax_rate,
)
from investment_calculator.modules.placements import entry_fee_rates
from investment_calculator.modules.real_estate_fund import project_distributing
from investment_calculator.modules.transmission import LIFE_INSURANCE_WRAPPER
from investment_calculator.placement_catalog import PlacementCatalog
from investment_calculator.wrapper_allocation import WeightConstraints

logger = logging.getLogger(__name__)

__all__ = [
    "BEYOND_SUFFIX",
    "KNOWN_GAPS",
    "HeirTaxRates",
    "HeirsSetup",
    "allowance_share",
    "expand_constraints",
    "merge_beyond",
    "base_placement",
    "beyond_allowance_id",
    "build_heir_returns",
    "heir_tax_rates",
    "marginal_rate",
]

BEYOND_SUFFIX = "|au-dela"
"""Suffixe du support d'assurance-vie compté au-delà de l'abattement."""

KNOWN_GAPS = [
    "Droits comptés au taux marginal de chaque enveloppe, fixé par les montants que "
    "transmet le plan sans cette optimisation : une répartition très différente "
    "changerait la tranche atteinte.",
    "Abattement de l'assurance-vie converti en versements par la croissance médiane : "
    "dans un bon scénario il est dépassé, dans un mauvais il n'est pas rempli.",
    "Assurance-vie versée après l'âge limite : l'abattement global sur les primes "
    "n'est pas compté (primes taxées au taux de la succession, gains exonérés).",
    "Épargne existante en assurance-vie non déduite de l'abattement disponible.",
    "Sommes transmises optimisées avec l'aversion au risque de départ, sans le plancher "
    "de la gestion pilotée.",
]


@dataclass(frozen=True)
class HeirsSetup:
    """Les héritiers et les règles de la transmission, pour optimiser les sommes transmises."""

    children: int
    parents: int
    age: int
    rules: InheritanceRules
    social: DeathSocialContributions | None
    existing_premiums: dict[str, float]
    real_estate: pd.Series | None = None
    """Valeur nette de la résidence principale et des biens loués à l'horizon,
    en euros de l'époque, indexée par ``scenario_id`` ; ``None`` sans bien."""

    def real_estate_values(self, scenario_ids: Sequence[str]) -> np.ndarray | None:
        """
        :attr:`real_estate` dans l'ordre ``scenario_ids`` du plan.

        Raises:
            ValueError: un scénario du plan n'a pas de valeur immobilière.
        """
        if self.real_estate is None:
            return None
        values = self.real_estate.reindex(list(scenario_ids))
        if values.isna().any():
            raise ValueError(
                "Valeur immobilière absente pour des scénarios du plan : calculez-la sur "
                "les mêmes scénarios que le plan."
            )
        result: np.ndarray = values.to_numpy(dtype=float)
        return result


@dataclass(frozen=True)
class HeirTaxRates:
    """Taux marginaux des droits, et prélèvements sociaux, au décès."""

    estate: float
    """Taux du barème atteint par la part de chaque enfant (hors assurance-vie)."""
    life_insurance_beyond: float
    """Taux du prélèvement sur l'assurance-vie au-delà de l'abattement."""
    social: DeathSocialContributions | None


def marginal_rate(amount: float, brackets: list[dict[str, Any]]) -> float:
    """
    Taux de la tranche qui contient ``amount`` (la première si le montant est
    nul ou négatif : c'est le taux du prochain euro).
    """
    for bracket in brackets:
        upper = bracket.get("upper")
        if upper is None or amount < float(upper):
            return float(bracket["rate"])
    return float(brackets[-1]["rate"])


def heir_tax_rates(
    rules: InheritanceRules,
    social: DeathSocialContributions | None,
    *,
    estate_share: float,
    life_insurance_share: float,
) -> HeirTaxRates:
    """
    Taux marginaux pour un enfant qui reçoit ``estate_share`` de succession et
    ``life_insurance_share`` d'assurance-vie versée avant l'âge limite, d'un
    même parent, en euros d'aujourd'hui.
    """
    return HeirTaxRates(
        estate=marginal_rate(estate_share - rules.allowance_per_child,
                             rules.direct_line_brackets),
        life_insurance_beyond=marginal_rate(
            max(life_insurance_share - rules.before_limit_allowance, 0.0),
            rules.before_limit_brackets,
        ),
        social=social,
    )


def beyond_allowance_id(placement_id: str) -> str:
    """Identifiant du support d'assurance-vie compté au-delà de l'abattement."""
    return placement_id + BEYOND_SUFFIX


def base_placement(placement_id: str) -> str:
    """Placement du catalogue derrière un identifiant de :func:`build_heir_returns`."""
    return placement_id.removesuffix(BEYOND_SUFFIX)


def build_heir_returns(
    gross: pd.DataFrame,
    catalog: PlacementCatalog,
    profile: TaxProfile,
    horizons: list[int],
    rates: HeirTaxRates,
    *,
    first_late_horizon: int | None,
) -> NetReturns:
    """
    Multiples « reçu par les enfants » par (scénario, durée, placement).

    Args:
        gross: GSE+, comme pour :func:`net_returns.build_net_returns`.
        catalog: catalogue des placements.
        profile: situation fiscale (impôt annuel d'un compte-titres, SCPI).
        horizons: durées de détention jusqu'au décès.
        rates: :func:`heir_tax_rates`.
        first_late_horizon: plus longue durée dont le versement tombe à l'âge
            limite de l'assurance-vie ou après (les durées plus courtes ou
            égales sont versées après) ; ``None`` si aucune.

    Returns:
        Les placements de ``gross``, puis un support « au-delà » par support
        d'assurance-vie (:func:`beyond_allowance_id`).
    """
    ordered = gross.sort_index()
    scenario_ids = list(dict.fromkeys(ordered.index.get_level_values(0)))
    n_scenarios = len(scenario_ids)
    n_periods = len(ordered) // n_scenarios
    placement_ids = list(ordered.columns)
    tensor = ordered.to_numpy(dtype=float).reshape(n_scenarios, n_periods, len(placement_ids))
    entry_fees = entry_fee_rates(catalog, placement_ids)
    regime = catalog.regime
    life = [p for p in placement_ids
            if catalog.placement(p)["wrapper"] == LIFE_INSURANCE_WRAPPER]
    columns = placement_ids + [beyond_allowance_id(p) for p in life]
    multiples = np.empty((n_scenarios, len(horizons), len(columns)))
    social = rates.social

    for p, pid in enumerate(placement_ids):
        placement = catalog.placement(pid)
        wrapper = str(placement["wrapper"])
        returns = tensor[:, :, p]
        series = str(placement["support"].get("series")
                     or placement["support"].get("reference_series"))
        if distributes_rental_income(regime, wrapper):
            unit = np.zeros(n_periods + 1)
            unit[0] = 1.0
            position = project_distributing(
                returns, unit, entry_fee=entry_fees[pid],
                distribution_yield=fund_distribution_rate(series),
                income_tax_rate=rental_income_tax_rate(regime, profile),
            )
            for h, horizon in enumerate(horizons):
                multiples[:, h, p] = position.value[:, horizon] * (1.0 - rates.estate)
            continue
        income_yield, income_rate = None, 0.0
        if regime.wrapper(wrapper).get("tax_treatment") == "taxable":
            rule = regime.select_withdrawal_rule(wrapper, holding_years=0.0)
            income_rate = regime.resolve_income_tax_rate(
                rule, taxable_amount=1.0
            ) + regime.resolve_social_rate(rule)
            if placement["support"].get("income", "distributing") == "distributing":
                income_yield = _distributed_yield(series, returns)
        value, basis, _ = _paths(returns, entry_fees[pid], income_yield, income_rate)
        for h, horizon in enumerate(horizons):
            final = value[:, horizon]
            levy = 0.0 if social is None else social.on_gains(wrapper, final, basis[:, horizon])
            kept = final - levy
            if wrapper != LIFE_INSURANCE_WRAPPER:
                multiples[:, h, p] = kept * (1.0 - rates.estate)
                continue
            beyond = columns.index(beyond_allowance_id(pid))
            if first_late_horizon is not None and horizon <= first_late_horizon:
                # Versé après l'âge limite : primes à la succession, gains exonérés.
                premium = np.minimum(kept, basis[:, horizon])
                late = kept - premium * rates.estate
                multiples[:, h, p] = late
                multiples[:, h, beyond] = late
                continue
            multiples[:, h, p] = kept
            multiples[:, h, beyond] = kept * (1.0 - rates.life_insurance_beyond)

    logger.info("Reçu par les enfants : %d placement(s), durées %s, taux succession %.0f %%",
                len(columns), horizons, rates.estate * 100)
    return NetReturns(multiples, scenario_ids, list(horizons), columns)


def allowance_share(
    net: NetReturns,
    kept_amounts: dict[int, float],
    growth_to_todays_euros: dict[int, float],
    capacity: float,
    *,
    late_horizons: set[int],
) -> float:
    """
    Part des sommes transmises qui remplit l'abattement de l'assurance-vie.

    Chaque durée d a ``kept_amounts[d]`` euros versés ; placés dans le support
    d'assurance-vie qui croît le plus (multiple médian), ils vaudraient au
    décès ``kept_amounts[d] × multiple / growth_to_todays_euros[d]`` euros
    d'aujourd'hui. La part s de chaque durée qui, au total, atteint
    ``capacity`` (abattement × enfants × parents) est la borne des supports
    « sous l'abattement ». Les durées versées après l'âge limite ne comptent pas.

    Returns:
        s, entre 0 et 1 (1 : l'abattement ne peut pas être dépassé).
    """
    life = [k for k, pid in enumerate(net.placement_ids)
            if not pid.endswith(BEYOND_SUFFIX) and beyond_allowance_id(pid) in net.placement_ids]
    reach = 0.0
    for h_index, horizon in enumerate(net.horizons):
        if horizon in late_horizons or not life:
            continue
        best = float(np.max(np.median(net.multiples[:, h_index, life], axis=0)))
        reach += kept_amounts.get(horizon, 0.0) * best / growth_to_todays_euros[horizon]
    if reach <= capacity:
        return 1.0
    return capacity / reach


def expand_constraints(
    constraints: WeightConstraints, columns: list[str], share: float,
) -> WeightConstraints:
    """
    Contraintes des placements étendues aux supports « au-delà » (mêmes
    plafonds d'enveloppe et expositions que leur support), avec, si
    ``share < 1``, la borne commune des supports d'assurance-vie sous
    l'abattement.
    """
    names = list(constraints.asset_names)
    source = [names.index(base_placement(c)) for c in columns]
    rows = constraints.a_ub[:, source] if len(constraints.b_ub) else np.zeros((0, len(columns)))
    bounds = list(constraints.b_ub)
    explanation = constraints.explanation
    within = np.array([1.0 if beyond_allowance_id(c) in columns else 0.0 for c in columns])
    if share < 1.0 and within.any():
        rows = np.vstack([rows, within])
        bounds.append(share)
        explanation += (f"Assurance-vie sous l'abattement : {share * 100:.0f} % au plus des "
                        "sommes transmises. ")
    return WeightConstraints(
        asset_names=tuple(columns),
        lower=constraints.lower[source], upper=constraints.upper[source],
        a_ub=rows, b_ub=np.array(bounds), explanation=explanation,
    )


def merge_beyond(weights: pd.DataFrame, placements: list[str]) -> pd.DataFrame:
    """Poids des supports « au-delà » rendus à leur placement du catalogue."""
    merged = weights.groupby([base_placement(str(p)) for p in weights.index]).sum()
    return merged.reindex(placements, fill_value=0.0)
