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


# --- Écran Profil -------------------------------------------------------------------

def _app_profile():
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_file('../web_ui/app_enhanced.py', default_timeout=60).run()
    app.session_state['page'] = 'Profile'
    app.run()
    return app


def _set(app, values: dict) -> None:
    for field in app.number_input:
        for label, value in values.items():
            if field.label.startswith(label):
                field.set_value(value)
    next(b for b in app.button if 'Enregistrer' in b.label).click().run()


def test_l_age_de_fin_se_saisit_au_profil_avec_un_repere_insee() -> None:
    app = _app_profile()
    _set(app, {'Âge actuel': 60, 'Âge de départ à la retraite': 64, 'Projeter jusqu': 93})
    assert not app.exception and not app.error
    assert app.session_state['form']['death_age'] == 93
    # Le repère se calcule sur l'âge enregistré, au passage suivant sur la page.
    app.run()
    hint = next(c.value for c in app.caption if 'chance sur 4' in c.value)
    assert f"{suggested_death_age(60, 'F')} ans pour une femme" in hint
    assert f"{suggested_death_age(60, 'M')} ans pour un homme" in hint


def test_un_age_de_fin_avant_la_retraite_est_refuse_a_l_ecran() -> None:
    app = _app_profile()
    _set(app, {'Âge actuel': 60, 'Âge de départ à la retraite': 64, 'Projeter jusqu': 64})
    assert any('postérieur à la retraite' in e.value for e in app.error)
    assert app.session_state['form'] is None or 'death_age' not in (app.session_state['form'] or {})


# --- Dépenses à la retraite -----------------------------------------------------------

def test_les_depenses_changent_quand_le_dernier_adulte_part() -> None:
    earners = [BUDGET['earners'][0], {**BUDGET['earners'][1], 'retirement_year': 18}]
    budget = {**BUDGET, 'earners': earners}
    before = _run({**FORM, 'death_age': 85}, budget)['budget']['table']['expenses']
    after = _run({**FORM, 'death_age': 85},
                 {**budget, 'retirement_expenses_ratio': 0.8})['budget']['table']['expenses']
    # Inchangées tant qu'un adulte travaille (années 0 à 17), × 0,8 ensuite.
    assert after.iloc[:18].tolist() == pytest.approx(before.iloc[:18].tolist())
    assert after.iloc[18:].tolist() == pytest.approx((0.8 * before.iloc[18:]).tolist())


def test_sans_pourcentage_les_depenses_sont_inchangees() -> None:
    plain = _run({**FORM, 'death_age': 85}, BUDGET)['budget']['table']['expenses']
    empty = _run({**FORM, 'death_age': 85},
                 {**BUDGET, 'retirement_expenses_ratio': None})['budget']['table']['expenses']
    assert empty.tolist() == pytest.approx(plain.tolist())


@pytest.mark.parametrize('change, match', [
    ({'expenses_follow_income': True}, 'suivent déjà'),
    ({'retirement_expenses_ratio': -0.1}, 'positif'),
])
def test_depenses_a_la_retraite_refusees(change, match) -> None:
    with pytest.raises(ValueError, match=match):
        _run({**FORM, 'death_age': 85},
             {**BUDGET, 'retirement_expenses_ratio': 0.8, **change})


def test_depenses_a_la_retraite_sans_date_de_depart_refusees() -> None:
    earners = [BUDGET['earners'][0], {**BUDGET['earners'][1], 'retirement_year': None}]
    with pytest.raises(ValueError, match='chaque adulte'):
        # Sans âge de fin : le refus vient du budget lui-même.
        _run(FORM, {**BUDGET, 'earners': earners, 'retirement_expenses_ratio': 0.8})


# --- Maison de retraite au-delà de l'horizon ------------------------------------------

def test_un_projet_qui_deborde_l_horizon_est_signale() -> None:
    from investment_calculator.modules.household_cash_flow import Project

    care = Project('Ehpad', 38, 30_000.0, 30_000.0, 4)
    results = run_projection(build_profile_config({**FORM, 'death_age': 85}),
                             num_scenarios=10, catalog_id='fr-2026', risk_aversion=5.0,
                             couple=True, budget=BUDGET, projects=[care],
                             available_savings=0.0)
    assert results['projects_beyond_horizon'] == ['Ehpad']
    inside = run_projection(build_profile_config({**FORM, 'death_age': 90}),
                            num_scenarios=10, catalog_id='fr-2026', risk_aversion=5.0,
                            couple=True, budget=BUDGET, projects=[care],
                            available_savings=0.0)
    assert inside['projects_beyond_horizon'] == []


# --- Transmission (chantier 3 PR 4) -----------------------------------------------

