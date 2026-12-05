"""
Rééchantillonnage de Michaud : comparaison au R (``tests/reference_r/bootstrap_michaud.py``,
identique au vrai R d'après ``tests/test_reference_r.py``), contraintes du profil
conservées, et stabilité.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from investment_calculator.modules.net_returns import NetReturns
from investment_calculator.modules.placement_optimizer import (
    optimize_horizon,
    optimize_horizon_resampled,
    placement_constraints,
)
from investment_calculator.placement_catalog import load_placement_catalog
from tests.reference_r.bootstrap_michaud import r_boot_michaud

FR_2026 = load_placement_catalog("fr-2026")
R_CASE: dict[str, Any] = json.loads(
    (Path(__file__).parent / "reference_r" / "r_outputs.json").read_text(encoding="utf-8")
)["michaud"]
PLACEMENTS = ["cto_actions", "av_fonds_euros", "livret_a"]


def _net_from_annual(returns: np.ndarray) -> NetReturns:
    """GSE++ dont le rendement annualisé à l'horizon d (1, 2, …) vaut returns[:, d-1, :]."""
    horizons = list(range(1, returns.shape[1] + 1))
    h = np.asarray(horizons, dtype=float)[None, :, None]
    return NetReturns(
        multiples=(1.0 + returns) ** h,
        scenario_ids=[f"s{i}" for i in range(returns.shape[0])],
        horizons=horizons,
        placement_ids=PLACEMENTS,
    )


def _free(net: NetReturns):
    # Versements assez faibles pour qu'aucun plafond d'enveloppe ne morde.
    return placement_constraints(FR_2026, PLACEMENTS, total_contributions=1_000.0, n_periods=1)


R_RETURNS = np.asarray(R_CASE["returns"], dtype=float)


@pytest.mark.parametrize("case", R_CASE["cases"][:2], ids=["aversion 8", "aversion 1"])
def test_same_weights_as_r_without_profile_constraints(case: dict[str, Any]) -> None:
    """
    Seul écart voulu avec le R (ADR 0004) : la pénalité porte sur la variance
    du rendement cumulé, λ·H fois la variance annualisée. Le R pénalisait la
    variance annualisée avec λ : on le retrouve avec λ/H à chaque durée H.
    """
    net = _net_from_annual(R_RETURNS)
    expected = np.asarray(case["output"], dtype=float)
    ours = np.column_stack([
        optimize_horizon_resampled(
            net, h, _free(net), n_batches=case["nbboots"], risk_aversion=case["aversion"] / h
        ).weights.to_numpy()
        for h in net.horizons
    ])
    np.testing.assert_allclose(ours, expected, atol=2e-4)


def test_meme_aversion_meme_position_quelle_que_soit_la_duree() -> None:
    """
    Avant l'ADR 0004, λ pénalisait la variance annualisée, qui baisse avec la
    durée : à λ fixe, la part risquée montait avec H. Des rendements i.i.d.
    donnent maintenant à peu près la même répartition à toutes les durées.
    """
    rng = np.random.default_rng(0)
    yearly = np.stack([rng.normal(0.06, 0.15, (4000, 20)), rng.normal(0.02, 0.01, (4000, 20)),
                       np.full((4000, 20), 0.015)], axis=2)
    multiples = np.cumprod(1.0 + yearly, axis=1)
    net = NetReturns(multiples=multiples, scenario_ids=[f"s{i}" for i in range(4000)],
                     horizons=list(range(1, 21)), placement_ids=PLACEMENTS)
    def equity(h: int, aversion: float) -> float:
        return float(optimize_horizon(net, h, _free(net), risk_aversion=aversion)
                     .weights["cto_actions"])

    ours = [equity(h, 3.0) for h in (1, 5, 10, 20)]
    before = [equity(h, 3.0 / h) for h in (1, 5, 10, 20)]  # pénalité de l'ancien calcul
    assert 0.1 < ours[0] < 0.9
    assert max(ours) - min(ours) < 0.2  # reste l'effet de l'annualisation géométrique
    assert before[-1] > 0.95  # avant : tout en actions à 20 ans


def test_r_translation_agrees_on_the_same_case() -> None:
    case = R_CASE["cases"][0]
    ours = r_boot_michaud(R_RETURNS, case["nbboots"], case["aversion"], np.zeros(3))
    np.testing.assert_allclose(ours, case["output"], atol=1e-12)


def test_one_batch_is_plain_markowitz() -> None:
    net = _net_from_annual(R_RETURNS)
    plain = optimize_horizon(net, 1, _free(net), risk_aversion=8.0)
    resampled = optimize_horizon_resampled(net, 1, _free(net), n_batches=1, risk_aversion=8.0)
    np.testing.assert_allclose(resampled.weights, plain.weights, atol=1e-10)


def test_profile_constraints_hold_after_averaging() -> None:
    """Le R ignorait les plafonds : la moyenne des paquets les respecte ici."""
    net = _net_from_annual(R_RETURNS)
    constraints = placement_constraints(
        FR_2026, PLACEMENTS, total_contributions=1_000.0, n_periods=1, max_equity=0.10
    )
    allocation = optimize_horizon_resampled(
        net, 2, constraints, n_batches=4, risk_aversion=1.0
    )
    assert constraints.is_feasible(allocation.weights.to_numpy(), tol=1e-6)
    assert allocation.weights["cto_actions"] <= 0.10 + 1e-6


def test_resampling_diversifies_a_corner_solution() -> None:
    """Aversion faible : Markowitz met tout sur un placement, Michaud répartit."""
    net = _net_from_annual(R_RETURNS)
    plain = optimize_horizon(net, 2, _free(net), risk_aversion=1.0).weights
    resampled = optimize_horizon_resampled(net, 2, _free(net), n_batches=6, risk_aversion=1.0)
    assert plain.max() > 0.999
    assert resampled.weights.max() < plain.max()
    assert (resampled.weights > 1e-3).sum() >= (plain > 1e-3).sum()


@pytest.mark.parametrize("n_batches", [0, 31])
def test_invalid_batch_count_is_refused(n_batches: int) -> None:
    net = _net_from_annual(R_RETURNS)
    with pytest.raises(ValueError, match="paquet"):
        optimize_horizon_resampled(net, 1, _free(net), n_batches=n_batches, risk_aversion=8.0)
