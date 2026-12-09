"""« Et si… » : une hypothèse changée sur une copie de la saisie, comparée au calcul."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from web_ui.app_enhanced import WHAT_IFS, apply_what_if

APP = str(Path(__file__).parent.parent / "web_ui" / "app_enhanced.py")
FORM = {'age': 40, 'retirement_age': 64, 'couple': True}
BUDGET = {'current_expenses': 30_000.0,
          'earners': [{'taxable_income': 40_000.0, 'retirement_year': 24},
                      {'taxable_income': 30_000.0, 'retirement_year': None}]}


def test_depenser_moins_ne_touche_que_les_depenses() -> None:
    form, budget, aversion, _ = apply_what_if('spend_less', FORM, BUDGET, 5.0)
    assert budget['current_expenses'] == 28_800.0
    assert form == FORM and aversion == 5.0
    assert BUDGET['current_expenses'] == 30_000.0  # la saisie d'origine est intacte


def test_partir_plus_tard_decale_l_horizon_et_les_retraites_saisies() -> None:
    form, budget, _, _ = apply_what_if('retire_later', FORM, BUDGET, 5.0)
    assert form['retirement_age'] == 66
    assert [e['retirement_year'] for e in budget['earners']] == [26, None]
    assert FORM['retirement_age'] == 64


@pytest.mark.parametrize(("what_if", "start", "expected"),
                         [('less_risk', 5.0, 10.0), ('less_risk', 15.0, 20.0),
                          ('more_risk', 5.0, 2.5), ('more_risk', 0.5, 0.5)])
def test_le_risque_reste_dans_les_bornes_du_reglage(what_if, start, expected) -> None:
    assert apply_what_if(what_if, FORM, BUDGET, start)[2] == expected


def test_sans_prudence_retraite_ne_change_que_le_profil() -> None:
    form, budget, aversion, profile = apply_what_if('no_glide', FORM, BUDGET, 3.5, 'prudent')
    assert (form, budget, aversion, profile) == (FORM, BUDGET, 3.5, None)


def test_hypothese_inconnue_refusee() -> None:
    with pytest.raises(ValueError, match="Hypothèse inconnue"):
        apply_what_if('lottery', FORM, BUDGET, 5.0)


def test_comparer_dans_l_application() -> None:
    app = AppTest.from_file(APP, default_timeout=300).run()
    next(b for b in app.button if b.label == "Essayer avec un exemple").click().run()
    assert app.radio(key="what_if_choice").value == 'spend_less'
    app.button(key="what_if_run").click().run()
    assert not app.exception and not app.error
    html = " ".join(m.value for m in app.markdown)
    assert WHAT_IFS['spend_less'] in html
    assert "Écart de médiane : +" in html
    # La saisie affichée n'a pas changé.
    assert app.session_state['budget']['current_expenses'] == 32_600.0


def test_un_autre_horizon_dit_que_les_scenarios_sont_retires() -> None:
    app = AppTest.from_file(APP, default_timeout=300).run()
    next(b for b in app.button if b.label == "Essayer avec un exemple").click().run()
    app.radio(key="what_if_choice").set_value('retire_later').run()
    app.button(key="what_if_run").click().run()
    assert not app.exception
    captions = " ".join(c.value for c in app.caption)
    assert "tirés à nouveau" in captions and "graine fixe" not in captions
