"""
Divorce ou séparation (ADR 0013) : règles, budget d'une personne seule, partage de
l'épargne et du logement, projection et écran.

Le calcul est comparé à des montants posés à la main ou à un chemin de calcul
différent.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import web_ui.pipeline as pipeline
from investment_calculator.modules.consumption_units import load_consumption_scale
from investment_calculator.modules.divorce import (
    Divorce,
    budget_after_divorce,
    buyout_loan,
    home_settlement,
    load_divorce_rules,
    single_parent_shares,
    single_parent_tax,
)
from investment_calculator.modules.household_budget import Earner, household_budget
from investment_calculator.modules.household_cash_flow import Project, project_flows
from investment_calculator.tax_regime import TaxRegime, load_regime

FR = load_regime("FR", 2026)
RULES = load_divorce_rules(FR)
YOU, EX = Earner(40_000.0, 0.01, 15, 0.6), Earner(50_000.0, 0.0, 12, 0.5)
COMPLEX = Path(__file__).parent.parent / "web_ui" / "data" / "saisie-foyer-complexe.json"

ROW = {'year': 5, 'savings_share': 0.5, 'home_share': 0.5, 'keeps_home': False,
       'rent': 12_000.0, 'children_residence': 'shared', 'child_support': 0.0,
       'compensatory_payment': 0.0, 'loans_share': 0.5, 'buyout_loan': None}


def _divorce(**changes) -> Divorce:
    base = dict(year=4, savings_share=0.5, home_share=0.5, keeps_home=False, rent=9_600.0,
                children_residence="shared", child_support=0.0, compensatory_payment=0.0,
                loans_share=0.5)
    return Divorce(**{**base, **changes})


def test_sans_validation_les_regles_sont_refusees() -> None:
    document = copy.deepcopy(FR.document)
    document["divorce"]["validation"]["validated_by"] = None
    with pytest.raises(ValueError, match="ne sont pas validées"):
        load_divorce_rules(TaxRegime(document, FR.source))


@pytest.mark.parametrize(("children", "residence", "expected"), [
    (1, "me", 1.0), (2, "me", 1.5), (3, "me", 2.5),
    (1, "shared", 0.5), (2, "shared", 1.0), (3, "shared", 1.5),
    (2, "other", 0.0), (0, "me", 0.0),
])
def test_parts_du_parent_isole(children, residence, expected) -> None:
    """Totaux publiés par justice.fr, moins la part du parent."""
    assert single_parent_shares(FR, RULES, children=children,
                                residence=residence) == pytest.approx(expected)


@pytest.mark.parametrize(("extra", "cap"), [(1.0, 4_262), (0.5, 2_131), (1.5, 4_262 + 1_807)])
def test_plafond_du_parent_isole(extra, cap) -> None:
    alone = FR.income_tax_due(150_000.0, shares=1.0)
    assert alone - single_parent_tax(FR, RULES, 150_000.0, extra) == pytest.approx(cap)
    # À revenu modeste le plafond ne joue pas.
    assert single_parent_tax(FR, RULES, 25_000.0, extra) == pytest.approx(
        FR.income_tax_due(25_000.0, shares=1 + extra))


@pytest.mark.parametrize("changes", [
    {"year": 0}, {"savings_share": 0.0}, {"home_share": 1.2}, {"rent": -1.0},
    {"children_residence": "nowhere"}, {"children_residence": "me", "child_support": -1.0},
    {"children_residence": "other", "child_support": 1.0}, {"buyout_rate": 0.03},
    {"buyout_rate": 0.03, "buyout_years": 10},
])
def test_saisie_incoherente_refusee(changes) -> None:
    with pytest.raises(ValueError):
        _divorce(**changes)


def _tables(divorce: Divorce, *, ages=(), end_age=None, inflation=0.02, **kwargs):
    scale = load_consumption_scale()
    from investment_calculator.modules.consumption_units import household_units
    units = household_units(scale, adults=2, child_ages=ages, end_age=end_age, horizon=20)
    years = [max(end_age - a, 0) for a in ages] if ages else []
    couple = household_budget(
        FR, [YOU, EX], horizon=20, current_expenses=36_000.0, rent=12_000.0,
        dependent_years=years, consumption_units=units.tolist(), child_ages=ages,
        child_end_age=end_age, expenses_follow_income=False, inflation=inflation)
    options = dict(home_loan=None, other_loans=[], expenses_follow_income=False,
                   retirement_expenses_ratio=None)
    after = budget_after_divorce(
        couple, FR, RULES, divorce, YOU, scale=scale, couple_units_0=float(units[0]),
        child_ages=ages, child_end_age=end_age, childcare_cost=0.0, inflation=inflation,
        **{**options, **kwargs})
    return couple, after


def test_sans_enfant_le_budget_est_celui_d_une_personne_seule() -> None:
    """Après le divorce : exactement household_budget d'un adulte, 1 / 1,5 des dépenses."""
    couple, after = _tables(_divorce())
    alone = household_budget(FR, [YOU], horizon=20, current_expenses=36_000.0 / 1.5,
                             rent=9_600.0, expenses_follow_income=False, inflation=0.02)
    pd.testing.assert_frame_equal(after.loc[:3, couple.columns], couple.loc[:3])
    pd.testing.assert_frame_equal(after.loc[4:, alone.columns], alone.loc[4:])


