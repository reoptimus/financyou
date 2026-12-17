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
    Preuve de C1 : les chocs corrélés tirés ont, pendant le choc, la moyenne
    Σ[:, f]·m de l'espérance conditionnelle gaussienne, la même au ratio du
    retour près pendant le retour, et 0 ailleurs.
    """
    correlation = _correlation()
    n_dates = scenario.start_year + scenario.years + scenario.recovery_years + 4
    shift = scenario.independent_shock_shift(np.linalg.cholesky(correlation), FACTORS,
                                             n_dates, 1.0)
    generator = CorrelatedRandomGenerator(correlation_matrix=correlation, asset_names=FACTORS,
                                          n_scenarios=20_000, n_steps=n_dates, random_seed=7)
    shocks = generator.generate(mean_shift=shift)['shocks']
    window = scenario.window(n_dates, 1.0)
    recovery = scenario.recovery_window(n_dates, 1.0)
    rest = ~window & ~recovery
    ratio = scenario.recovery_magnitude_sd / scenario.annual_magnitude_sd
    expected = conditional_shock_means(scenario, correlation, FACTORS)
    for k, name in enumerate(FACTORS):
        # Erreur type de la moyenne : 1 / √(20 000 × années) ≤ 0,0071.
        assert shocks[k][:, window].mean() == pytest.approx(expected[name], abs=0.03), name
        assert shocks[k][:, rest].mean() == pytest.approx(0.0, abs=0.03), name
        if recovery.any():
            assert shocks[k][:, recovery].mean() == pytest.approx(
                expected[name] * ratio, abs=0.03), name


def test_le_retour_annule_le_decalage_cumule() -> None:
    """Avec un retour, la somme des décalages du facteur choqué est nulle."""
    scenario = MacroScenario('x', 'x', 'equity', -3.0, 0, 1, recovery_years=10)
    profile = scenario.profile(15, 1.0)
    assert profile[1] == -3.0
    np.testing.assert_allclose(profile[2:12], 0.3)
    assert profile.sum() == pytest.approx(0.0)
    cumulative = MacroScenario('y', 'y', 'inflation', 2.0, 0, 16, magnitude_basis='window')
    assert cumulative.annual_magnitude_sd == pytest.approx(0.5)


def test_le_choc_de_taux_passe_par_hull_white() -> None:
    """Le décalage du facteur taux se retrouve dans les résidus Hull-White."""
    scenario = MacroScenario('taux_bas', 'Taux bas', 'short_rate', -0.25, 0, 10)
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
    # Le retour ramène l'indice actions près du central au bout de 11 ans.
    level_a = central['scenarios'].assign(g=lambda d: np.log1p(d['stock_return'])).groupby(
        'scenario_id')['g'].cumsum().groupby(central['scenarios']['time_period']).mean()
    level_b = crash['scenarios'].assign(g=lambda d: np.log1p(d['stock_return'])).groupby(
        'scenario_id')['g'].cumsum().groupby(crash['scenarios']['time_period']).mean()
    assert (level_b - level_a).loc[1.0] < -0.5
    assert abs((level_b - level_a).loc[11.0]) < 0.1


def test_scenario_refuse() -> None:
    with pytest.raises(ValueError, match="au moins un an"):
        MacroScenario('x', 'x', 'equity', -1.0, 0, 0)
    with pytest.raises(ValueError, match="retour"):
        MacroScenario('x', 'x', 'equity', -1.0, 0, 1, recovery_years=-1)
    scenario = MacroScenario('x', 'x', 'pib', 1.0, 0, 1)
    with pytest.raises(ValueError, match="inconnu"):
        scenario.independent_shock_shift(np.eye(4), FACTORS, 5, 1.0)
    with pytest.raises(ValueError, match="use_stochastic"):
        ScenarioGenerator(random_seed=1).generate(
            {**CONFIG, 'use_stochastic': False, 'macro_scenario': load_macro_scenarios()[0]})


def test_immobilier_et_inflation_sans_emballement() -> None:
    """
    L'immobilier en baisse fait baisser le prix de la résidence dès l'année 1
    (choc immobilier du GSE) ; l'inflation durable ne fait plus s'envoler le
    rendement immobilier (r2 a son propre choc, comme dans ImmoHW_V2.R).
    """
    scenarios = {s.id: s for s in load_macro_scenarios()}
    central = ScenarioGenerator(random_seed=42).generate(CONFIG)['scenarios']
    base = central.groupby('time_period')[['house_price_return', 'real_estate_return']].mean()
    housing = ScenarioGenerator(random_seed=42).generate(
        {**CONFIG, 'macro_scenario': scenarios['immobilier_en_baisse']})['scenarios']
    drop = housing.groupby('time_period')['house_price_return'].mean() - base['house_price_return']
    assert drop.loc[1.0] < -0.10
    inflation = ScenarioGenerator(random_seed=42).generate(
        {**CONFIG, 'macro_scenario': scenarios['inflation_durable']})['scenarios']
    gap = (inflation.groupby('time_period')['real_estate_return'].mean()
           - base['real_estate_return'])
    # Avant : +7 points à dix ans pour 1 point d'inflation en plus.
    assert gap.abs().max() < 0.01
