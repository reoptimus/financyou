"""
Page Budget dans l'ordre où l'on raisonne (audit UI/UX du 2026-12-03, point 11) :
revenus, enfants, logement, autres crédits, puis dépenses courantes.
"""

from __future__ import annotations

from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).parent.parent / "web_ui" / "app_enhanced.py")
FORM = {'age': 40, 'retirement_age': 60, 'couple': False}
ORDER = ["Revenus", "Enfants", "Votre logement", "Autres crédits en cours",
         "Dépenses courantes"]


def _budget_page() -> AppTest:
    app = AppTest.from_file(APP, default_timeout=60).run()
    app.session_state['form'] = dict(FORM)
    app.session_state['page'] = 'Budget'
    return app.run()


def test_les_sections_suivent_l_ordre_du_raisonnement() -> None:
    app = _budget_page()
    assert not app.exception
    headings = [m.value.removeprefix("### ") for m in app.markdown
                if m.value.removeprefix("### ") in ORDER]
    assert headings == ORDER


def test_ajouter_un_credit_garde_les_revenus_deja_saisis() -> None:
    app = _budget_page()
    app.number_input(key='inc0').set_value(42_000.0).run()
    app.text_input(key='loan_name').set_value('voiture')
    for key, value in (('loan_payment', 3_000.0), ('loan_rate', 4.0), ('loan_years', 4)):
        app.number_input(key=key).set_value(value)
    next(b for b in app.button if b.label == 'Ajouter le crédit').click().run()
    assert not app.exception
    assert [loan['name'] for loan in app.session_state['loans']] == ['voiture']
    assert app.number_input(key='inc0').value == 42_000.0


def test_le_choix_des_depenses_qui_suivent_les_revenus_est_relu() -> None:
    app = AppTest.from_file(APP, default_timeout=60).run()
    app.session_state['form'] = dict(FORM)
    app.session_state['budget'] = {
        'earners': [{'taxable_income': 30_000.0, 'annual_growth': 0.01,
                     'retirement_year': None, 'replacement_rate': None}],
        'rent': 0.0, 'home': None, 'dependent_years': [], 'children_ages': [],
        'children_end_age': None, 'future_children': [], 'childcare_cost': None,
        'expenses_follow_income': True, 'current_expenses': 20_000.0,
    }
    app.session_state['page'] = 'Budget'
    app.run()
    assert not app.exception
    assert app.radio(key='expenses_mode').value == 'income'


def test_le_choix_des_depenses_qui_suivent_le_patrimoine_est_relu_et_enregistre() -> None:
    app = AppTest.from_file(APP, default_timeout=60).run()
    app.session_state['form'] = dict(FORM)
    app.session_state['budget'] = {
        'earners': [{'taxable_income': 30_000.0, 'annual_growth': 0.01,
                     'retirement_year': None, 'replacement_rate': None}],
        'rent': 9_600.0, 'home': {'owner': False, 'value': None, 'loan': None},
        'dependent_years': [], 'children_ages': [],
        'children_end_age': None, 'future_children': [], 'childcare_cost': None,
        'expenses_follow_income': False, 'expenses_follow_wealth': True,
        'current_expenses': 20_000.0,
    }
    app.session_state['page'] = 'Budget'
    app.run()
    assert not app.exception
    assert app.radio(key='expenses_mode').value == 'wealth'
    app.radio(key='expenses_mode').set_value('constant').run()
    app.radio(key='home_status').set_value('tenant')
    app.number_input(key='home_rent').set_value(800.0)
    app.button(key='save_budget').click().run()
    assert not app.exception
    budget = app.session_state['budget']
    assert budget['expenses_follow_wealth'] is False
    assert budget['expenses_follow_income'] is False