def test_pension_versee_deduite_et_plafonnee_a_la_majorite() -> None:
    divorce = _divorce(children_residence="other", child_support=-9_600.0)
    _, after = _tables(divorce, ages=(12,), end_age=21, inflation=0.0)
    salary = 40_000.0 * 1.01 ** 5  # l'enfant a 17 ans
    assert after["child_support"][5] == -9_600.0
    assert after["income_tax"][5] == pytest.approx(FR.income_tax_due(salary - 9_600.0))
    salary = 40_000.0 * 1.01 ** 6  # 18 ans : 6 855 € au plus
    assert after["income_tax"][6] == pytest.approx(FR.income_tax_due(salary - 6_855.0))
    assert after["child_support"][9] == 0.0  # 21 ans : plus à charge


def test_pension_recue_imposee_et_neutre_en_residence_alternee() -> None:
    _, after = _tables(_divorce(children_residence="me", child_support=3_600.0),
                       ages=(5,), end_age=21, inflation=0.0)
    income = 40_000.0 * 1.01 ** 4 + 3_600.0 - 454.0  # abattement minimal d'une pension
    assert after["income_tax"][4] == pytest.approx(
        max(FR.income_tax_due(income, shares=2.0), FR.income_tax_due(income) - 4_262))
    with_support = _tables(_divorce(child_support=-3_600.0), ages=(5,), end_age=21)[1]
    without = _tables(_divorce(), ages=(5,), end_age=21)[1]
    np.testing.assert_allclose(with_support["income_tax"], without["income_tax"])


def test_les_depenses_suivent_la_residence_des_enfants() -> None:
    expenses = {}
    for residence in ("me", "shared", "other"):
        _, after = _tables(_divorce(children_residence=residence), ages=(5,), end_age=21,
                           inflation=0.0)
        expenses[residence] = after["expenses"][4]
    per_unit = 36_000.0 / 1.8
    assert expenses["me"] == pytest.approx(1.3 * per_unit)
    assert expenses["shared"] == pytest.approx(1.15 * per_unit)
    assert expenses["other"] == pytest.approx(per_unit)


def test_prestation_compensatoire_reduit_l_impot_de_l_annee() -> None:
    base = _tables(_divorce(), inflation=0.0)[1]["income_tax"]
    small = _tables(_divorce(compensatory_payment=-10_000.0), inflation=0.0)[1]["income_tax"]
    large = _tables(_divorce(compensatory_payment=-80_000.0), inflation=0.0)[1]["income_tax"]
    received = _tables(_divorce(compensatory_payment=80_000.0), inflation=0.0)[1]["income_tax"]
    assert base[4] - small[4] == pytest.approx(2_500.0)
    assert large[4] == pytest.approx(max(base[4] - 7_625.0, 0.0))
    np.testing.assert_allclose(received, base)
    np.testing.assert_allclose(small.drop(4), base.drop(4))


def test_partage_du_logement() -> None:
    values = np.array([300_000.0, -20_000.0])
    np.testing.assert_allclose(home_settlement(values, _divorce(home_share=0.4), RULES),
                               [120_000.0 * 0.989, -8_000.0])
    kept = _divorce(home_share=0.4, keeps_home=True)
    np.testing.assert_allclose(home_settlement(values, kept, RULES),
                               [-180_000.0 - 120_000.0 * 0.011, 12_000.0])


