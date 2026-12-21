"""
Projections associées dans l'application (ADR 0009) : vue partagée d'une
projection (décès fixé à l'âge médian plus un écart type, Ehpad jusque-là, reste à
charge), héritage compté chez le proche, écrans Partager et Associer.
"""

from __future__ import annotations

import copy
import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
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
    family_flows,
    run_projection,
    savings_draws,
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
                care_home_until_end=True, shortfall_years=True)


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
    assert parents_view.shortfall_by_year.shape == (SCENARIOS, FAMILY_SCENARIO_YEARS + 1)
    assert (parents_view.shortfall_by_year[:, 98 - 66 + 1:] == 0).all()
    assert parents_view.scenario_years == FAMILY_SCENARIO_YEARS
    check_view(parents_view, num_scenarios=SCENARIOS, catalog_id='fr-2026', today=TODAY)


def test_une_projection_hors_duree_commune_ne_se_partage_pas() -> None:
    with pytest.raises(ValueError, match="durée commune"):
        shared_view(_shared(PARENTS, scenario_years=None), age=66, couple=True,
                    today=TODAY)


# Le fils, avec une retraite saisie : il peut partager sa propre vue.
CHILD_RETIRING = {**CHILD, 'budget': {**CHILD['budget'], 'earners': [
    {**CHILD['budget']['earners'][0], 'retirement_year': 33, 'replacement_rate': 0.6}]}}


def test_une_projection_sans_enfant_partage_son_reste_a_charge() -> None:
    view = shared_view(_shared(CHILD_RETIRING), age=34, couple=False, today=TODAY)
    assert view.children == 0 and not view.received.any()
    assert (view.net_per_child == 0).all()
    lines = family_view_summary(view)
    assert lines[1] == "Pas d'enfant héritier dans cette projection : aucune transmission."
    # Ses parents qui l'associent ne reçoivent rien de lui : seul son reste à charge compte.
    flows, info = family_flows(view, 30, from_parents=False)
    assert info['inheritance'] is None
    assert (flows['amount'] <= 0).all()


def test_l_heritage_arrive_l_annee_de_la_transmission(parents_view, child_alone) -> None:
    horizon = 67 - 34
    inflows, info = family_flows(parents_view, horizon, from_parents=True)
    assert info['inheritance']['median_year'] == 32
    received = parents_view.net_per_child > 0
    assert info['inheritance']['within'] == pytest.approx(received.mean())
    linked = _run(CHILD, scenario_years=FAMILY_SCENARIO_YEARS, scenario_inflows=inflows)
    alone_plan, plan = child_alone['plan'], linked['plan']
    # La courbe de capital et les placements d'aujourd'hui ne changent pas.
    assert np.allclose(plan['capital'], alone_plan['capital'])
    alone_weights = alone_plan['weights_by_horizon']
    assert np.allclose(plan['weights_by_horizon'][alone_weights.columns], alone_weights)
    # Chaque scénario reçoit le montant de ses propres marchés.
    order = parents_view.aligned(plan['scenario_ids'])
    assert np.allclose(plan['inflows'], order.net_per_child)
    assert np.allclose(plan['outflows'], order.shortfall_by_year[:, :horizon + 1].sum(axis=1))
    gain = (np.asarray(plan['todays_euros']['net_terminal'])
            - np.asarray(alone_plan['todays_euros']['net_terminal']))
    assert (gain[order.net_per_child > 0] > 0).all()
    waterfall = plan['waterfall']
    assert waterfall.inflows > 0
    assert ("Héritage reçu", waterfall.inflows) in waterfall.as_steps()


def test_un_heritage_apres_la_fin_de_la_projection_n_est_pas_compte(parents_view) -> None:
    inflows, info = family_flows(parents_view, 30, from_parents=True)
    assert info['inheritance']['within'] == 0
    assert family_inflow_text(info, age=34, from_parents=True).startswith(
        "Héritage attendu non compté : il arriverait après la fin de votre projection "
        "(dans 32 ans, à vos 66 ans).")
    early = {**CHILD['form'], 'retirement_age': 64}
    alone = _run(CHILD, form=early, scenario_years=FAMILY_SCENARIO_YEARS)
    linked = _run(CHILD, form=early, scenario_years=FAMILY_SCENARIO_YEARS,
                  scenario_inflows=inflows)
    assert (linked['plan']['inflows'] == 0).all()
    paid = linked['plan']['outflows']
    late = paid == 0
    assert np.allclose(np.asarray(linked['plan']['todays_euros']['net_terminal'])[late],
                       np.asarray(alone['plan']['todays_euros']['net_terminal'])[late])