def test_les_enfants_recoivent_tout_le_patrimoine() -> None:
    """Deux enfants, couple : tout le patrimoine, avant impôt de sortie, leur revient."""
    import numpy as np

    budget = {**BUDGET, 'children_ages': [10, 12], 'children_end_age': 20}
    results = _run({**FORM, 'death_age': 85}, budget)
    heirs = results['transmission']
    assert (heirs.children, heirs.parents) == (2, 2)
    plan = results['plan']
    index = plan['todays_euros']['price_index'][:, -1]
    estate = (plan['net_terminal'] + sum(plan['exit_tax'].values())) / index
    # Les prélèvements sociaux dus au décès (validés) sont la seule part qui ne leur revient pas.
    received = (heirs.gross_per_child + heirs.social_contributions_per_child) * 2
    np.testing.assert_allclose(received, np.clip(estate, 0, None))
    assert (heirs.social_contributions_per_child >= 0).all()
    assert (heirs.taxes_per_child >= 0).all()
    assert (heirs.net_per_child <= heirs.gross_per_child).all()


def test_sans_enfant_ou_sans_age_de_fin_pas_de_transmission() -> None:
    assert _run({**FORM, 'death_age': 85}, BUDGET)['transmission'] is None
    one_child = {**BUDGET, 'children_ages': [10], 'children_end_age': 20}
    assert _run(FORM, one_child)['transmission'] is None


SAISIE_DECES = {
    "format": "financyou-saisie/1",
    "form": {"age": 40, "retirement_age": 60, "couple": True, "max_equity": None,
             "min_bond": None, "death_age": 92},
    "holdings": [{"placement": "pea_actions", "value": 30000.0, "contributions": 20000.0,
                  "years_held": 6.0}],
    "projects": [], "available_savings": 5000.0,
    "budget": {
        "earners": [
            {"taxable_income": 28000.0, "annual_growth": 0.01, "retirement_year": 20,
             "replacement_rate": 0.6},
            {"taxable_income": 22000.0, "annual_growth": 0.01, "retirement_year": 20,
             "replacement_rate": 0.55},
        ],
        "rent": 10800.0, "home": {"owner": False, "value": None, "loan": None},
        "dependent_years": [], "children_ages": [8, 11], "children_end_age": 20,
        "future_children": [], "childcare_cost": None, "expenses_follow_income": False,
        "current_expenses": 30000.0, "retirement_expenses_ratio": 0.75,
    },
    "loans": [], "properties": [], "work_changes": [], "rental_regime": "micro_foncier",
}


def test_l_ecran_dit_ce_que_les_enfants_recevraient() -> None:
    import json

    from web_ui.saved_inputs import load_inputs

    app = _app_profile()
    for key, value in load_inputs(json.dumps(SAISIE_DECES)).items():
        app.session_state[key] = value
    app.session_state['page'] = 'Projection'
    app.run()
    next(b for b in app.button if b.label == "Lancer la projection").click().run()
    assert not app.exception
    html = " ".join(m.value for m in app.markdown)
    assert "### Ce que vos enfants recevraient" in html
    assert "À vos 92 ans, chaque enfant recevrait environ" in html
    assert "après droits de succession, dans le scénario médian" in html
    assert "Les sommes gardées jusqu'au bout sont placées selon ce que vos enfants" in html
    assert any("la moitié transmise par chaque parent" in c.value for c in app.caption)
    rows = app.table[0].value.index.tolist()
    # L'épargne existante en PEA a des gains : prélèvements sociaux dus au décès.
    assert rows == ["Reçu avant prélèvements et droits", "Prélèvements sociaux dus au décès",
                    "dont assurance-vie, après prélèvements",
                    "Droits de succession et prélèvement sur l'assurance-vie",
                    "Reçu après droits"]


def test_les_sommes_transmises_sont_placees_pour_les_enfants(monkeypatch) -> None:
    """
    Avec des enfants, les tranches gardées jusqu'au décès ont leur propre
    répartition (clé None) ; les enfants reçoivent davantage en médiane, et
    l'assurance-vie versée reste sous l'abattement de chaque parent.

    Scénarios du GSE simple (PR B3) : sur la courbe 2018 du GSE stochastique,
    le fonds euros au-delà de l'abattement (20 %) rapporte encore plus que les
    autres placements, et l'optimiseur dépasse l'abattement. Ce test porte sur
    le mécanisme de la borne, pas sur un niveau de taux.
    """
    import numpy as np

    import web_ui.pipeline as pipeline

    monkeypatch.setattr(pipeline, 'USE_STOCHASTIC_GSE', False)

    budget = {**BUDGET, 'children_ages': [10, 12], 'children_end_age': 20}
    results = run_projection(build_profile_config({**FORM, 'death_age': 85}),
                             num_scenarios=100, catalog_id='fr-2026', risk_aversion=5.0,
                             couple=True, budget=budget)
    after, before = results['transmission'], results['transmission_before_heirs']
    assert np.median(after.net_per_child) > np.median(before.net_per_child)
    rates = results['plan']['heir_rates']
    assert (rates.estate, rates.life_insurance_beyond) == (0.20, 0.20)
    per_parent = np.median(after.life_insurance_per_child) / 2
    assert 0 < per_parent <= 152_500