def test_credit_de_rachat() -> None:
    divorce = _divorce(keeps_home=True, buyout_rate=0.03, buyout_years=20)
    loan = buyout_loan(divorce, 100_000.0)
    # La valeur actuelle des annuités redonne la somme empruntée.
    assert sum(loan.annual_payment / 1.03 ** k for k in range(1, 21)) == pytest.approx(100_000.0)
    free = buyout_loan(_divorce(keeps_home=True, buyout_rate=0.0, buyout_years=20), 100_000.0)
    assert free.annual_payment == 5_000.0


def test_un_projet_commun_ne_compte_avant_le_divorce_que_pour_sa_part() -> None:
    project = Project("études", 2, 1_000.0, 1_000.0, 3, share_until=4, early_share=0.4)
    np.testing.assert_allclose(project_flows(project, 6), [0, 0, 400, 400, 1_000, 1_000, 0])


def _run(divorce, *, form=None, projects=True, **budget):
    data = json.loads(COMPLEX.read_text(encoding='utf-8'))
    config = pipeline.build_profile_config({**data['form'], **(form or {}),
                                            'annual_income': 93_300.0,
                                            'holdings': data['holdings']})
    return pipeline.run_projection(
        config, num_scenarios=50, catalog_id='fr-2026', risk_aversion=5.0, couple=True,
        projects=pipeline.build_projects(data['projects']) if projects else [],
        available_savings=40_000.0,
        budget={**data['budget'], 'loans': [], 'properties': [], 'work_changes': [],
                'divorce': divorce, **budget})


def test_la_part_gardee_est_exacte_dans_chaque_scenario() -> None:
    """
    Locataires, sans rien d'autre qui change : garder 100 % ou 50 % de l'épargne
    ne diffère, scénario par scénario, que par la moitié de la valeur d'avant. La
    tolérance de 0,5 % vient de l'optimiseur : la répartition dépend un peu du
    montant placé (abattements, plafonds des enveloppes).
    """
    tenant = {'home': {'owner': False, 'value': None, 'loan': None}, 'rent': 12_000.0}
    half = _run(ROW, projects=False, **tenant)
    whole = _run({**ROW, 'savings_share': 1.0}, projects=False, **tenant)
    before = slice(None, 5)
    np.testing.assert_allclose(half['plan']['value_paths'][:, before],
                               whole['plan']['value_paths'][:, before] / 2, rtol=5e-3)
    # Le couple d'avant est le même, quelle que soit la part gardée.
    pd.testing.assert_frame_equal(half['wealth_bands'].loc[:4], whole['wealth_bands'].loc[:4],
                                  rtol=5e-3)
    pd.testing.assert_series_equal(half['plan']['amounts'].sum(axis=1).loc[:4],
                                   whole['plan']['amounts'].sum(axis=1).loc[:4], rtol=5e-3)
    assert half['wealth_bands']['p50'][5] < half['wealth_bands']['p50'][4]


def test_le_partage_du_logement_compte_le_prix_de_chaque_scenario() -> None:
    results = _run(ROW)
    index = results['plan']['todays_euros']['price_index'][:, 5]
    data = json.loads(COMPLEX.read_text(encoding='utf-8'))
    net = pipeline.home_net_values(data['budget']['home'], results['scenarios']['scenarios'],
                                   results['plan']['horizon'])[:, 5]
    np.testing.assert_allclose(results['divorce']['home_settlement'],
                               net * 0.5 * 0.989 / index)
    assert np.std(results['divorce']['home_settlement']) > 1_000.0
    assert (results['budget']['home_equity'].loc[5:] == 0).all().all()


def test_la_cascade_ne_presente_pas_le_logement_comme_un_heritage() -> None:
    plan = _run(ROW)['plan']
    steps = dict(plan['waterfall'].as_steps())
    assert "Héritage reçu" not in steps
    assert "Reste à charge d'un proche payé" not in steps
    assert steps["Partage du logement, écart à la médiane"] != 0.0
    assert not plan['inflows'].any() and not plan['outflows'].any()
    assert sum(steps.values()) == pytest.approx(plan['waterfall'].net_wealth)
    assert plan['waterfall'].net_wealth == pytest.approx(plan['net_terminal'].mean())


