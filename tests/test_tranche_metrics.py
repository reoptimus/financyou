"""
Cascade et rendement interne d'un plan par tranches.
"""

from __future__ import annotations

import numpy as np
import pytest

from investment_calculator.modules.capital_tranches import split_into_tranches
from investment_calculator.modules.tranche_metrics import (
    internal_rates_of_return,
    tranche_waterfall,
)
from investment_calculator.modules.tranche_simulation import plan_horizons, simulate_tranche_plan
from investment_calculator.modules.wealth_simulation import Holding
from tests.test_tranche_simulation import FR_2026, PROFILE, _gross, _same_weights

CURVE = [20_000.0, 25_000.0, 30_000.0, 12_000.0, 15_000.0, 18_000.0, 21_000.0]


def test_la_cascade_se_referme_sur_le_patrimoine_net() -> None:
    gross = _gross()
    without_fees = gross  # GSE+ synthétique : ses rendements n'ont pas de frais annuels
    tranches = split_into_tranches(CURVE)
    weights = _same_weights(plan_horizons(tranches), pea_actions=0.5, av_uc_actions=0.3,
                            cto_actions=0.2)
    holding = Holding("pea_actions", value=10_000.0, contributions=8_000.0, years_held=2.0)
    waterfall = tranche_waterfall(gross, without_fees, FR_2026, PROFILE, tranches, weights,
                                  (holding,))
    total = sum(amount for _, amount in waterfall.as_steps())
    assert total == pytest.approx(waterfall.net_wealth, rel=1e-12)
    assert waterfall.projects == pytest.approx(18_000.0)
    assert waterfall.contributions == pytest.approx(20_000.0 + 5_000.0 + 5_000.0 + 3_000.0 * 3)
    assert waterfall.fees > 0 and waterfall.exit_tax > 0


def test_le_rendement_interne_du_livret_a_vaut_son_taux() -> None:
    # Tout en Livret A à 2 %, sans frais ni impôt : chaque euro rapporte 2 % par an,
    # retraits compris.
    gross = _gross()
    tranches = split_into_tranches(CURVE)
    weights = _same_weights(plan_horizons(tranches), livret_a=1.0)
    plan = simulate_tranche_plan(gross, FR_2026, PROFILE, tranches, weights)
    np.testing.assert_allclose(internal_rates_of_return(plan, tranches), 0.02, atol=1e-9)