def test_le_reste_a_charge_des_parents_est_paye_par_l_enfant(parents_view, child_alone) -> None:
    # Reste à charge fictif : 20 000 € par an de 25 à 27 ans d'ici, un scénario sur deux.
    from dataclasses import replace

    by_year = np.zeros_like(parents_view.shortfall_by_year)
    paying = np.arange(SCENARIOS) % 2 == 0
    by_year[paying, 25:28] = 20_000.0
    view = replace(parents_view, shortfall_by_year=by_year)
    flows, info = family_flows(view, 33, from_parents=True)
    assert info['cost'] == {'share': 0.5, 'median_total': 60_000.0, 'first_year': 25,
                            'beyond': 0.0}
    linked = _run(CHILD, scenario_years=FAMILY_SCENARIO_YEARS, scenario_inflows=flows)
    plan = linked['plan']
    order = view.aligned(plan['scenario_ids'])
    assert np.allclose(plan['outflows'], order.shortfall)
    assert np.allclose(plan['capital'], child_alone['plan']['capital'])
    waterfall = plan['waterfall']
    assert ("Reste à charge d'un proche payé", -waterfall.outflows) in waterfall.as_steps()
    # À héritage égal, un scénario qui paie finit plus bas que s'il ne payait pas.
    without = _run(CHILD, scenario_years=FAMILY_SCENARIO_YEARS,
                   scenario_inflows=family_flows(parents_view, 33, from_parents=True)[0])
    loss = (np.asarray(without['plan']['todays_euros']['net_terminal'])
            - np.asarray(plan['todays_euros']['net_terminal']))
    pays = order.shortfall > 0
    assert (loss[pays] > 0).all() and np.allclose(loss[~pays], 0.0)
    text = family_inflow_text(info, age=34, from_parents=True)
    assert ("Reste à charge de vos parents payé par vous dans 50% des scénarios, à partir "
            "de vos 59 ans (médiane) : environ 60\u202f000\u202f€ d'aujourd'hui en tout") in text


def test_les_textes_de_la_vue(parents_view) -> None:
    lines = family_view_summary(parents_view, recipient_age=34)
    assert lines[0].startswith("Un couple de 66 ans, projection créée le ")
    assert lines[0].endswith("Décès fixé à 98 ans : l'âge médian de la table de l'Insee "
                             "plus un écart type (dernier des deux).")
    middle = float(np.median(parents_view.net_per_child))
    assert lines[1].startswith("Transmission dans 32 ans, à vos 66 ans : environ ")
    assert "pour chacun des 2 enfants" in lines[1]
    assert middle > 0
    info = {'inheritance': {'within': 0.95, 'median_amount': 500_000.0, 'median_year': 32},
            'cost': {'share': 0.0, 'median_total': 0.0, 'first_year': None, 'beyond': 0.0}}
    text = family_inflow_text(info, age=34, from_parents=True)
    assert "Aucun reste à charge de vos parents pendant votre projection." in text
    assert text.startswith("Héritage attendu compté : il arrive dans 32 ans, à vos 66 ans, "
                           "environ 500\u202f000\u202f€ d'aujourd'hui (scénario médian)")


def test_le_reste_a_charge_est_presente_en_total() -> None:
    from dataclasses import replace

    by_year = np.zeros((4, 93))
    by_year[0, 20:23] = 20_000.0
    by_year[1, 22:27] = 20_000.0
    view = FamilyView(
        created_on=TODAY, author_age=66, end_age=98, children=2, scenario_years=92,
        random_seed=42, market_assumptions_id='m', yield_curve_id=None,
        tax_regime_id='fr-2026', scenario_ids=('a', 'b', 'c', 'd'),
        transmission_years=np.full(4, 32), net_per_child=np.array([0, 0, 1e5, 2e5]),
        exhausted=np.array([True, True, False, False]), couple=True,
        shortfall_by_year=by_year,
    )
    assert family_view_summary(view)[2] == (
        "Reste à charge dans 50% des scénarios : les dépenses, maison de retraite "
        "comprise, épuisent l'épargne liquide ; il commence dans 21 ans (médiane). Environ "
        "80\u202f000\u202f€ d'aujourd'hui en tout dans ces scénarios (médiane), payés par "
        "le proche qui associe cette vue.")
    covered = replace(view, shortfall_by_year=np.zeros((4, 93)))
    assert family_view_summary(covered)[2].startswith("Aucun reste à charge")


def _parents_with_care_home(monthly: float) -> dict:
    parents = copy.deepcopy(PARENTS)
    parents['projects'][0] = {**project_row('care_home', "Ehpad", {
        'start': 19, 'monthly': monthly, 'years': 3}), 'template': 'care_home'}
    return parents