def test_la_residence_principale_entre_dans_la_succession() -> None:
    """Même budget, sans loyer : propriétaire ou non d'une résidence payée."""
    import numpy as np

    from web_ui.pipeline import home_net_values, real_estate_at_horizon

    form = {**FORM, 'death_age': 90}
    children = {**BUDGET, 'children_ages': [10, 12], 'children_end_age': 20}
    tenant = _run(form, {**children, 'home': {'owner': False, 'value': None, 'loan': None}})
    owner_budget = {**children, 'home': {'owner': True, 'value': 300_000.0, 'loan': None}}
    owner = _run(form, owner_budget)
    assert tenant['transmission'].real_estate_per_child is None
    estate = owner['transmission'].real_estate_per_child
    assert estate is not None and (estate > 0).all()
    assert np.median(owner['transmission'].gross_per_child) > np.median(
        tenant['transmission'].gross_per_child)
    # La valeur comptée est la dernière année de la valeur nette du logement.
    scenarios = owner['scenarios']['scenarios']
    horizon = 90 - FORM['age']
    values = real_estate_at_horizon(owner_budget, scenarios, horizon, 0.0)
    assert values is not None
    np.testing.assert_allclose(values.to_numpy(),
                               home_net_values(owner_budget['home'], scenarios, horizon)[:, -1])
    assert real_estate_at_horizon(children, scenarios, horizon, 0.0) is None


# --- Loi de l'âge de décès (mode expert, choix de seb du 2026-12-13) -------------

def test_dernier_survivant_d_un_couple_a_la_main() -> None:
    from investment_calculator.modules.longevity import death_age_outlook

    single = death_age_outlook(40, couple=False)
    couple = death_age_outlook(40, couple=True)
    s = single.alive_at(92)
    assert couple.alive_at(92) == pytest.approx(1 - (1 - s) ** 2)
    assert single.alive_at(40) == couple.alive_at(40) == 1.0
    assert single.alive_at(39) is None and single.alive_at(105) is None
    # Le dernier survivant vit plus longtemps qu'une personne seule.
    assert couple.age_with(0.5) > single.age_with(0.5)
    assert single.age_with(0.25) == suggested_death_age(40)


def test_age_atteint_lu_dans_la_table() -> None:
    from investment_calculator.modules.longevity import death_age_outlook

    outlook = death_age_outlook(40, couple=True)
    reached = outlook.age_with(0.25)
    assert reached is not None
    assert outlook.alive_at(reached) <= 0.25 < outlook.alive_at(reached - 1)
    assert outlook.age_with(1e-9) is None


def test_le_mode_expert_dit_la_part_des_vies_plus_longues() -> None:
    import json

    from web_ui.saved_inputs import load_inputs

    app = _app_profile()
    for key, value in load_inputs(json.dumps(SAISIE_DECES)).items():
        app.session_state[key] = value
    app.session_state['page'] = 'Projection'
    app.run()
    next(b for b in app.button if b.label == "Lancer la projection").click().run()
    assert not app.exception
    html = " ".join(m.value for m in app.markdown)
    assert "Le plan finance votre retraite jusqu'à 92 ans" in html
    assert "l'un de vous deux au moins serait encore en vie à 92 ans" in html
    assert any(m.label == "Encore en vie avec une chance sur 2" and m.value == "92 ans"
               for m in app.metric)


# --- Âge de décès tiré dans chaque scénario (choix de seb du 2026-12-13) -------------

def test_age_de_prudence_atteint_une_fois_sur_dix() -> None:
    from investment_calculator.modules.longevity import (
        PRUDENCE_SURVIVAL_PROBABILITY,
        death_age_outlook,
        prudence_age,
    )

    outlook = death_age_outlook(40, couple=True)
    age = prudence_age(40, couple=True)
    assert age == outlook.age_with(PRUDENCE_SURVIVAL_PROBABILITY) == 100
    assert prudence_age(40, couple=False) < age


