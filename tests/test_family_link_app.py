"""
Projections associées dans l'application (ADR 0009) : vue partagée d'une
projection, héritage prudent compté chez le proche, écrans Partager et Associer.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import numpy as np
import pytest
from streamlit.testing.v1 import AppTest

from investment_calculator.modules.family_view import FamilyView
from web_ui.pipeline import (
    FAMILY_SCENARIO_YEARS,
    MAX_PROJECTION_AGE,
    MIN_AGE,
    build_profile_config,
    build_projects,
    check_view,
    inheritance_inflow,
    run_projection,
    shared_view,
)
from web_ui.projection_view import family_inflow_text, family_view_summary
from web_ui.saved_inputs import load_inputs

APP = str(Path(__file__).parent.parent / "web_ui" / "app_enhanced.py")
SCENARIOS = 100
TODAY = date.today()

# Saisies fictives : des parents de 66 ans, en couple, deux enfants adultes ;
# leur fils de 34 ans, qui projette jusqu'à sa retraite.
PARENTS = {
    'format': 'financyou-saisie/1',
    'form': {'age': 66, 'retirement_age': 67, 'death_age': 92, 'death_age_random': False,
             'couple': True, 'max_equity': None, 'min_bond': None},
    'holdings': [{'placement': 'av_fonds_euros', 'value': 180_000.0,
                  'contributions': 150_000.0, 'years_held': 15.0}],
    'projects': [], 'available_savings': 20_000.0,
    'budget': {
        'earners': [
            {'taxable_income': 38_000.0, 'annual_growth': 0.0, 'retirement_year': 1,
             'replacement_rate': 0.7},
            {'taxable_income': 30_000.0, 'annual_growth': 0.0, 'retirement_year': 1,
             'replacement_rate': 0.7},
        ],
        'rent': 0.0, 'home': {'owner': True, 'value': 380_000.0, 'loan': None},
        'dependent_years': [0, 0], 'children_ages': [34, 31], 'children_end_age': 25,
        'future_children': [], 'childcare_cost': None, 'expenses_follow_income': False,
        'current_expenses': 36_000.0,
    },
    'loans': [], 'properties': [], 'work_changes': [], 'rental_regime': 'micro_foncier',
}

CHILD = {
    'format': 'financyou-saisie/1',
    'form': {'age': 34, 'retirement_age': 64, 'couple': False, 'max_equity': None,
             'min_bond': None},
    'holdings': [], 'projects': [], 'available_savings': 10_000.0,
    'budget': {
        'earners': [{'taxable_income': 42_000.0, 'annual_growth': 0.01,
                     'retirement_year': None, 'replacement_rate': None}],
        'rent': 9_600.0, 'home': None, 'dependent_years': [], 'children_ages': [],
        'children_end_age': None, 'future_children': [], 'childcare_cost': None,
        'expenses_follow_income': False, 'current_expenses': 20_000.0,
    },
    'loans': [], 'properties': [], 'work_changes': [], 'rental_regime': 'micro_foncier',
}


def _run(inputs: dict, *, scenario_years: int | None = None, extra=()) -> dict:
    budget = {**inputs['budget'], 'loans': inputs['loans'],
              'properties': inputs['properties'], 'work_changes': inputs['work_changes'],
              'rental_regime': inputs['rental_regime']}
    income = sum(float(e['taxable_income']) for e in budget['earners'])
    config = build_profile_config({**inputs['form'], 'annual_income': income,
                                   'holdings': inputs['holdings']})
    return run_projection(config, num_scenarios=SCENARIOS, catalog_id='fr-2026',
                          risk_aversion=5.0, couple=inputs['form']['couple'],
                          projects=[*build_projects(inputs['projects']), *extra],
                          available_savings=inputs['available_savings'], budget=budget,
                          scenario_years=scenario_years)


@pytest.fixture(scope="module")
def parents_view() -> FamilyView:
    results = _run(PARENTS, scenario_years=FAMILY_SCENARIO_YEARS)
    return shared_view(results, age=66, today=TODAY)


def test_la_duree_commune_couvre_toute_projection_saisissable() -> None:
    assert FAMILY_SCENARIO_YEARS == MAX_PROJECTION_AGE - MIN_AGE


def test_la_vue_des_parents_porte_la_transmission_de_chaque_scenario(parents_view) -> None:
    assert len(parents_view.scenario_ids) == SCENARIOS
    assert parents_view.children == 2
    assert (parents_view.transmission_years == 92 - 66).all()
    assert (parents_view.net_per_child > 0).all()
    assert parents_view.scenario_years == FAMILY_SCENARIO_YEARS
    check_view(parents_view, num_scenarios=SCENARIOS, catalog_id='fr-2026', today=TODAY)


def test_une_projection_hors_duree_commune_ne_se_partage_pas() -> None:
    with pytest.raises(ValueError, match="durée commune"):
        shared_view(_run(PARENTS), age=66, today=TODAY)


def test_une_projection_sans_enfant_n_a_rien_a_partager() -> None:
    with pytest.raises(ValueError, match="Rien à partager"):
        shared_view(_run(CHILD, scenario_years=FAMILY_SCENARIO_YEARS), age=34, today=TODAY)


def test_l_heritage_prudent_entre_dans_l_epargne_de_l_enfant(parents_view) -> None:
    alone = _run(CHILD, scenario_years=FAMILY_SCENARIO_YEARS)
    inflow, info = inheritance_inflow(parents_view, 64 - 34)
    assert inflow is not None and info['counted']
    assert info['year'] == 26
    assert info['amount'] == pytest.approx(np.quantile(parents_view.net_per_child, 0.1))
    linked = _run(CHILD, scenario_years=FAMILY_SCENARIO_YEARS, extra=[inflow])
    capital = np.asarray(linked['plan']['capital']) - np.asarray(alone['plan']['capital'])
    # Rien avant l'année 26, l'apport (revalorisé comme les prix) ensuite.
    assert np.allclose(capital[:26], 0.0)
    assert (capital[26:] > info['amount']).all()
    gain = (np.median(linked['plan']['todays_euros']['net_terminal'])
            - np.median(alone['plan']['todays_euros']['net_terminal']))
    assert gain > info['amount']


def test_un_heritage_apres_la_fin_de_la_projection_n_est_pas_compte(parents_view) -> None:
    inflow, info = inheritance_inflow(parents_view, 20)
    assert inflow is None and not info['counted']
    assert "après la fin de votre projection" in family_inflow_text(info, age=34, share=0.9)


def test_les_textes_de_la_vue(parents_view) -> None:
    lines = family_view_summary(parents_view, recipient_age=34)
    assert lines[0].startswith("Projection d'une personne de 66 ans, jusqu'à ses 92 ans")
    assert "chaque enfant recevrait environ" in lines[1]
    assert lines[2] == "Transmission dans 26 ans environ, à vos 60 ans (année médiane)."
    text = family_inflow_text({'year': 26, 'amount': 300_000.0, 'counted': True},
                              age=34, share=0.9)
    assert text.startswith("Héritage attendu compté : 300\u202f000\u202f€ d'aujourd'hui "
                           "dans 26 ans, à vos 60 ans, le montant reçu au moins 9 fois "
                           "sur 10.")


# --- Écrans ------------------------------------------------------------------------

def _app(inputs: dict) -> AppTest:
    app = AppTest.from_file(APP, default_timeout=300).run()
    for key, value in load_inputs(json.dumps(inputs)).items():
        app.session_state[key] = value
    app.session_state['page'] = 'Projection'
    app.run()
    app.slider(key="scenarios_slider").set_value(SCENARIOS).run()
    return app


def test_l_ecran_partage_la_projection_des_parents() -> None:
    app = _app(PARENTS)
    next(b for b in app.button if b.label == "Lancer la projection").click().run()
    assert not app.exception
    assert any(e.label == "Famille : partager ma projection avec un proche"
               for e in app.expander)
    prepare = next(b for b in app.button if b.label == "Préparer la vue")
    assert prepare.disabled  # pas de vue sans consentement
    app.checkbox(key="share_consent").check().run()
    next(b for b in app.button if b.label == "Préparer la vue").click().run()
    assert not app.exception and not app.error
    view = app.session_state['shared_view']['view']
    assert view.children == 2 and len(view.scenario_ids) == SCENARIOS
    assert any("chaque enfant recevrait environ" in m.value for m in app.markdown)


def test_l_ecran_compte_l_heritage_chez_l_enfant(parents_view) -> None:
    app = _app(CHILD)
    app.session_state['family_link'] = {'view': parents_view, 'json': parents_view.to_json(),
                                        'counted': False}
    app.run()
    assert any("à vos 60 ans" in m.value for m in app.markdown)
    app.toggle(key="family_counted").set_value(True).run()
    assert app.session_state['family_link']['counted']
    next(b for b in app.button if b.label == "Lancer la projection").click().run()
    assert not app.exception and not app.error
    info = app.session_state['results']['family_link']
    assert info['counted'] and info['year'] == 26
    assert any(i.value.startswith("Héritage attendu compté") for i in app.info)
    # Retirer la vue rend le résultat périmé.
    next(b for b in app.button if b.label == "Retirer cette vue").click().run()
    assert app.session_state['family_link'] is None
    assert any("Votre saisie a changé" in w.value for w in app.warning)