def test_l_apport_pris_sur_l_epargne_ramene_la_courbe_a_zero() -> None:
    capital = pd.Series([10.0, -5.0, 3.0, -20.0, -30.0])
    draws, apports = savings_draws(capital, inflation=0.0, todays_euros=True)
    # Arrondi au centime supérieur, pour ne laisser aucun résidu négatif.
    np.testing.assert_allclose(draws, [0, 5, 0, 15, 10], atol=0.011)
    assert [a.start_year for a in apports] == [1, 3, 4]
    np.testing.assert_allclose([a.initial_payment for a in apports], [-5, -15, -10],
                               atol=0.011)
    # En euros de l'époque, l'apport est rendu en euros d'aujourd'hui.
    draws, _ = savings_draws(pd.Series([0.0, -11.0]), inflation=0.1, todays_euros=False)
    np.testing.assert_allclose(draws, [0, 10], atol=0.011)


def test_l_epargne_deja_placee_finance_ce_que_la_courbe_ne_finance_pas() -> None:
    # 3 000 € par mois d'Ehpad dès 85 ans : la courbe devient négative à 93 ans,
    # mais les 180 000 € d'assurance-vie couvrent ce qui manque. Avant : refusé.
    results = _run(_parents_with_care_home(3_000), form=sharing_form(PARENTS['form']),
                   scenario_years=FAMILY_SCENARIO_YEARS, care_home_until_end=True)
    drawn = results['plan']['savings_draws']
    assert 0 < drawn.sum() < 180_000
    assert results['capital_timeline']['capital'].min() >= 0
    assert any("épargne liquide déjà placée" in gap for gap in results["plan"]["known_gaps"])
    waterfall = results['plan']['waterfall']
    assert dict(waterfall.as_steps())["Épargne déjà placée réutilisée"] < 0


def test_une_epargne_illiquide_ne_finance_pas_ce_que_la_courbe_ne_finance_pas() -> None:
    # Les mêmes 180 000 €, mais en SCPI détenue en direct : on ne peut pas en
    # retirer une partie pour payer l'Ehpad. La projection est refusée.
    parents = _parents_with_care_home(3_000)
    parents['holdings'] = [{'placement': 'scpi_direct', 'value': 180_000.0,
                            'contributions': 150_000.0, 'years_held': 15.0}]
    with pytest.raises(ValueError, match="épargne liquide déjà placée ne suffit pas"):
        _run(parents, form=sharing_form(PARENTS['form']),
             scenario_years=FAMILY_SCENARIO_YEARS, care_home_until_end=True)


def test_au_dela_de_l_epargne_placee_le_deficit_devient_un_reste_a_charge() -> None:
    parents = _parents_with_care_home(6_000)
    with pytest.raises(ValueError, match="épargne liquide déjà placée ne suffit pas"):
        _run(parents, form=sharing_form(PARENTS['form']),
             scenario_years=FAMILY_SCENARIO_YEARS, care_home_until_end=True)
    view = shared_view(_shared(parents), age=66, couple=True, today=TODAY)
    short = view.shortfall > 0
    assert short.any()
    # Le reste à charge commence quand l'épargne liquide est épuisée, la maison
    # n'est pas vendue pour le payer : elle revient aux enfants, dette payée.
    assert (view.net_per_child[short] > 0).all()
    assert view.net_per_child[short].max() < view.net_per_child[~short].max()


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
                                        'counted': False, 'from_parents': True}
    app.run()
    assert any("Transmission dans 32 ans, à vos 66 ans" in m.value for m in app.markdown)
    app.toggle(key="family_counted").set_value(True).run()
    assert app.session_state['family_link']['counted']
    next(b for b in app.button if b.label == "Lancer la projection").click().run()
    assert not app.exception and not app.error
    info = app.session_state['results']['family_link']
    assert info['from_parents'] and info['inheritance']['median_year'] == 32
    assert any(i.value.startswith("Héritage attendu compté") and "de vos parents" in i.value
               for i in app.info)
    # Dire que la vue est celle d'un enfant retire l'héritage du calcul.
    app.radio(key="family_relation").set_value(False).run()
    assert not app.session_state['family_link']['from_parents']
    assert any("Votre saisie a changé" in w.value for w in app.warning)
    # Retirer la vue rend le résultat périmé.
    next(b for b in app.button if b.label == "Retirer cette vue").click().run()
    assert app.session_state['family_link'] is None
    assert any("Votre saisie a changé" in w.value for w in app.warning)