def test_garder_le_logement_a_credit() -> None:
    row = {**ROW, 'keeps_home': True, 'rent': 0.0, 'buyout_loan': {'rate': 0.03, 'years': 20}}
    results = _run(row)
    table, borrowed = results['budget']['table'], results['divorce']['borrowed']
    payment = borrowed * 0.03 / (1 - 1.03 ** -20)
    assert table['loan_payments'][5] == pytest.approx(17_400.0 + payment)
    assert table['loan_payments'][4] == pytest.approx(17_400.0)
    # Même maison que sans divorce, moins la dette nouvelle.
    equity = results['budget']['home_equity']['median']
    married = _run(None)['budget']['home_equity']['median']
    assert equity[4] == pytest.approx(married[4])
    assert equity[5] == pytest.approx(married[5] - borrowed)
    with pytest.raises(ValueError, match="votre part de l'épargne"):
        _run({**row, 'buyout_loan': None})


def test_jusqu_au_deces_avec_enfants() -> None:
    """Un seul parent transmet, et le revenu de l'autre adulte n'est pas exigé."""
    earners = [{'taxable_income': 51_300.0, 'annual_growth': 0.015, 'retirement_year': 17,
                'replacement_rate': 0.6},
               {'taxable_income': 42_000.0, 'annual_growth': 0.015, 'retirement_year': None,
                'replacement_rate': None}]
    results = _run(ROW, form={'death_age': 85}, earners=earners)
    heirs = results['transmission']
    assert heirs.children == 2
    # La maison vendue ne figure plus dans la succession.
    np.testing.assert_allclose(heirs.real_estate_per_child, 0.0)


@pytest.mark.parametrize(("divorce", "budget", "message"), [
    (ROW, {'earners': [{'taxable_income': 1.0, 'annual_growth': 0.0}]}, "un seul adulte"),
    (ROW, {'properties': [{'name': 'x'}]}, "biens loués"),
    (ROW, {'expenses_follow_wealth': True}, "suivent le patrimoine"),
    ({**ROW, 'keeps_home': True}, {'home': {'owner': False}}, "locataire"),
    ({**ROW, 'year': 17}, {}, "antérieure à la fin"),
])
def test_cas_refuses_avec_leur_raison(divorce, budget, message) -> None:
    data = json.loads(COMPLEX.read_text(encoding='utf-8'))
    base = {**data['budget'], 'properties': []}
    with pytest.raises((ValueError, NotImplementedError), match=message):
        if message == "antérieure à la fin":
            _run(divorce)
        else:
            pipeline.divorce_of({**base, **budget, 'divorce': divorce})


# --- Écran ---------------------------------------------------------------------------

APP = str(Path(__file__).parent.parent / "web_ui" / "app_enhanced.py")


def _app():
    from streamlit.testing.v1 import AppTest

    from investment_calculator.saisie import load_inputs

    app = AppTest.from_file(APP, default_timeout=300)
    data = json.loads(COMPLEX.read_text(encoding='utf-8'))
    data['properties'] = []
    app.run()
    for key, value in load_inputs(json.dumps(data)).items():
        app.session_state[key] = value
    return app


def test_saisir_un_divorce_puis_projeter() -> None:
    app = _app()
    app.session_state['page'] = 'Projects'
    app.run()
    app.number_input(key="divorce_year").set_value(5)
    app.button(key="divorce_save").click().run()
    assert any("Répondez à toutes" in e.value for e in app.error)  # le loyer manque
    app.number_input(key="divorce_rent").set_value(1_000.0)
    app.button(key="divorce_save").click().run()
    assert not app.exception and not app.error
    saved = app.session_state['divorce']
    assert saved == ROW
    from investment_calculator.saisie import dump_inputs, load_inputs
    state = {'divorce': saved}
    assert load_inputs(dump_inputs(state))['divorce'] == saved

    app.session_state['page'] = 'Projection'
    app.run()
    next(b for b in app.button if b.label == "Lancer la projection").click().run()
    assert not app.exception and not app.error
    assert any("Ce que change le divorce" in m.value for m in app.markdown)
    app.radio(key="what_if_choice").set_value('no_divorce').run()
    app.button(key="what_if_run").click().run()
    assert not app.exception and not app.error
    assert "Écart de médiane : +" in " ".join(m.value for m in app.markdown)


def test_une_personne_seule_ne_peut_pas_saisir_de_divorce() -> None:
    app = _app()
    app.session_state['form'] = {**app.session_state['form'], 'couple': False}
    app.session_state['page'] = 'Projects'
    app.run()
    assert not app.exception
    assert not [n for n in app.number_input if n.key == "divorce_year"]
