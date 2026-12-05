"""Listes de la saisie en cartes : Modifier rouvre le formulaire, Supprimer retire."""

from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).parent.parent / "web_ui" / "app_enhanced.py")
FORM = {'age': 40, 'retirement_age': 64, 'couple': False, 'max_equity': None,
        'min_bond': None}
CAR = {'name': 'Voiture', 'start_year': 5, 'initial_payment': 15_000.0,
       'annual_payment': 0.0, 'duration_years': 0, 'resale': 0.0}


def _app(page, **state):
    app = AppTest.from_file(APP, default_timeout=60)
    app.session_state['form'] = FORM
    for key, value in state.items():
        app.session_state[key] = value
    app.session_state['page'] = page
    return app.run()


def _button(app, label):
    return next(b for b in app.button if b.label == label)


def test_un_projet_s_affiche_en_carte_sans_tableau() -> None:
    app = _app('Projects', projects=[CAR])
    assert not app.exception
    assert not app.dataframe
    assert any(m.value == "**Voiture**" for m in app.markdown)
    assert any("versement initial 15" in c.value for c in app.caption)


def test_modifier_un_projet_ancien_le_rouvre_en_projet_libre() -> None:
    app = _app('Projects', projects=[CAR])
    _button(app, "Modifier").click().run()
    assert not app.exception
    assert app.text_input[0].value == "Voiture"
    assert app.number_input(key="project_custom_initial_e1").value == 15_000.0
    app.number_input(key="project_custom_initial_e1").set_value(18_000.0)
    _button(app, "Enregistrer le projet").click().run()
    assert not app.exception and not app.error
    (row,) = app.session_state['projects']
    assert row['initial_payment'] == 18_000.0 and row['start_year'] == 5
    assert app.session_state['editing'] is None


def test_modifier_garde_le_modele_du_projet() -> None:
    app = _app('Projects', projects=[])
    app.selectbox(key='project_template').set_value('loan').run()
    app.text_input[0].set_value('Cuisine')
    for key, value in (('start', 2), ('principal', 10_000.0), ('rate', 3.0), ('years', 5)):
        app.number_input(key=f'project_loan_{key}').set_value(value)
    _button(app, "Ajouter le projet").click().run()
    _button(app, "Modifier").click().run()
    assert app.selectbox(key='project_template_e1').value == 'loan'
    assert app.number_input(key='project_loan_rate_e1').value == 3.0
    app.number_input(key='project_loan_years_e1').set_value(10)
    _button(app, "Enregistrer le projet").click().run()
    (row,) = app.session_state['projects']
    assert row['duration_years'] == 10 and row['name'] == 'Cuisine'


def test_annuler_une_modification_ne_change_rien() -> None:
    app = _app('Projects', projects=[CAR])
    _button(app, "Modifier").click().run()
    _button(app, "Annuler la modification").click().run()
    assert app.session_state['projects'] == [CAR]
    assert app.session_state['editing'] is None
    assert any(b.label == "Ajouter le projet" for b in app.button)


def test_supprimer_retire_l_element_choisi() -> None:
    second = {**CAR, 'name': 'Moto'}
    app = _app('Projects', projects=[CAR, second])
    [b for b in app.button if b.label == "Supprimer"][0].click().run()
    assert app.session_state['projects'] == [second]


def test_modifier_un_credit_et_un_avoir() -> None:
    loan = {'name': 'Auto', 'annual_payment': 3_000.0, 'rate': 0.035, 'years_left': 4}
    app = _app('Budget', loans=[loan])
    _button(app, "Modifier").click().run()
    assert app.number_input(key="loan_rate_e1").value == 3.5
    app.number_input(key="loan_years_e1").set_value(6)
    _button(app, "Enregistrer le crédit").click().run()
    assert app.session_state['loans'] == [{**loan, 'years_left': 6}]

    holding = {'placement': 'livret_a', 'value': 10_000.0, 'contributions': 9_000.0,
               'years_held': 3.0}
    app = _app('Holdings', holdings=[holding])
    _button(app, "Modifier").click().run()
    assert app.number_input(key="holding_value_e1").value == 10_000.0
    _button(app, "Enregistrer").click().run()
    assert app.session_state['holdings'] == [holding]
