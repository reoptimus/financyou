"""
Plancher d'aversion de la gestion pilotée du PER (ADR 0006, section 3).
"""

from __future__ import annotations

import dataclasses

import pandas as pd
import pytest

from investment_calculator.modules import scenario_generator
from investment_calculator.modules.risk_floor import glide_path_floors, low_risk_share
from investment_calculator.modules.risk_preferences import load_glide_path
from investment_calculator.modules.tranche_plan import plan_tranches
from investment_calculator.placement_catalog import load_placement_catalog

FLOWS = [3_000.0] * 9


@pytest.fixture(scope='module')
def scenarios() -> pd.DataFrame:
    return scenario_generator.ScenarioGenerator(random_seed=42).generate({
        'num_scenarios': 20, 'time_horizon': 8, 'timestep': 1.0, 'use_stochastic': False,
    })['scenarios']


@pytest.fixture(scope='module')
def glide_path():
    return load_glide_path()


def _plan(scenarios, risk_aversion, glide_path=None, profile=None) -> dict:
    return plan_tranches(
        scenarios, load_placement_catalog('fr-2026'), FLOWS, projects=[],
        available_savings=0.0, risk_aversion=risk_aversion,
        glide_path=glide_path, risk_profile=profile,
    )


def test_sans_relevement_le_plan_est_inchange(scenarios, glide_path) -> None:
    # Une aversion de 20 place déjà plus que les parts du profil dynamique.
    reference = _plan(scenarios, 20.0)
    floored = _plan(scenarios, 20.0, glide_path, 'dynamic')
    assert reference['risk_aversion_by_horizon'] == {}
    assert not any(f.raised for f in floored['risk_aversion_by_horizon'].values())
    pd.testing.assert_frame_equal(reference['weights_by_horizon'],
                                  floored['weights_by_horizon'])
    assert floored['statistics'] == reference['statistics']


def test_le_profil_prudent_releve_l_aversion_au_plancher(scenarios, glide_path) -> None:
    plan = _plan(scenarios, 0.5, glide_path, 'prudent')
    floors = plan['risk_aversion_by_horizon']
    assert set(floors) == set(plan['weights_by_horizon'].columns)
    assert any(f.raised for f in floors.values())
    for horizon, floor in floors.items():
        weights = plan['weights_by_horizon'][horizon]
        assert floor.required_share == glide_path.minimum_low_risk_share('prudent', horizon)
        assert floor.reached and floor.risk_aversion >= 0.5
        # La part vérifiée est celle des poids du plan, et elle atteint le minimum.
        assert low_risk_share(weights, glide_path) == pytest.approx(floor.low_risk_share)
        assert floor.low_risk_share >= floor.required_share - 1e-4
    # Le relèvement est minimal : un pas de moins ne place pas la part demandée.
    raised = {h: f for h, f in floors.items() if f.raised}
    below = _plan(scenarios, 0.5)
    for horizon, floor in raised.items():
        weights = _plan(scenarios, floor.risk_aversion - 0.5)['weights_by_horizon'][horizon]
        assert low_risk_share(weights, glide_path) < floor.required_share - 1e-4
    assert below['statistics'] != plan['statistics']


def test_un_plancher_hors_d_atteinte_est_signale(scenarios, glide_path) -> None:
    # Toute l'épargne sur le Livret A : plafonné, il ne peut pas tout recevoir.
    impossible = dataclasses.replace(
        glide_path,
        profiles={'livret': [{'years_before_from': 0, 'share': 1.0}]},
        low_risk_placements=frozenset({'livret_a'}),
    )
    plan = _plan(scenarios, 0.5, impossible, 'livret')
    floors = plan['risk_aversion_by_horizon']
    assert all(f.raised and not f.reached for f in floors.values())
    assert all(f.low_risk_share < 1.0 for f in floors.values())
    # λ est relevé jusqu'à la variance minimale : plus aucune action.
    equities = plan['weights_by_horizon'].loc[['cto_actions', 'pea_actions', 'av_uc_actions']]
    assert (equities.sum() < 1e-2).all()


def test_les_entrees_incoherentes_sont_refusees(scenarios, glide_path) -> None:
    with pytest.raises(ValueError, match="glide_path et risk_profile"):
        _plan(scenarios, 3.0, glide_path, None)
    unclassified = dataclasses.replace(
        glide_path, classified_placements=glide_path.classified_placements - {'livret_a'}
    )
    with pytest.raises(ValueError, match="non classés.*livret_a"):
        _plan(scenarios, 0.5, unclassified, 'prudent')
    with pytest.raises(ValueError, match="strictement positives"):
        glide_path_floors(None, None, [1], risk_aversion=0.0,  # type: ignore[arg-type]
                          glide_path=glide_path, profile='prudent')
