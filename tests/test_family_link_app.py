"""
Projections associées dans l'application (ADR 0009) : vue partagée d'une
projection (âge de décès tiré dans chaque scénario, jamais avant la médiane),
héritage compté chez le proche scénario par scénario, écrans Partager et Associer.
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
    inheritance_inflows,
    run_projection,
    shared_view,
    sharing_form,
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
    'form': {'age': 66, 'retirement_age': 67, 'death_age': None, 'death_age_random': False,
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


def _run(inputs: dict, *, scenario_years: int | None = None, form: dict | None = None,
         **options) -> dict:
    budget = {**inputs['budget'], 'loans': inputs['loans'],
              'properties': inputs['properties'], 'work_changes': inputs['work_changes'],
              'rental_regime': inputs['rental_regime']}
    form = form or inputs['form']
    income = sum(float(e['taxable_income']) for e in budget['earners'])
    config = build_profile_config({**form, 'annual_income': income,
                                   'holdings': inputs['holdings']})
    return run_projection(config, num_scenarios=SCENARIOS, catalog_id='fr-2026',
                          risk_aversion=5.0, couple=form['couple'],
                          projects=build_projects(inputs['projects']),
                          available_savings=inputs['available_savings'], budget=budget,
                          scenario_years=scenario_years, **options)


def _shared(inputs: dict, *, scenario_years: int | None = FAMILY_SCENARIO_YEARS) -> dict:
    form, window = sharing_form(inputs['form'])
    return _run(inputs, form=form, scenario_years=scenario_years, death_window=window)


@pytest.fixture(scope="module")
def parents_view() -> FamilyView:
    return shared_view(_shared(PARENTS), age=66, couple=True, today=TODAY)


@pytest.fixture(scope="module")
def child_alone() -> dict:
    return _run(CHILD, scenario_years=FAMILY_SCENARIO_YEARS)


def test_la_duree_commune_couvre_toute_projection_saisissable() -> None:
    assert FAMILY_SCENARIO_YEARS == MAX_PROJECTION_AGE - MIN_AGE


def test_la_vue_projette_jusqu_au_bout_de_la_fenetre_prudente() -> None:
    form, window = sharing_form(PARENTS['form'])
    # Couple de 66 ans : dernier survivant médian à 92 ans, fenêtre jusqu'à la fin
    # de la table (médiane + 2 écarts types la dépasse).
    assert window == (92, 104)
    assert form['death_age'] == 104 and form['death_age_random']


def test_la_date_de_transmission_change_d_un_scenario_a_l_autre(parents_view) -> None:
    years = parents_view.transmission_years
    assert len(parents_view.scenario_ids) == SCENARIOS
    assert parents_view.children == 2 and parents_view.couple
    assert parents_view.received.all()
    # Jamais avant l'âge médian (92 ans), jamais après la fin de la fenêtre.
    assert years.min() >= 92 - 66 and years.max() <= 104 - 66
    assert len(set(years.tolist())) > 5
    assert (parents_view.net_per_child > 0).all()
    assert parents_view.scenario_years == FAMILY_SCENARIO_YEARS
    check_view(parents_view, num_scenarios=SCENARIOS, catalog_id='fr-2026', today=TODAY)


def test_une_projection_hors_duree_commune_ne_se_partage_pas() -> None:
    with pytest.raises(ValueError, match="durée commune"):
        shared_view(_shared(PARENTS, scenario_years=None), age=66, couple=True,
                    today=TODAY)


def test_une_projection_sans_enfant_n_a_rien_a_partager() -> None:
    with pytest.raises(ValueError, match="Rien à partager"):
        childless = {**PARENTS, 'budget': {**PARENTS['budget'], 'children_ages': [],
                                           'dependent_years': []}}
        shared_view(_shared(childless), age=66, couple=True, today=TODAY)


def test_l_heritage_arrive_a_sa_date_dans_chaque_scenario(parents_view, child_alone) -> None:
    horizon = 64 - 34
    inflows, info = inheritance_inflows(parents_view, horizon)
    years = parents_view.transmission_years
    within = years <= horizon
    assert info['within'] == pytest.approx(within.mean())
    assert 0 < info['within'] < 1
    assert info['first_year'] == years.min() and info['last_year'] == years.max()
    linked = _run(CHILD, scenario_years=FAMILY_SCENARIO_YEARS, scenario_inflows=inflows)
    alone_plan, plan = child_alone['plan'], linked['plan']
    # La courbe de capital et les placements d'aujourd'hui ne changent pas.
    assert np.allclose(plan['capital'], alone_plan['capital'])
    alone_weights = alone_plan['weights_by_horizon']
    assert np.allclose(plan['weights_by_horizon'][alone_weights.columns], alone_weights)
    # Chaque scénario reçoit son propre montant, et seulement s'il arrive à temps.
    order = parents_view.aligned(plan['scenario_ids'])
    expected = np.where(order.transmission_years <= horizon, order.net_per_child, 0.0)
    assert np.allclose(plan['inflows'], expected)
    gain = (np.asarray(plan['todays_euros']['net_terminal'])
            - np.asarray(alone_plan['todays_euros']['net_terminal']))
    late = order.transmission_years > horizon
    assert np.allclose(gain[late], 0.0)
    assert (gain[~late] > 0).all()
    waterfall = plan['waterfall']
    assert waterfall.inflows > 0
    assert ("Héritage reçu", waterfall.inflows) in waterfall.as_steps()


def test_un_heritage_apres_la_fin_de_la_projection_n_est_pas_compte(parents_view) -> None:
    inflows, info = inheritance_inflows(parents_view, 20)
    assert info['within'] == 0
    assert "dans aucun scénario" in family_inflow_text(info, age=34)
    # Une retraite à 54 ans : projection sur 20 ans, avant toute transmission.
    early = {**CHILD['form'], 'retirement_age': 54}
    alone = _run(CHILD, form=early, scenario_years=FAMILY_SCENARIO_YEARS)
    linked = _run(CHILD, form=early, scenario_years=FAMILY_SCENARIO_YEARS,
                  scenario_inflows=inflows)
    assert (linked['plan']['inflows'] == 0).all()
    assert np.allclose(linked['plan']['todays_euros']['net_terminal'],
                       alone['plan']['todays_euros']['net_terminal'])


def test_les_textes_de_la_vue(parents_view) -> None:
    lines = family_view_summary(parents_view, recipient_age=34)
    assert lines[0].startswith("Projection d'une personne de 66 ans, jusqu'à ses 104 ans")
    assert "chaque enfant recevrait environ" in lines[1]
    years = parents_view.transmission_years
    middle = int(np.median(years))
    assert lines[2] == (f"Transmission dans {middle} ans environ, à vos {34 + middle} ans en "
                        f"médiane ; la date change d'un scénario à l'autre, entre "
                        f"{years.min()} et {years.max()} ans d'ici.")
    text = family_inflow_text({'within': 0.6, 'median_amount': 500_000.0, 'first_year': 26,
                               'median_year': 29, 'last_year': 38}, age=34)
    assert text.startswith("Héritage attendu compté scénario par scénario : il arrive à "
                           "une date différente dans chacun, dans 29 ans en médiane (à vos "
                           "63 ans), au plus tôt dans 26 ans.")
    assert "Dans 40 % des scénarios" in text or "Dans 40% des scénarios" in text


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
    assert any("en médiane ; la date change" in m.value for m in app.markdown)
    app.toggle(key="family_counted").set_value(True).run()
    assert app.session_state['family_link']['counted']
    next(b for b in app.button if b.label == "Lancer la projection").click().run()
    assert not app.exception and not app.error
    info = app.session_state['results']['family_link']
    assert 0 < info['within'] < 1
    assert any(i.value.startswith("Héritage attendu compté") for i in app.info)
    # Retirer la vue rend le résultat périmé.
    next(b for b in app.button if b.label == "Retirer cette vue").click().run()
    assert app.session_state['family_link'] is None
    assert any("Votre saisie a changé" in w.value for w in app.warning)
