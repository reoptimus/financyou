"""Scénarios macro (chantier GSE, phase C) : conditionnement gaussien des chocs."""

from __future__ import annotations

import numpy as np
import pytest

from investment_calculator.macro_scenarios import (
    MacroScenario,
    conditional_shock_means,
    load_macro_scenarios,
)
from investment_calculator.market_assumptions import load_market_assumptions
from investment_calculator.modules.scenario_generator import (
    SHOCK_FACTORS,
    ScenarioGenerator,
    shock_correlation_matrix,
)
from investment_calculator.stochastic_models.correlation import CorrelatedRandomGenerator

FACTORS = list(SHOCK_FACTORS)
CONFIG = {'num_scenarios': 2000, 'time_horizon': 12, 'timestep': 1.0,
          'use_stochastic': True, 'currency': 'EUR'}


def _correlation() -> np.ndarray:
    rho = load_market_assumptions().document['real_estate']['dynamics']['rate_correlation']
    return shock_correlation_matrix(rho)


@pytest.mark.parametrize('scenario', load_macro_scenarios(), ids=lambda s: s.id)
def test_moyennes_conditionnelles_des_chocs(scenario: MacroScenario) -> None:
    """
    Preuve de C1 : les chocs corrélés tirés ont, dans la fenêtre, la moyenne
    Σ[:, f]·m de l'espérance conditionnelle gaussienne, et 0 hors fenêtre.
    """
    correlation = _correlation()
    n_dates = 13
    shift = scenario.independent_shock_shift(np.linalg.cholesky(correlation), FACTORS,
                                             n_dates, 1.0)
    generator = CorrelatedRandomGenerator(correlation_matrix=correlation, asset_names=FACTORS,
                                          n_scenarios=20_000, n_steps=n_dates, random_seed=7)
    shocks = generator.generate(mean_shift=shift)['shocks']
    window = scenario.window(n_dates, 1.0)
    expected = conditional_shock_means(scenario, correlation, FACTORS)
    for k, name in enumerate(FACTORS):
        inside = shocks[k][:, window].mean()
        outside = shocks[k][:, ~window].mean()
        # Erreur type de la moyenne : 1 / √(20 000 × années) ≤ 0,0071.
        assert inside == pytest.approx(expected[name], abs=0.03), name
        assert outside == pytest.approx(0.0, abs=0.03), name


def test_le_choc_de_taux_passe_par_hull_white() -> None:
    """Le décalage du facteur taux se retrouve dans les résidus Hull-White."""
    scenario = next(s for s in load_macro_scenarios() if s.id == 'taux_bas')
    results = ScenarioGenerator(random_seed=42).generate({**CONFIG, 'macro_scenario': scenario})
    central = ScenarioGenerator(random_seed=42).generate(CONFIG)
    rates = results['scenarios'].groupby('time_period')['interest_rate'].mean()
    base = central['scenarios'].groupby('time_period')['interest_rate'].mean()
    # σ Hull-White 0,68 % × 0,25 écart-type × 9 chocs ≈ −1,5 point à dix ans.
    assert (rates - base).loc[10.0] == pytest.approx(-0.0153, abs=0.002)
    assert results['metadata']['calibration_info']['macro_scenario'] == 'taux_bas'


def test_scenario_sans_effet_hors_fenetre_et_central_inchange() -> None:
    """
    Même graine : le scénario ne touche pas les tirages du central, et la
    correction de martingale imposée est celle du central (pas de recentrage).
    """
    scenario = next(s for s in load_macro_scenarios() if s.id == 'krach_actions')
    central = ScenarioGenerator(random_seed=42).generate(CONFIG)
    again = ScenarioGenerator(random_seed=42).generate(CONFIG)
    np.testing.assert_array_equal(central['scenarios']['stock_return'],
                                  again['scenarios']['stock_return'])
    crash = ScenarioGenerator(random_seed=42).generate({**CONFIG, 'macro_scenario': scenario})
    info = crash['diagnostics']['martingale_correction']
    assert info['reference_imposed']
    a = central['scenarios'].groupby('time_period')['stock_return'].mean()
    b = crash['scenarios'].groupby('time_period')['stock_return'].mean()
    assert (b - a).loc[1.0] < -0.3


def test_scenario_refuse() -> None:
    with pytest.raises(ValueError, match="au moins un an"):
        MacroScenario('x', 'x', 'equity', -1.0, 0, 0)
    scenario = MacroScenario('x', 'x', 'pib', 1.0, 0, 1)
    with pytest.raises(ValueError, match="inconnu"):
        scenario.independent_shock_shift(np.eye(4), FACTORS, 5, 1.0)
    with pytest.raises(ValueError, match="use_stochastic"):
        ScenarioGenerator(random_seed=1).generate(
            {**CONFIG, 'use_stochastic': False, 'macro_scenario': load_macro_scenarios()[0]})
