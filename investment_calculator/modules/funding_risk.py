"""
Aversion relevée selon l'enjeu d'un projet (ADR 0006, section 4).

Un projet peut demander à être financé dans une part donnée des scénarios
(``Project.funding_probability`` : 95 % pour un projet indispensable, par
exemple). L'année où l'on retire de l'argent pour le payer, les tranches
retirées doivent valoir, après impôt, au moins le montant retiré dans cette part
des scénarios.

Pour cela, les tranches retirées cette année-là reçoivent leur propre
répartition : celle de leur durée à l'aversion

    λ_t = max(λ_d, λ_E),   λ_E = λ₀ + k·step

où λ_d est l'aversion de la durée (λ₀, ou le plancher de la gestion pilotée,
:mod:`risk_floor`) et λ_E le plus petit relèvement qui atteint la probabilité
demandée. La recherche procède par doublements de k puis par dichotomie : elle
suppose que la probabilité croît avec λ, et le λ rendu l'atteint toujours.

Relever λ ne sert pas toujours : si la valeur médiane du retrait est sous son
montant, moins de risque **baisse** la probabilité. Si même la répartition de
variance minimale ne l'atteint pas, la répartition de la durée est gardée et
``reached`` vaut ``False`` : l'écran dit que le projet n'est financé que dans
``funded_share`` des cas.

Une année où l'épargne de l'année suffit à payer le projet, aucune tranche
n'est retirée : il n'y a rien à relever, et le projet n'apparaît pas ici.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from investment_calculator.modules.capital_tranches import Tranche
from investment_calculator.modules.household_cash_flow import Project, project_flows
from investment_calculator.modules.net_returns import TaxProfile
from investment_calculator.modules.tranche_simulation import withdrawal_net_value
from investment_calculator.placement_catalog import PlacementCatalog

logger = logging.getLogger(__name__)

__all__ = ["FundingRequirement", "funding_floors", "funding_targets"]

# Écart de poids en deçà duquel une répartition est celle de variance minimale.
WEIGHT_TOLERANCE = 1e-2
# Au-delà de ce nombre de doublements de λ, la recherche s'arrête avec une erreur.
MAX_DOUBLINGS = 40


@dataclass(frozen=True)
class FundingRequirement:
    """Financement exigé d'un retrait, et l'aversion retenue pour l'atteindre."""

    year: int
    projects: tuple[str, ...]
    amount: float
    required_probability: float
    risk_aversion: float | None  # λ_E retenu ; None : aucun relèvement
    funded_share: float  # avec la répartition retenue
    best_share: float  # la meilleure part trouvée par la recherche
    reached: bool
    weights: pd.DataFrame = field(compare=False, repr=False)  # poids par durée


def funding_targets(
    projects: Sequence[Project], horizon: int
) -> dict[int, tuple[float, tuple[str, ...]]]:
    """
    Probabilité exigée pour chaque année où un projet demande un financement :
    la plus forte des probabilités des projets qui paient cette année-là, avec
    leurs noms.
    """
    targets: dict[int, tuple[float, tuple[str, ...]]] = {}
    for project in projects:
        if project.funding_probability is None:
            continue
        for year in np.flatnonzero(project_flows(project, horizon) > 0):
            probability, names = targets.get(int(year), (0.0, ()))
            targets[int(year)] = (
                max(probability, project.funding_probability), (*names, project.name)
            )
    return targets


