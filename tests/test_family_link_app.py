"""
Projections associées dans l'application (ADR 0009) : vue partagée d'une
projection (décès fixé à l'âge médian plus un écart type, Ehpad jusque-là, reste à
charge), héritage compté chez le proche, écrans Partager et Associer.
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
from web_ui.project_templates import project_row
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
    'projects': [{**project_row('care_home', "Ehpad", {'start': 19, 'monthly': 2_000,
                                                        'years': 3}),
                  'template': 'care_home'}],
    'available_savings': 20_000.0,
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
    'form': {'age': 34, 'retirement_age': 67, 'couple': False, 'max_equity': None,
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
    return _run(inputs, form=sharing_form(inputs['form']), scenario_years=scenario_years,
                care_home_until_end=True)


@pytest.fixture(scope="module")
def parents_results() -> dict:
    return _shared(PARENTS)


@pytest.fixture(scope="module")
def parents_view(parents_results) -> FamilyView:
    return shared_view(parents_results, age=66, couple=True, today=TODAY)


@pytest.fixture(scope="module")
def child_alone() -> dict:
    return _run(CHILD, scenario_years=FAMILY_SCENARIO_YEARS)


def test_la_duree_commune_couvre_toute_projection_saisissable() -> None:
    assert FAMILY_SCENARIO_YEARS == MAX_PROJECTION_AGE - MIN_AGE


def test_le_deces_de_la_vue_est_fixe_a_la_mediane_plus_un_ecart_type() -> None:
    form = sharing_form(PARENTS['form'])
    # Couple de 66 ans : dernier survivant médian à 92 ans, écart type 6,4 ans.
    assert form['death_age'] == 98 and not form['death_age_random']


def test_l_ehpad_court_jusqu_au_deces(parents_results) -> None:
    entered = _run(PARENTS, form=sharing_form(PARENTS['form']),
                   scenario_years=FAMILY_SCENARIO_YEARS)
    until_end = np.asarray(parents_results['plan']['capital'])
    as_entered = np.asarray(entered['plan']['capital'])
    # Même séjour pendant les 3 ans saisis (années 19 à 21), puis il continue.
    assert np.allclose(until_end[:22], as_entered[:22])
    assert (until_end[22:] < as_entered[22:]).all()
    assert parents_results['projects_beyond_horizon'] == []


def test_la_vue_porte_une_seule_date_de_transmission(parents_view) -> None:
    assert len(parents_view.scenario_ids) == SCENARIOS
    assert parents_view.children == 2 and parents_view.couple
    assert (parents_view.transmission_years == 98 - 66).all()
    assert parents_view.end_age == 98
    assert (parents_view.net_per_child >= 0).all()
    assert (parents_view.shortfall >= 0).all()
    # Pas de reste à charge là où les enfants reçoivent quelque chose.
    assert (parents_view.shortfall[parents_view.net_per_child > 0] == 0).all()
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


def test_l_heritage_arrive_l_annee_de_la_transmission(parents_view, child_alone) -> None:
    horizon = 67 - 34
    inflows, info = inheritance_inflows(parents_view, horizon)
    assert info['median_year'] == 32
    received = parents_view.net_per_child > 0
    assert info['within'] == pytest.approx(received.mean())
    linked = _run(CHILD, scenario_years=FAMILY_SCENARIO_YEARS, scenario_inflows=inflows)
    alone_plan, plan = child_alone['plan'], linked['plan']
    # La courbe de capital et les placements d'aujourd'hui ne changent pas.
    assert np.allclose(plan['capital'], alone_plan['capital'])
    alone_weights = alone_plan['weights_by_horizon']
    assert np.allclose(plan['weights_by_horizon'][alone_weights.columns], alone_weights)
    # Chaque scénario reçoit le montant de ses propres marchés.
    order = parents_view.aligned(plan['scenario_ids'])
    assert np.allclose(plan['inflows'], order.net_per_child)
    gain = (np.asarray(plan['todays_euros']['net_terminal'])
            - np.asarray(alone_plan['todays_euros']['net_terminal']))
    assert (gain[order.net_per_child > 0] > 0).all()
    waterfall = plan['waterfall']
    assert waterfall.inflows > 0
    assert ("Héritage reçu", waterfall.inflows) in waterfall.as_steps()


def test_un_heritage_apres_la_fin_de_la_projection_n_est_pas_compte(parents_view) -> None:
    inflows, info = inheritance_inflows(parents_view, 30)
    assert info['within'] == 0
    assert family_inflow_text(info, age=34) == (
        "Héritage attendu non compté : il arriverait après la fin de votre projection "
        "(dans 32 ans, à vos 66 ans).")
    early = {**CHILD['form'], 'retirement_age': 64}
    alone = _run(CHILD, form=early, scenario_years=FAMILY_SCENARIO_YEARS)
    linked = _run(CHILD, form=early, scenario_years=FAMILY_SCENARIO_YEARS,
                  scenario_inflows=inflows)
    assert (linked['plan']['inflows'] == 0).all()
    assert np.allclose(linked['plan']['todays_euros']['net_terminal'],
                       alone['plan']['todays_euros']['net_terminal'])


def test_les_textes_de_la_vue(parents_view) -> None:
    lines = family_view_summary(parents_view, recipient_age=34)
    assert lines[0].startswith("Un couple de 66 ans, projection créée le ")
    assert lines[0].endswith("Décès fixé à 98 ans : l'âge médian de la table de l'Insee "
                             "plus un écart type (dernier des deux).")
    middle = float(np.median(parents_view.net_per_child))
    assert lines[1].startswith("Transmission dans 32 ans, à vos 66 ans : environ ")
    assert "pour chacun des 2 enfants" in lines[1]
    assert middle > 0
    text = family_inflow_text({'within': 0.95, 'median_amount': 500_000.0, 'first_year': 32,
                               'median_year': 32, 'last_year': 32}, age=34)
    assert text.startswith("Héritage attendu compté : il arrive dans 32 ans, à vos 66 ans, "
                           "environ 500\u202f000\u202f€ d'aujourd'hui (scénario médian)")


def test_le_reste_a_charge_se_partage_entre_les_enfants() -> None:
    from dataclasses import replace

    view = FamilyView(
        created_on=TODAY, author_age=66, end_age=98, children=2, scenario_years=92,
        random_seed=42, market_assumptions_id='m', yield_curve_id=None,
        tax_regime_id='fr-2026', scenario_ids=('a', 'b', 'c', 'd'),
        transmission_years=np.full(4, 32), net_per_child=np.array([0, 0, 1e5, 2e5]),
        exhausted=np.array([True, True, False, False]), couple=True,
        shortfall=np.array([60_000.0, 100_000.0, 0.0, 0.0]),
    )
    line = family_view_summary(view)[2]
    assert line == ("Reste à charge dans 50% des scénarios : les dépenses, maison de "
                    "retraite comprise, dépassent le patrimoine. Environ 80\u202f000\u202f€ "
                    "d'aujourd'hui en tout dans ces scénarios (médiane), soit "
                    "40\u202f000\u202f€ par enfant à parts égales.")
    covered = replace(view, shortfall=np.zeros(4))
    assert family_view_summary(covered)[2].startswith("Aucun reste à charge")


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
    assert any("pour chacun des 2 enfants" in m.value for m in app.markdown)


def test_l_ecran_compte_l_heritage_chez_l_enfant(parents_view) -> None:
    app = _app(CHILD)
    app.session_state['family_link'] = {'view': parents_view, 'json': parents_view.to_json(),
                                        'counted': False}
    app.run()
    assert any("Transmission dans 32 ans, à vos 66 ans" in m.value for m in app.markdown)
    app.toggle(key="family_counted").set_value(True).run()
    assert app.session_state['family_link']['counted']
    next(b for b in app.button if b.label == "Lancer la projection").click().run()
    assert not app.exception and not app.error
    info = app.session_state['results']['family_link']
    assert info['within'] > 0 and info['median_year'] == 32
    assert any(i.value.startswith("Héritage attendu compté") for i in app.info)
    # Retirer la vue rend le résultat périmé.
    next(b for b in app.button if b.label == "Retirer cette vue").click().run()
    assert app.session_state['family_link'] is None
    assert any("Votre saisie a changé" in w.value for w in app.warning)