def test_ages_tires_suivent_la_table() -> None:
    import numpy as np

    from investment_calculator.modules.longevity import death_age_outlook, draw_death_ages

    drawn = draw_death_ages(40, couple=True, size=20_000)
    outlook = death_age_outlook(40, couple=True)
    np.testing.assert_array_equal(drawn, draw_death_ages(40, couple=True, size=20_000))
    assert drawn.min() >= 40 and drawn.max() <= outlook.ages[-1]
    # Mort après 92 ans exactement quand on est encore en vie à 93 ans.
    assert np.mean(drawn > 92) == pytest.approx(outlook.alive_at(93), abs=0.01)
    with pytest.raises(ValueError, match="au moins un"):
        draw_death_ages(40, couple=True, size=0)


def test_tirage_sans_age_de_prudence_refuse() -> None:
    with pytest.raises(ValueError, match="âge de prudence"):
        build_profile_config({**FORM, 'death_age_random': True, 'death_age': None})


def test_deces_tire_dans_chaque_scenario() -> None:
    import numpy as np

    from investment_calculator.modules.longevity import RANDOM_GAPS, prudence_age
    from web_ui.pipeline import build_projects

    end = prudence_age(FORM['age'], couple=True)
    budget = {**BUDGET, 'children_ages': [10, 12], 'children_end_age': 20}
    stay = {'name': 'Ehpad', 'start_year': 40, 'initial_payment': 0.0,
            'annual_payment': 6_000.0, 'duration_years': 3, 'resale': 0.0,
            'template': 'care_home'}
    results = run_projection(
        build_profile_config({**FORM, 'death_age': end, 'death_age_random': True}),
        num_scenarios=10, catalog_id='fr-2026', risk_aversion=5.0, couple=True,
        budget=budget, projects=build_projects([stay]), available_savings=0.0,
    )
    draw = results['death_draw']
    horizon = end - FORM['age']
    assert draw.death_years.shape == (10,)
    assert results['transmission'] is draw.transmission
    assert draw.transmission.net_per_child.size == int((~draw.outlived).sum())
    np.testing.assert_array_equal(draw.outlived, draw.death_years > horizon)
    assert results['transmission_before_heirs'] is None
    assert results['death_draw_gaps'] == RANDOM_GAPS
    # Le séjour en Ehpad va de l'âge d'entrée jusqu'à l'âge de prudence.
    assert results['projects_beyond_horizon'] == []
    # La réduction d'impôt Ehpad (validée) suit chaque année du séjour, l'année d'après.
    reduction = results['budget']['table']['care_home_reduction']
    assert (reduction.loc[41:horizon] > 0).all() and (reduction.loc[:40] == 0).all()


def test_le_profil_propose_l_age_tire_au_hasard() -> None:
    from investment_calculator.modules.longevity import prudence_age

    app = _app_profile()
    next(c for c in app.checkbox if 'tiré au hasard' in c.label).check()
    _set(app, {'Âge actuel': 40, 'Âge de départ à la retraite': 64})
    assert not app.exception and not app.error
    form = app.session_state['form']
    assert form['death_age_random'] is True
    assert form['death_age'] == prudence_age(40, couple=False)


def test_l_ecran_dit_l_age_tire_et_les_vies_plus_longues() -> None:
    import json

    from investment_calculator.modules.longevity import prudence_age
    from web_ui.saved_inputs import load_inputs

    app = _app_profile()
    for key, value in load_inputs(json.dumps(SAISIE_DECES)).items():
        app.session_state[key] = value
    form = dict(app.session_state['form'])
    form.update(death_age=prudence_age(int(form['age']), couple=bool(form['couple'])),
                death_age_random=True)
    app.session_state['form'] = form
    app.session_state['page'] = 'Projection'
    app.run()
    next(b for b in app.button if b.label == "Lancer la projection").click().run()
    assert not app.exception
    html = " ".join(m.value for m in app.markdown)
    assert "Au décès, à un âge tiré au hasard dans chaque scénario," in html
    assert "l'âge jusqu'auquel le plan finance vos dépenses" in html


def test_la_fenetre_prudente_commence_a_l_age_median() -> None:
    from investment_calculator.modules.longevity import death_age_window, draw_death_ages

    assert death_age_window(66, couple=True, sigmas=2.0) == (92, 104)
    median, last = death_age_window(40, couple=False, sigmas=1.0)
    assert median < last < 105
    assert death_age_window(40, couple=False, sigmas=0.0)[1] == median
    ages = draw_death_ages(66, couple=True, size=1_000, window=(92, 104))
    assert ages.min() >= 92 and ages.max() <= 104
    with pytest.raises(ValueError, match="positif"):
        death_age_window(40, couple=False, sigmas=-1.0)
