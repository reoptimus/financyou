"""
Plan par tranches de la bibliothèque : entrée du rapport, sans valeur inventée.
"""

from __future__ import annotations

import numpy as np
import pytest

from investment_calculator.modules import reporting, scenario_generator
from investment_calculator.modules.tranche_plan import plan_tranches, report_inputs
from investment_calculator.placement_catalog import load_placement_catalog


@pytest.fixture(scope='module')
def plan() -> dict:
    scenarios = scenario_generator.ScenarioGenerator(random_seed=42).generate({
        'num_scenarios': 20, 'time_horizon': 6, 'timestep': 1.0, 'use_stochastic': False,
    })['scenarios']
    return plan_tranches(scenarios, load_placement_catalog('fr-2026'), [3_000.0] * 7,
                         projects=[], available_savings=0.0, risk_aversion=5.0)


def test_le_rapport_lit_le_plan_par_tranches(plan: dict) -> None:
    inputs = report_inputs(plan)
    weights = inputs['optimal_portfolio']['weights']
    assert sum(weights.values()) == pytest.approx(1.0)
    # La répartition rendue est celle des euros placés l'année 0.
    first = plan['amounts'].iloc[0]
    for placement, weight in weights.items():
        assert weight == pytest.approx(first[placement] / first.sum())
    paths = inputs['simulation_results']['wealth_paths']
    np.testing.assert_allclose(paths.drop(columns='scenario_id'), plan['value_paths'])
    assert inputs['simulation_results']['statistics'] is plan['statistics']


def test_le_rapport_n_invente_pas_les_indicateurs_d_une_repartition_unique(plan: dict) -> None:
    portfolio = report_inputs(plan)['optimal_portfolio']
    assert not {'expected_return', 'expected_volatility', 'sharpe_ratio'} & set(portfolio)
    summary = reporting.ReportGenerator()._generate_executive_summary(
        {'optimization_results': report_inputs(plan)}
    )['one_page_summary']
    assert 'Expected Return' not in summary and 'Sharpe' not in summary
    assert 'Median Wealth' in summary
