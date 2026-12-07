"""
Euros d'aujourd'hui : chaque scénario est corrigé de sa propre inflation.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from investment_calculator.modules import scenario_generator
from investment_calculator.modules.purchasing_power import (
    CASH,
    deflate_paid_in,
    price_index,
    real_values,
    wealth_statistics,
)
from investment_calculator.modules.tranche_plan import plan_tranches
from investment_calculator.placement_catalog import load_placement_catalog

HORIZON = 6


def _scenarios(inflation: dict[str, list[float]]) -> pd.DataFrame:
    rows = [
        {'scenario_id': sid, 'time_period': float(k + 1), 'inflation': rate}
        for sid, rates in inflation.items() for k, rate in enumerate(rates)
    ]
    return pd.DataFrame(rows)


def _generated() -> pd.DataFrame:
    return scenario_generator.ScenarioGenerator(random_seed=42).generate({
        'num_scenarios': 20, 'time_horizon': HORIZON, 'timestep': 1.0,
        'use_stochastic': False,
    })['scenarios']


def _plan(scenarios: pd.DataFrame) -> dict:
    return plan_tranches(scenarios, load_placement_catalog('fr-2026'), [3_000.0] * 7,
                         projects=[], available_savings=0.0, risk_aversion=5.0)


def test_l_indice_des_prix_compose_l_inflation_de_chaque_scenario() -> None:
    scenarios = _scenarios({'a': [0.02, 0.03], 'b': [0.10, -0.05]})
    index = price_index(scenarios, ['b', 'a'], 2)
    np.testing.assert_allclose(index, [[1.0, 1.10, 1.10 * 0.95],
                                       [1.0, 1.02, 1.02 * 1.03]])


def test_l_indice_refuse_des_scenarios_incomplets() -> None:
    scenarios = _scenarios({'a': [0.02, 0.03]})
    with pytest.raises(ValueError, match="pas annuel"):
        price_index(scenarios, ['a'], 3)
    with pytest.raises(ValueError, match="même tirage"):
        price_index(scenarios, ['z'], 2)
    with pytest.raises(ValueError, match="inflation"):
        price_index(scenarios.drop(columns='inflation'), ['a'], 2)


def test_les_versements_sont_corriges_annee_par_annee() -> None:
    index = np.array([[1.0, 2.0, 4.0], [1.0, 1.0, 1.0]])
    # 100 l'année 0, +100 l'année 1, +100 l'année 2 : en euros d'aujourd'hui,
    # 100 + 50 + 25 dans le premier scénario, 300 dans le second ; médiane.
    np.testing.assert_allclose(deflate_paid_in([100.0, 200.0, 300.0], index),
                               [100.0, (150.0 + 200.0) / 2, (175.0 + 300.0) / 2])


def test_a_inflation_nulle_les_euros_d_aujourd_hui_egalent_les_euros_courants() -> None:
    scenarios = _generated().assign(inflation=0.0)
    plan = _plan(scenarios)
    todays = plan['todays_euros']
    np.testing.assert_allclose(todays['value_paths'], plan['value_paths'])
    np.testing.assert_allclose(todays['net_terminal'], plan['net_terminal'])
    for key, value in wealth_statistics(plan['net_terminal']).items():
        assert todays['statistics'][key] == pytest.approx(value)
    np.testing.assert_allclose(todays['paid_in'], plan['capital'])
    assert todays['median_inflation'] == 0.0


def test_chaque_scenario_est_corrige_de_sa_propre_inflation() -> None:
    scenarios = _generated()
    plan = _plan(scenarios)
    todays = plan['todays_euros']
    index = price_index(scenarios, plan['scenario_ids'], HORIZON)
    np.testing.assert_allclose(todays['net_terminal'], plan['net_terminal'] / index[:, -1])
    # Pas une inflation moyenne : l'indice diffère d'un scénario à l'autre.
    assert index[:, -1].std() > 0
    mean_deflated = plan['net_terminal'] / index[:, -1].mean()
    assert not np.allclose(todays['net_terminal'], mean_deflated)
    # Avec une inflation positive, un montant futur vaut moins aujourd'hui.
    assert (todays['statistics']['median_terminal_wealth']
            < plan['statistics']['median_terminal_wealth'])


def test_les_statistiques_du_plan_n_ont_pas_change() -> None:
    plan = _plan(_generated())
    statistics = plan['statistics']
    assert {'total_contributions', 'withdrawals'} <= set(statistics)
    for key, value in wealth_statistics(plan['net_terminal']).items():
        assert statistics[key] == value


def test_chaque_placement_face_a_l_inflation() -> None:
    scenarios = _generated()
    plan = _plan(scenarios)
    net = plan['net_returns']
    horizon = max(net.horizons)
    values = real_values(net, scenarios, horizon)
    index = price_index(scenarios, net.scenario_ids, horizon)[:, -1]
    assert list(values.columns) == [*net.placement_ids, CASH]
    np.testing.assert_allclose(values[CASH], 1.0 / index)
    multiples = (1 + net.annualized(horizon)) ** horizon
    np.testing.assert_allclose(values[net.placement_ids].to_numpy(),
                               multiples.to_numpy() / index[:, None])
    # Inflation positive : l'argent non placé perd du pouvoir d'achat partout.
    assert (values[CASH] < 1.0).all()


def test_a_inflation_nulle_l_argent_non_place_garde_sa_valeur() -> None:
    scenarios = _generated().assign(inflation=0.0)
    net = _plan(scenarios)['net_returns']
    values = real_values(net, scenarios, max(net.horizons))
    np.testing.assert_allclose(values[CASH], 1.0)
