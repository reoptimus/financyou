"""
Pouvoir d'achat : patrimoine projeté exprimé en euros d'aujourd'hui.

Le générateur de scénarios simule l'inflation année par année ; les montants
du plan par tranches sont, eux, en euros courants (les euros de chaque année
future). Un montant de l'année ``t`` se ramène en euros d'aujourd'hui en le
divisant par l'indice des prix cumulé de **son propre scénario** jusqu'à
``t`` : jamais par une inflation moyenne, qui effacerait la dispersion du
pouvoir d'achat entre scénarios.

Ce module ne contient aucune hypothèse : l'inflation est celle des scénarios,
elle-même tirée des hypothèses de marché (``market_assumptions``).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import TYPE_CHECKING

import numpy as np
import pandas as pd

if TYPE_CHECKING:
    from investment_calculator.modules.net_returns import NetReturns

logger = logging.getLogger(__name__)

__all__ = [
    "CASH",
    "PURCHASING_POWER_GAPS",
    "deflate_paid_in",
    "price_index",
    "real_values",
    "wealth_statistics",
]

# Colonne de :func:`real_values` pour l'argent gardé sans placement.
CASH = "cash"

# Limites de l'expression en euros d'aujourd'hui, affichées avec elle.
PURCHASING_POWER_GAPS = [
    "Euros d'aujourd'hui : l'inflation de chaque année est tirée indépendamment de "
    "celle de l'année précédente (sans persistance). Une inflation durablement haute "
    "ou basse n'est donc pas simulée, et l'écart de pouvoir d'achat entre scénarios "
    "à long terme est probablement sous-estimé.",
    "Revenus, dépenses, loyers, biens et projets saisis suivent l'inflation moyenne "
    "des hypothèses de marché, la même dans tous les scénarios : dans un scénario "
    "d'inflation forte, ils montent moins vite que les prix simulés, et l'inverse.",
]


def price_index(
    scenarios: pd.DataFrame, scenario_ids: Sequence[str], horizon: int
) -> np.ndarray:
    """
    Indice des prix cumulé de chaque scénario, de l'année 0 à l'horizon.

    L'inflation de la période ``k`` (colonne ``time_period`` égale à ``k``)
    couvre l'année ``]k-1, k]`` ; l'indice vaut 1 à l'année 0 et
    ``(1 + i_1) × … × (1 + i_t)`` à l'année ``t``.

    Args:
        scenarios: scénarios du générateur, colonnes ``scenario_id``,
            ``time_period`` et ``inflation``, pas annuel.
        scenario_ids: ordre des lignes voulu (celui des trajectoires du plan).
        horizon: dernière année, en années.

    Returns:
        Tableau ``[scénarios, horizon + 1]``.

    Raises:
        ValueError: colonne manquante, pas non annuel, années ou scénarios absents.
    """
    missing = {"scenario_id", "time_period", "inflation"} - set(scenarios.columns)
    if missing:
        raise ValueError(
            f"Scénarios sans les colonnes {sorted(missing)} : l'inflation simulée est "
            "nécessaire pour exprimer les montants en euros d'aujourd'hui. Générez les "
            "scénarios avec ScenarioGenerator."
        )
    table = scenarios.pivot(index="scenario_id", columns="time_period", values="inflation")
    years = [float(t) for t in range(1, horizon + 1)]
    absent_years = [t for t in years if t not in table.columns]
    if absent_years:
        raise ValueError(
            f"Inflation absente pour les années {absent_years[:5]} : les scénarios "
            f"doivent avoir un pas annuel et couvrir {horizon} ans. Générez-les avec "
            "timestep = 1 sur l'horizon de la projection."
        )
    absent_ids = [s for s in scenario_ids if s not in table.index]
    if absent_ids:
        raise ValueError(
            f"Scénarios {absent_ids[:5]} absents des scénarios économiques : le plan et "
            "l'inflation doivent venir du même tirage."
        )
    rates = table.loc[list(scenario_ids), years].to_numpy(dtype=float)
    if (rates <= -1).any():
        raise ValueError(
            "Inflation inférieure ou égale à -100 % dans un scénario : l'indice des prix "
            "deviendrait nul ou négatif. Vérifiez les hypothèses d'inflation."
        )
    index = np.ones((len(scenario_ids), horizon + 1))
    index[:, 1:] = np.cumprod(1.0 + rates, axis=1)
    return index


def wealth_statistics(net: np.ndarray) -> dict[str, object]:
    """
    Statistiques d'un patrimoine à l'horizon, un montant par scénario : les
    mêmes clés que :meth:`TranchePlanSimulation.statistics` pour le patrimoine.
    """
    values = np.asarray(net, dtype=float)
    tail = values[values <= np.percentile(values, 5)]
    return {
        "mean_terminal_wealth": float(values.mean()),
        "median_terminal_wealth": float(np.median(values)),
        "std_terminal_wealth": float(values.std()),
        "percentiles": {str(q): float(np.percentile(values, q)) for q in (5, 25, 50, 75, 95)},
        "var_95": float(np.percentile(values, 5)),
        "cvar_95": float(tail.mean()),
    }


def deflate_paid_in(paid: Sequence[float] | np.ndarray, index: np.ndarray) -> np.ndarray:
    """
    Montants versés cumulés, en euros d'aujourd'hui, médiane des scénarios.

    Chaque versement (variation d'une année à l'autre, la première valeur
    comprise) est divisé par l'indice des prix de son année, puis cumulé.

    Args:
        paid: montants versés cumulés en euros courants, années 0 à l'horizon.
        index: :func:`price_index`, ``[scénarios, années]``.
    """
    values = np.asarray(paid, dtype=float)
    if values.size != index.shape[1]:
        raise ValueError(
            f"{values.size} années de versements pour un indice des prix de "
            f"{index.shape[1]} années : les deux doivent couvrir l'année 0 à l'horizon."
        )
    increments = np.diff(values, prepend=0.0)
    return np.asarray(np.median(np.cumsum(increments / index, axis=1), axis=0))


def real_values(net: NetReturns, scenarios: pd.DataFrame, horizon: int) -> pd.DataFrame:
    """
    Ce que devient un euro d'aujourd'hui placé ``horizon`` ans, net de frais et
    d'impôts, en euros d'aujourd'hui : multiple net de chaque placement divisé
    par l'indice des prix de son scénario. La colonne :data:`CASH` est l'euro
    gardé sans placement : il ne vaut plus que ``1 / indice``.

    Une valeur sous 1 est une perte de pouvoir d'achat.

    Args:
        net: GSE++ (:func:`net_returns.build_net_returns`), qui doit contenir
            ``horizon``.
        scenarios: les scénarios qui ont produit ``net``, avec leur inflation.
        horizon: durée de détention, en années.

    Returns:
        Une ligne par scénario, une colonne par placement, plus :data:`CASH`.
    """
    index = price_index(scenarios, net.scenario_ids, horizon)[:, -1]
    multiples = net.annualized(horizon).add(1.0).pow(horizon)
    values = multiples.div(index, axis=0)
    values[CASH] = 1.0 / index
    return values
