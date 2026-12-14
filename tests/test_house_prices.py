"""Prix d'un logement détenu : indice distinct du rendement total immobilier."""

import numpy as np
import pytest

from investment_calculator.market_assumptions import load_market_assumptions
from investment_calculator.modules.house_prices import house_price_returns
from investment_calculator.modules.scenario_generator import ScenarioGenerator


def _real_log_price(returns: np.ndarray, inflation: np.ndarray) -> np.ndarray:
    return np.cumsum(np.log1p(returns) - np.log1p(inflation), axis=1)


def test_le_prix_reel_median_suit_la_tendance_et_l_ecart_se_stabilise() -> None:
    inflation = np.full((20_000, 52), 0.025)
    returns = house_price_returns(inflation, real_trend=0.0, deviation_volatility=0.20,
                                  mean_reversion=0.10, rng=np.random.default_rng(0))
    log_real = _real_log_price(returns, inflation)
    assert np.median(log_real[:, -1]) == pytest.approx(0.0, abs=0.01)
    expected_sd = 0.20 * np.sqrt(1 - np.exp(-2 * 0.10 * 52))
    assert log_real[:, -1].std() == pytest.approx(expected_sd, rel=0.03)
    # Avec une tendance, la médiane réelle croît de g par an.
    trended = house_price_returns(inflation, real_trend=0.01, deviation_volatility=0.20,
                                  mean_reversion=0.10, rng=np.random.default_rng(0))
    assert np.median(_real_log_price(trended, inflation)[:, -1]) == pytest.approx(0.52, abs=0.01)


def test_parametres_invalides_refuses() -> None:
    with pytest.raises(ValueError, match="mean_reversion"):
        house_price_returns(np.zeros((2, 3)), real_trend=0.0, deviation_volatility=0.2,
                            mean_reversion=0.0, rng=np.random.default_rng(0))
    with pytest.raises(ValueError, match="scénarios, périodes"):
        house_price_returns(np.zeros(3), real_trend=0.0, deviation_volatility=0.2,
                            mean_reversion=0.1, rng=np.random.default_rng(0))


@pytest.mark.parametrize("stochastic", [False, True])
def test_le_gse_publie_le_prix_des_logements_dans_les_deux_modes(stochastic: bool) -> None:
    results = ScenarioGenerator(random_seed=42).generate({
        'num_scenarios': 50, 'time_horizon': 10, 'timestep': 1.0,
        'use_stochastic': stochastic, 'yield_curve_id': 'eiopa-fr-2018-04',
    })
    scenarios = results['scenarios']
    assert scenarios['house_price_return'].notna().all()
    # Ce n'est plus le rendement total diminué d'un loyer.
    assert not np.allclose(scenarios['house_price_return'],
                           scenarios['real_estate_return']
                           - load_market_assumptions().real_estate_rental_yield)


def test_une_maison_garde_sa_valeur_reelle_mediane_sur_52_ans() -> None:
    """
    Avant : 350 000 € perdaient la moitié de leur valeur en euros d'aujourd'hui
    (médiane 179 000 €, rendement total 4,5 % moins 3 % de loyer). Après : la
    médiane réelle reste proche de 350 000 € (tendance réelle de 0 %).
    """
    horizon = 52
    scenarios = ScenarioGenerator(random_seed=42).generate({
        'num_scenarios': 1000, 'time_horizon': horizon, 'timestep': 1.0,
        'use_stochastic': False,
    })['scenarios']
    pivot = scenarios.pivot(index='scenario_id', columns='time_period', values=[
        'house_price_return', 'inflation'])
    price = np.prod(1 + pivot['house_price_return'].to_numpy(), axis=1)
    deflator = np.prod(1 + pivot['inflation'].to_numpy(), axis=1)
    real = 350_000 * price / deflator
    assert np.median(real) == pytest.approx(350_000, rel=0.05)
    assert 200_000 < np.percentile(real, 5) < np.percentile(real, 95) < 550_000