def funding_floors(
    gross: pd.DataFrame,
    catalog: PlacementCatalog,
    profile: TaxProfile,
    tranches: Sequence[Tranche],
    targets: Mapping[int, tuple[float, tuple[str, ...]]],
    *,
    weights_by_horizon: pd.DataFrame,
    risk_aversion_by_horizon: Mapping[int, float],
    base_risk_aversion: float,
    weights_at: Callable[[int, str, float | None], pd.Series],
    step: float = 0.5,
) -> dict[int, FundingRequirement]:
    """
    Répartition propre à chaque retrait qui finance un projet exigeant.

    Args:
        gross, catalog, profile, tranches: ceux du plan.
        targets: :func:`funding_targets`.
        weights_by_horizon: poids du plan par durée.
        risk_aversion_by_horizon: aversion λ_d de chaque durée de ces poids.
        base_risk_aversion: λ₀, point de départ de λ_E.
        weights_at: ``(durée, objectif, λ) -> poids``, l'optimiseur du plan
            (:func:`risk_floor.plan_weights`).

    Raises:
        ValueError: ``step`` non strictement positif, ou recherche sans fin.
    """
    if step <= 0:
        raise ValueError(f"Pas de {step} : donnez un pas strictement positif.")
    results: dict[int, FundingRequirement] = {}
    for year, (probability, names) in sorted(targets.items()):
        group = [t for t in tranches if t.withdrawal_year == year and t.duration > 0]
        if not group:
            continue
        results[year] = _funding_for_year(
            gross, catalog, profile, group, year, probability, names,
            weights_by_horizon=weights_by_horizon,
            risk_aversion_by_horizon=risk_aversion_by_horizon,
            base_risk_aversion=base_risk_aversion, weights_at=weights_at, step=step,
        )
    return results


def _funding_for_year(
    gross: pd.DataFrame,
    catalog: PlacementCatalog,
    profile: TaxProfile,
    group: Sequence[Tranche],
    year: int,
    probability: float,
    names: tuple[str, ...],
    *,
    weights_by_horizon: pd.DataFrame,
    risk_aversion_by_horizon: Mapping[int, float],
    base_risk_aversion: float,
    weights_at: Callable[[int, str, float | None], pd.Series],
    step: float,
) -> FundingRequirement:
    amount = float(sum(t.amount for t in group))
    durations = sorted({t.duration for t in group})
    optimized: dict[tuple[int, float], pd.Series] = {}

    def weights(k: int) -> pd.DataFrame:
        lam = base_risk_aversion + k * step
        columns = {}
        for d in durations:
            if lam <= risk_aversion_by_horizon[d]:
                columns[d] = weights_by_horizon[d]
                continue
            if (d, lam) not in optimized:
                optimized[(d, lam)] = weights_at(d, "mean_variance", lam)
            columns[d] = optimized[(d, lam)]
        return pd.DataFrame(columns)

    shares: dict[int, float] = {}

    def funded(k: int) -> float:
        if k not in shares:
            net = withdrawal_net_value(gross, catalog, profile, group, weights(k))
            shares[k] = float((net >= amount - 1e-9).mean())
        return shares[k]

    def result(k: int | None, reached: bool) -> FundingRequirement:
        kept = 0 if k is None else k
        return FundingRequirement(
            year=year, projects=names, amount=amount, required_probability=probability,
            risk_aversion=None if k is None else base_risk_aversion + k * step,
            funded_share=funded(kept), best_share=max(shares.values()), reached=reached,
            weights=weights(kept),
        )

    if funded(0) >= probability:
        return result(None, reached=True)
    minimum_variance = pd.DataFrame(
        {d: weights_at(d, "min_volatility", None) for d in durations}
    )

    def converged(k: int) -> bool:
        gap = (weights(k) - minimum_variance).abs().to_numpy().max()
        return bool(gap <= WEIGHT_TOLERANCE)

    low, high = 0, 1
    doublings = 0
    while funded(high) < probability:
        if converged(high):
            logger.info(
                "Retrait de l'année %d (%s) : financé dans %.1f %% des scénarios au mieux, "
                "%.1f %% demandés.", year, ", ".join(names), 100 * max(shares.values()),
                100 * probability,
            )
            return result(None, reached=False)
        low, high = high, 2 * high
        doublings += 1
        if doublings > MAX_DOUBLINGS:
            raise ValueError(
                f"Retrait de l'année {year} : la recherche de λ ne converge pas. Vérifiez "
                "les contraintes de poids du profil."
            )
    while high - low > 1:
        middle = (low + high) // 2
        if funded(middle) >= probability:
            high = middle
        else:
            low = middle
    return result(high, reached=True)
