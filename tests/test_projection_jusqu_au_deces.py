"""
Projection jusqu'à un âge de décès saisi, et âge suggéré par la table de
mortalité de l'Insee (ADR 0007, chantier 3 PR 2).
"""

from __future__ import annotations

import pandas as pd
import pytest

from investment_calculator.modules.agent_profiles import load_agent_data
from investment_calculator.modules.longevity import (
    SUGGESTED_SURVIVAL_PROBABILITY,
    suggested_death_age,
    survival_curve,
)
from web_ui.pipeline import build_profile_config, run_projection

FORM = {
    'age': 45, 'retirement_age': 60, 'couple': True, 'annual_income': 50_000.0,
    'annual_expenses': None, 'max_equity': None, 'min_bond': None, 'holdings': [],
}

BUDGET = {
    'earners': [
        {'taxable_income': 40_000.0, 'annual_growth': 0.0, 'retirement_year': 15,
         'replacement_rate': 0.6},
        {'taxable_income': 25_000.0, 'annual_growth': 0.0, 'retirement_year': 15,
         'replacement_rate': 0.5},
    ],
    'rent': 0.0, 'dependent_years': [], 'loans': [], 'expenses_follow_income': False,
    'current_expenses': 30_000.0,
}


def _run(form: dict, budget: dict) -> dict:
    return run_projection(build_profile_config(form), num_scenarios=10, catalog_id='fr-2026',
                          risk_aversion=5.0, couple=True, budget=budget)


# --- Âge suggéré ----------------------------------------------------------------

def test_l_age_suggere_est_le_premier_sous_une_chance_sur_quatre() -> None:
    table = load_agent_data().mortality.set_index('age')
    for sex, column in (('F', 'survivors_f'), ('M', 'survivors_m'), (None, 'survivors_all')):
        suggested = suggested_death_age(60, sex)
        assert suggested is not None
        alive = table[column]
        # Relu directement dans la table, sans passer par le module.
        assert alive[suggested] / alive[60] <= SUGGESTED_SURVIVAL_PROBABILITY
        assert alive[suggested - 1] / alive[60] > SUGGESTED_SURVIVAL_PROBABILITY


def test_les_femmes_vivent_plus_longtemps_dans_la_table() -> None:
    assert suggested_death_age(60, 'F') > suggested_death_age(60, 'M')


def test_la_courbe_de_survie_part_de_un_et_decroit() -> None:
    curve = survival_curve(60, 'F')
    assert curve[0] == 1.0
    assert (pd.Series(curve).diff().dropna() <= 0).all()


@pytest.mark.parametrize('kwargs, match', [
    ({'age': 60, 'sex': 'X'}, "'F', 'M'"),
    ({'age': 120}, 'hors de la table'),
    ({'age': 60, 'probability': 1.0}, 'strictement'),
])
def test_saisies_refusees(kwargs, match) -> None:
    with pytest.raises(ValueError, match=match):
        suggested_death_age(**kwargs)


# --- Profil -----------------------------------------------------------------------

def test_sans_age_de_deces_la_projection_s_arrete_a_la_retraite() -> None:
    config = build_profile_config(FORM)
    assert config['user_profile']['investment_preferences']['time_horizon'] == 15
    assert 'death_age' not in config['user_profile']['personal_info']


def test_l_age_de_deces_prolonge_l_horizon() -> None:
    config = build_profile_config({**FORM, 'death_age': 92})
    assert config['user_profile']['investment_preferences']['time_horizon'] == 47
    assert config['user_profile']['personal_info']['death_age'] == 92


def test_un_deces_avant_la_retraite_est_refuse() -> None:
    with pytest.raises(ValueError, match='postérieur à la retraite'):
        build_profile_config({**FORM, 'death_age': 60})


# --- Projection -------------------------------------------------------------------

def test_la_retraite_est_financee_par_les_pensions_puis_le_capital() -> None:
    results = _run({**FORM, 'death_age': 85}, BUDGET)
    table = results['budget']['table']
    assert len(table) == 41
    assert (table['salaries'].iloc[15:] == 0).all()
    assert (table['pensions'].iloc[15:] > 0).all()
    assert results['plan']['horizon'] == 40


def test_un_revenu_sans_retraite_est_refuse() -> None:
    earners = [BUDGET['earners'][0], {**BUDGET['earners'][1], 'retirement_year': None}]
    with pytest.raises(ValueError, match="adulte 2"):
        _run({**FORM, 'death_age': 85}, {**BUDGET, 'earners': earners})


def test_un_capital_epuise_avant_le_deces_est_signale() -> None:
    with pytest.raises(ValueError, match='épuisé avant'):
        _run({**FORM, 'death_age': 95}, {**BUDGET, 'current_expenses': 45_000.0})
