"""
Aversion relevée selon l'enjeu d'un projet (ADR 0006, section 4).
"""

from __future__ import annotations

import pandas as pd
import pytest

from investment_calculator.modules import scenario_generator
from investment_calculator.modules.capital_tranches import split_into_tranches
from investment_calculator.modules.funding_risk import funding_floors, funding_targets
from investment_calculator.modules.household_cash_flow import Project, capital_curve
from investment_calculator.modules.net_returns import TaxProfile, without_unpriced_placements
from investment_calculator.modules.placements import build_gross_placements
from investment_calculator.modules.tranche_plan import plan_tranches
from investment_calculator.placement_catalog import load_placement_catalog

FLOWS = [3_000.0] * 11


@pytest.fixture(scope='module')
def scenarios() -> pd.DataFrame:
    return scenario_generator.ScenarioGenerator(random_seed=42).generate({
        'num_scenarios': 40, 'time_horizon': 10, 'timestep': 1.0, 'use_stochastic': True,
    })['scenarios']


def _car(probability: float | None) -> Project:
    return Project("Voiture", 5, 8_000.0, 0.0, 0, funding_probability=probability)


def _plan(scenarios: pd.DataFrame, probability: float | None) -> dict:
    return plan_tranches(
        scenarios, load_placement_catalog('fr-2026'), FLOWS, projects=[_car(probability)],
        available_savings=0.0, risk_aversion=0.5,
    )


def test_la_probabilite_est_une_part_stricte() -> None:
    for wrong in (0.0, 1.0, 1.2, -0.1):
        with pytest.raises(ValueError, match="strictement comprise entre 0 et 1"):
            _car(wrong)


def test_cibles_par_annee_de_paiement() -> None:
    studies = Project("Études", 3, 1_000.0, 1_000.0, 2, funding_probability=0.8)
    trip = Project("Voyage", 4, 500.0, 0.0, 0, funding_probability=0.5)
    free = Project("Libre", 4, 500.0, 0.0, 0)
    targets = funding_targets([studies, trip, free], 10)
    assert targets == {3: (0.8, ('Études',)), 4: (0.8, ('Études', 'Voyage')),
                       5: (0.8, ('Études',))}


def test_une_exigence_deja_tenue_ne_change_rien(scenarios) -> None:
    reference = _plan(scenarios, None)
    easy = _plan(scenarios, 0.05)
    assert reference['funding'] == {}
    assert [f.risk_aversion for f in easy['funding'].values()] == [None]
    assert easy['statistics'] == reference['statistics']
    pd.testing.assert_frame_equal(easy['amounts'], reference['amounts'])


def test_le_projet_exigeant_est_finance_dans_la_part_demandee(scenarios) -> None:
    reference = _plan(scenarios, None)
    [before] = reference['statistics']['withdrawals']
    assert before['funded_share'] < 0.9
    plan = _plan(scenarios, 0.9)
    [funding] = plan['funding'].values()
    [after] = plan['statistics']['withdrawals']
    assert funding.reached and funding.risk_aversion is not None
    assert funding.risk_aversion > 0.5
    # La part annoncée est celle de la projection du plan, et elle atteint 90 %.
    assert after['funded_share'] == pytest.approx(funding.funded_share)
    assert after['funded_share'] >= 0.9
    # Les autres durées gardent leur répartition.
    pd.testing.assert_frame_equal(plan['weights_by_horizon'], reference['weights_by_horizon'])


def test_un_financement_hors_d_atteinte_garde_la_repartition(scenarios) -> None:
    catalog = load_placement_catalog('fr-2026')
    gross, _ = without_unpriced_placements(
        build_gross_placements(scenarios, catalog), catalog, None
    )
    tranches = split_into_tranches(capital_curve([_car(0.99)], 10, 3_000.0, FLOWS[1:]))
    durations = sorted({t.duration for t in tranches})
    # Tout en actions, quel que soit λ : la variance minimale est atteinte d'emblée.
    equities = pd.Series(0.0, index=gross.columns)
    equities['av_uc_actions'] = 1.0
    weights = pd.DataFrame({d: equities for d in durations})
    [funding] = funding_floors(
        gross, catalog, TaxProfile(invested_amount=30_000.0), tranches,
        {5: (0.99, ('Voiture',))}, weights_by_horizon=weights,
        risk_aversion_by_horizon=dict.fromkeys(durations, 0.5), base_risk_aversion=0.5,
        weights_at=lambda d, objective, lam: equities,
    ).values()
    assert not funding.reached and funding.risk_aversion is None
    assert funding.funded_share < 0.99
    pd.testing.assert_frame_equal(funding.weights, weights[funding.weights.columns])
