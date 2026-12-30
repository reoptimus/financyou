"""
Indépendance financière (ADR 0012) : retraits annuels imposés, scénario par
scénario, et conditions pour vivre de son capital.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from investment_calculator.modules.financial_independence import (
    budget_draws,
    earliest_year,
    pension_share,
    prepare_market,
    required_amount,
    simulate_decumulation,
    yearly_weights,
)
from investment_calculator.modules.net_returns import TaxProfile
from investment_calculator.modules.wealth_simulation import Holding, simulate_wealth
from investment_calculator.placement_catalog import load_placement_catalog
from investment_calculator.wrapper_tax import liquidation_tax

FR_2026 = load_placement_catalog("fr-2026")
PROFILE = TaxProfile(invested_amount=10_000.0)


def _gross(rate: float | None = None, n_scenarios: int = 20, n_periods: int = 12) -> pd.DataFrame:
    index = pd.MultiIndex.from_product(
        [[f"s{i:02d}" for i in range(n_scenarios)], [float(t + 1) for t in range(n_periods)]],
        names=["scenario_id", "time_period"])
    rng = np.random.default_rng(5)
    return pd.DataFrame({
        pid: (0.04 + 0.12 * rng.standard_normal(len(index)) if rate is None
              else np.full(len(index), rate)) for pid in FR_2026.placement_ids}, index=index)


def _market(gross: pd.DataFrame, horizon: int, profile: TaxProfile = PROFILE):
    n_scenarios = gross.index.get_level_values(0).nunique()
    return prepare_market(gross, FR_2026, profile, np.ones((n_scenarios, horizon + 1)))


def _only(market, placement: str, horizon: int) -> np.ndarray:
    weights = np.zeros((horizon + 1, len(market.placement_ids)))
    weights[:, market.placement_ids.index(placement)] = 1.0
    return weights


@pytest.mark.parametrize("placement", ["cto_actions", "pea_actions", "av_uc_actions", "livret_a"])
def test_sans_retrait_le_capital_est_celui_de_la_projection(placement: str) -> None:
    gross, horizon = _gross(), 12
    flows = np.full(horizon + 1, 1_000.0)
    expected = simulate_wealth(gross, FR_2026, PROFILE, pd.Series({placement: 1.0}), flows, horizon)
    market = _market(gross, horizon)
    found = simulate_decumulation(market, np.tile(flows, (20, 1)),
                                  _only(market, placement, horizon))
    np.testing.assert_allclose(found.capital, expected.value_paths, rtol=1e-12)
    assert found.success == 1.0


def test_vendre_tout_un_pea_paie_exactement_sa_valeur_apres_impot() -> None:
    """Le retrait maximal est la valeur nette de liquidation ; un euro de plus échoue."""
    horizon = 6
    market = _market(_gross(rate=0.05), horizon)
    held = (Holding("pea_actions", 100_000.0, 60_000.0, 8.0),)
    net = float(liquidation_tax(FR_2026.regime, "pea", contributions=60_000.0,
                                final_value=100_000.0 * 1.05 ** 3, holding_years=11.0).net_value[0])
    weights = _only(market, "pea_actions", horizon)
    market = _market(_gross(rate=0.05), horizon, TaxProfile(
        invested_amount=10_000.0, wrapper_seniority={"pea": 8.0}))
    for extra, year in ((0.0, -1), (1.0, 3)):
        flows = np.zeros((20, horizon + 1))
        flows[:, 3] = -(net + extra)
        found = simulate_decumulation(market, flows, weights, held)
        assert set(found.exhausted_year) == {year}
        np.testing.assert_allclose(found.capital[:, 3:], 0.0, atol=1e-6)


def test_un_retrait_partiel_n_impose_que_la_part_de_gain_vendue() -> None:
    horizon = 1
    market = _market(_gross(rate=0.0), horizon)
    held = (Holding("cto_actions", 100_000.0, 50_000.0, 1.0),)
    rate = market.gain_tax_rates["cto"][0]
    assert rate > 0.1
    flows = np.zeros((20, 2))
    flows[:, 0] = -10_000.0
    found = simulate_decumulation(market, flows, _only(market, "cto_actions", 1), held)
    # La moitié de ce qui est vendu est du gain : il faut vendre 10 000 / (1 − taux / 2).
    np.testing.assert_allclose(found.capital[:, 0], 100_000.0 - 10_000.0 / (1 - rate / 2))


def test_un_capital_epuise_reste_un_echec_malgre_une_pension() -> None:
    horizon = 5
    market = _market(_gross(rate=0.0), horizon)
    flows = np.tile([1_000.0, -2_000.0, 5_000.0, 5_000.0, 5_000.0, 5_000.0], (20, 1))
    found = simulate_decumulation(market, flows, _only(market, "livret_a", horizon))
    assert found.success == 0.0 and set(found.exhausted_year) == {1}


def test_le_capital_impose_remplace_celui_du_scenario_en_euros_d_aujourd_hui() -> None:
    horizon = 4
    gross = _gross(rate=0.0)
    index = np.tile(1.02 ** np.arange(horizon + 1), (20, 1))
    market = prepare_market(gross, FR_2026, PROFILE, index)
    flows = np.zeros((20, horizon + 1))
    found = simulate_decumulation(market, flows, _only(market, "livret_a", horizon),
                                  capital_at=(2, 50_000.0))
    np.testing.assert_allclose(found.capital_before[:, 2], 50_000.0)
    np.testing.assert_allclose(found.capital[:, 1], 0.0)


def test_un_placement_non_liquide_n_est_jamais_vendu() -> None:
    market = _market(_gross(), 5)
    assert "scpi_direct" not in market.placement_ids
    assert "immobilier_direct" not in market.gain_tax_rates


def test_chaque_versement_suit_la_duree_jusqu_a_ses_retraits() -> None:
    table = pd.DataFrame({1: [1.0, 0.0], 3: [0.0, 1.0]}, index=["livret_a", "pea_actions"])
    flows = np.array([100.0, 100.0, 0.0, -50.0, 0.0])
    weights = yearly_weights(table, flows, ["livret_a", "pea_actions"])
    np.testing.assert_allclose(weights[0], [0.0, 1.0])  # à 3 ans du retrait
    np.testing.assert_allclose(weights[1], [0.5, 0.5])  # à 2 ans : entre les deux
    np.testing.assert_allclose(weights[2], [1.0, 0.0])
    np.testing.assert_allclose(weights.sum(axis=1), 1.0)


def test_le_budget_suit_les_prix_du_scenario_mais_pas_les_credits() -> None:
    table = pd.DataFrame({'free_savings': [-1_200.0, -1_100.0 * 1.02 - 100.0],
                          'loan_payments': [100.0, 100.0]})
    index = np.array([[1.0, 1.02], [1.0, 1.10]])
    projects = [(np.array([0.0, 102.0]), False), (np.array([0.0, 7.0]), True)]
    flows, real = budget_draws(table, projects, inflation=0.02, price_index=index,
                               available_savings=5_000.0)
    np.testing.assert_allclose(flows[:, 0], 3_800.0)
    np.testing.assert_allclose(flows[:, 1], [-1_200.0 * 1.02 - 107.0, -1_200.0 * 1.10 - 107.0])
    np.testing.assert_allclose(real, [3_800.0, -1_200.0 - 107.0 / 1.02])


def test_la_pension_baisse_avec_les_annees_et_le_dernier_salaire() -> None:
    kept = pension_share(years_worked=20, stop_year=10, pension_year=20, annual_growth=0.0)
    assert kept == pytest.approx(0.75)
    grown = pension_share(years_worked=20, stop_year=10, pension_year=20, annual_growth=0.01)
    assert grown == pytest.approx(0.75 / 1.01 ** 10)
    assert pension_share(years_worked=0, stop_year=20, pension_year=20, annual_growth=0.02) == 1.0


def test_le_premier_age_est_celui_d_ou_la_probabilite_ne_redescend_plus() -> None:
    assert earliest_year([0.1, 0.96, 0.90, 0.95, 0.99], 0.95) == 3
    assert earliest_year([0.1, 0.5], 0.95) is None
    assert earliest_year([0.97, 0.99], 0.95) == 0


def test_le_montant_cherche_est_le_plus_petit_multiple_qui_suffit() -> None:
    def success(amount: float) -> float:
        return min(amount / 1_000.0, 1.0)

    assert required_amount(success, level=0.95, maximum=5_000.0, step=10.0) == 950.0
    assert required_amount(success, level=0.95, maximum=900.0, step=10.0) is None
    assert required_amount(lambda _: 1.0, level=0.95, maximum=900.0, step=10.0) == 0.0
