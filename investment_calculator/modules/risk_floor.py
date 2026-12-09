"""
Plancher d'aversion au risque tiré de la gestion pilotée du PER (ADR 0006, section 3).

Sans réallocation, une tranche d'épargne retraite placée pour ``d`` années est
placée ``d`` années avant la retraite. Pour chaque durée, on garde l'aversion de
l'utilisateur λ₀ si sa répartition optimale place déjà la part minimale
d'actifs à faible risque que l'arrêté du 7 août 2019 impose à ce palier ; sinon,
on relève λ, par pas de ``step``, jusqu'au plus petit λ qui la place :

    λ_d = max(λ₀, plus petit λ₀ + k·step dont la répartition à la durée d
              respecte la part minimale du palier de d)

La recherche suppose que la part à faible risque croît avec λ, ce qui est le
cas habituel sans être garanti par la théorie. Le λ rendu satisfait toujours la
part demandée (vérifiée sur la répartition finale), même si un λ plus petit la
satisfaisait aussi.

Si même la répartition de variance minimale (λ infini) ne place pas cette part,
le plancher est hors d'atteinte : λ est relevé jusqu'au plus petit λ dont la
répartition est celle de variance minimale, à ``WEIGHT_TOLERANCE`` près sur
chaque poids (λ_max de la frontière, ADR 0006, section 5), et ``reached`` vaut
``False`` pour que l'écran le signale.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import partial

import pandas as pd

from investment_calculator.modules.net_returns import NetReturns
from investment_calculator.modules.placement_optimizer import (
    WeightConstraints,
    optimize_horizon,
    optimize_horizon_resampled,
)
from investment_calculator.modules.risk_preferences import RetirementGlidePath

logger = logging.getLogger(__name__)

__all__ = ["RiskAversionFloor", "glide_path_floors", "low_risk_share", "plan_weights"]

# Écart de part toléré par le solveur : en deçà, deux parts sont égales.
SHARE_TOLERANCE = 1e-4
# Écart de poids en deçà duquel une répartition est celle de variance minimale.
WEIGHT_TOLERANCE = 1e-2
# Au-delà de ce nombre de doublements de λ, la recherche s'arrête avec une erreur.
MAX_DOUBLINGS = 40


@dataclass(frozen=True)
class RiskAversionFloor:
    """Aversion retenue pour une durée, et la part à faible risque qu'elle donne."""

    horizon: int
    required_share: float
    risk_aversion: float
    low_risk_share: float
    reached: bool
    raised: bool
    weights: pd.Series = field(compare=False, repr=False)


def low_risk_share(weights: pd.Series, glide_path: RetirementGlidePath) -> float:
    """
    Part des poids placée dans les placements classés à faible risque.

    Raises:
        ValueError: un placement n'est pas classé dans ``glide_path``.
    """
    unclassified = sorted(set(weights.index) - glide_path.classified_placements)
    if unclassified:
        raise ValueError(
            f"Placements non classés dans « {glide_path.id} » : {unclassified}. Ajoutez-les "
            "à low_risk_placements, avec leur raison, avant d'appliquer la gestion pilotée."
        )
    return float(weights[[p for p in weights.index if p in glide_path.low_risk_placements]].sum())


def plan_weights(
    net: NetReturns,
    constraints: WeightConstraints,
    n_batches: int | None,
    horizon: int,
    objective: str,
    risk_aversion: float | None,
) -> pd.Series:
    """Poids optimaux du plan à une durée : rééchantillonnés si ``n_batches``."""
    if n_batches is None:
        return optimize_horizon(
            net, horizon, constraints, objective=objective, risk_aversion=risk_aversion
        ).weights
    return optimize_horizon_resampled(
        net, horizon, constraints, n_batches=n_batches, objective=objective,
        risk_aversion=risk_aversion,
    ).weights


def glide_path_floors(
    net: NetReturns,
    constraints: WeightConstraints,
    horizons: Sequence[int],
    *,
    risk_aversion: float,
    glide_path: RetirementGlidePath,
    profile: str,
    step: float = 0.5,
    n_batches: int | None = None,
) -> dict[int, RiskAversionFloor]:
    """
    Aversion de chaque durée : λ₀ (``risk_aversion``), relevé au plancher du
    profil de gestion pilotée ``profile`` si besoin. L'optimisation est celle
    du plan (rééchantillonnée si ``n_batches``) : ``weights`` de chaque
    résultat sont les poids à utiliser, ceux dont la part a été vérifiée.

    Raises:
        ValueError: λ₀ ou ``step`` non strictement positifs, profil inconnu,
            placement non classé.
        OptimizationError: le solveur n'aboutit pas.
    """
    if risk_aversion <= 0 or step <= 0:
        raise ValueError(
            f"λ₀ = {risk_aversion}, pas = {step} : donnez des valeurs strictement positives."
        )

    weights_at = partial(plan_weights, net, constraints, n_batches)

    floors: dict[int, RiskAversionFloor] = {}
    for horizon in horizons:
        floors[horizon] = _floor_for_horizon(
            partial(weights_at, horizon, "mean_variance"),
            partial(weights_at, horizon, "min_volatility", None),
            horizon=horizon, risk_aversion=risk_aversion, step=step,
            glide_path=glide_path, required=glide_path.minimum_low_risk_share(profile, horizon),
        )
    return floors


def _floor_for_horizon(
    weights_at: Callable[[float], pd.Series],
    minimum_variance_weights: Callable[[], pd.Series],
    *,
    horizon: int,
    risk_aversion: float,
    step: float,
    glide_path: RetirementGlidePath,
    required: float,
) -> RiskAversionFloor:
    """Recherche par doublements puis dichotomie sur k, λ = λ₀ + k·step."""
    cache: dict[int, pd.Series] = {}

    def weights(k: int) -> pd.Series:
        if k not in cache:
            cache[k] = weights_at(risk_aversion + k * step)
        return cache[k]

    def share(k: int) -> float:
        return low_risk_share(weights(k), glide_path)

    if share(0) >= required - SHARE_TOLERANCE:
        return RiskAversionFloor(
            horizon, required, risk_aversion, share(0), reached=True, raised=False,
            weights=weights(0),
        )
    minimum_variance = minimum_variance_weights()
    reached = low_risk_share(minimum_variance, glide_path) >= required - SHARE_TOLERANCE

    def enough(k: int) -> bool:
        if reached:
            return share(k) >= required - SHARE_TOLERANCE
        # Hors d'atteinte : on vise la répartition de variance minimale (λ_max).
        return bool((weights(k) - minimum_variance).abs().max() <= WEIGHT_TOLERANCE)

    low, high = 0, 1
    doublings = 0
    while not enough(high):
        low, high = high, 2 * high
        doublings += 1
        if doublings > MAX_DOUBLINGS:
            raise ValueError(
                f"Durée {horizon} : aucun λ jusqu'à {risk_aversion + high * step:.0f} "
                f"n'atteint la part à faible risque de {required:.1%} ni la "
                "répartition de variance minimale. Vérifiez les contraintes de poids "
                "du profil."
            )
    while high - low > 1:
        middle = (low + high) // 2
        if enough(middle):
            high = middle
        else:
            low = middle
    lam = risk_aversion + high * step
    logger.info(
        "Durée %d : λ relevé de %.2f à %.2f (part à faible risque %.3f, minimum %.3f%s)",
        horizon, risk_aversion, lam, share(high), required,
        "" if reached else ", hors d'atteinte",
    )
    return RiskAversionFloor(
        horizon, required, lam, share(high), reached=reached, raised=True,
        weights=weights(high),
    )
