"""Page « Indépendance financière » : de la saisie du foyer à ses conditions."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from web_ui.independence import (
    conditions,
    earliest_age,
    independence_gaps,
    prepare_independence,
    simulate_stop,
    stopped_budget,
    success_by_year,
)
from web_ui.independence_page import OUT_OF_REACH, answer_text, condition_rows
from web_ui.pipeline import build_projects

ROOT = Path(__file__).parent.parent
APP = str(ROOT / "web_ui" / "app_enhanced.py")
EXAMPLE = json.loads((ROOT / "web_ui" / "data" / "saisie-exemple.json").read_text("utf-8"))


def _budget(expenses: float = 20_000.0, retire: int | None = 24) -> dict:
    earners = [{**e, 'retirement_year': retire,
                'replacement_rate': None if retire is None else 0.6}
               for e in EXAMPLE['budget']['earners']]
    return {**EXAMPLE['budget'], 'earners': earners, 'current_expenses': expenses,
            'loans': [], 'properties': [], 'work_changes': []}


def _plan(budget=None, worked=(18.0, 18.0)):
    return prepare_independence(
        EXAMPLE['form'], budget or _budget(), holdings=EXAMPLE['holdings'],
        projects=build_projects(EXAMPLE['projects']), available_savings=5_000.0, end_age=95,
        years_worked=worked, num_scenarios=200, catalog_id='fr-2026', risk_aversion=4.0)


@pytest.fixture(scope="module")
def plan():
    return _plan()


def test_arreter_coupe_le_salaire_et_reduit_la_pension() -> None:
    budget = _budget()
    stopped = stopped_budget(budget, 10, [18.0, None])
    first, second = stopped['earners']
    assert first['retirement_year'] == 24
    assert first['replacement_rate'] == pytest.approx(0.6 * 28 / 42 / 1.01 ** 14)
    assert [(c['earner'], c['start_year'], c['years'], c['worked_share'])
            for c in stopped['work_changes']] == [(0, 10, 14, 0.0)]
    # Sans années travaillées, aucune pension, même en travaillant jusqu'au bout.
    assert (second['retirement_year'], second['replacement_rate']) == (10, 0.0)
    assert stopped_budget(budget, 30, [None, None])['earners'][0]['replacement_rate'] == 0.0
    assert budget == _budget()  # la saisie d'origine est intacte


def test_un_retraite_garde_sa_pension() -> None:
    kept = stopped_budget(_budget(retire=0), 5, [None, None])
    assert kept['earners'][0]['replacement_rate'] == 0.6 and not kept['work_changes']


def test_plus_on_arrete_tard_plus_le_capital_tient(plan) -> None:
    success = success_by_year(plan)
    assert len(success) == 25
    assert success[5] < success[15] < success[24]
    age = earliest_age(plan, success, 0.95)
    assert age is not None and 50 < age <= 64


def test_chaque_condition_suffit_et_un_cran_de_moins_ne_suffit_pas(plan) -> None:
    stop, level = 13, 0.95
    found = conditions(plan, stop, level)
    assert found.success < level
    assert found.required_capital is not None and found.required_capital > found.median_capital
    assert simulate_stop(plan, stop, capital=found.required_capital).success >= level
    assert simulate_stop(plan, stop, capital=found.required_capital - 1_000).success < level
    for amount, before, after in ((found.less_after, 0, 1), (found.less_always, 1, 1)):
        assert amount is not None
        for monthly, enough in ((amount, True), (amount - 10, False)):
            reached = simulate_stop(plan, stop, less_before=12 * monthly * before,
                                    less_after=12 * monthly * after).success >= level
            assert reached is enough
    assert found.less_always < found.less_after


def test_les_limites_de_la_pension_sont_dites_si_elle_compte(plan) -> None:
    assert any("décote" in gap for gap in independence_gaps(plan))
    text = answer_text(plan, [0.1] * 24 + [0.4], 0.95)
    assert text[0] == "Pas d'indépendance avant <b>64 ans</b>" and "40" in text[1]
    rows = dict(condition_rows(conditions(plan, 0, 0.95), age=40))
    assert OUT_OF_REACH in rows.values() or all("€" in v for v in rows.values())


def test_un_age_de_fin_trop_proche_est_refuse() -> None:
    with pytest.raises(ValueError, match="âge de fin plus tardif"):
        prepare_independence(
            EXAMPLE['form'], _budget(), holdings=[], projects=[], available_savings=0.0,
            end_age=60, years_worked=[None, None], num_scenarios=100, catalog_id='fr-2026',
            risk_aversion=4.0)


def test_un_divorce_saisi_est_refuse_plutot_que_calcule_en_couple() -> None:
    with pytest.raises(ValueError, match="Divorce saisi"):
        _plan({**_budget(), 'divorce': {'year': 5}})


def _app(budget: dict | None) -> AppTest:
    app = AppTest.from_file(APP, default_timeout=120).run()
    app.session_state['form'] = EXAMPLE['form'] if budget else None
    app.session_state['budget'] = budget
    app.session_state['holdings'] = EXAMPLE['holdings']
    app.session_state['projects'] = EXAMPLE['projects']
    app.session_state['available_savings'] = 5_000.0
    app.session_state['page'] = 'Independence'
    app.slider(key="scenarios_slider").set_value(200)
    return app.run()


def test_la_page_demande_le_profil_et_le_budget() -> None:
    app = _app(None)
    assert not app.exception and "profil et votre budget" in app.warning[0].value


def test_la_page_donne_l_age_et_les_conditions_puis_se_perime() -> None:
    app = _app(_budget())
    for k in range(2):
        app.number_input(key=f"independence_worked{k}").set_value(18)
    next(b for b in app.button if b.label == "Calculer").click().run()
    assert not app.exception and not app.error
    html = " ".join(m.value for m in app.markdown)
    assert "arrêter de travailler à <b>" in html and "pension réduite comprise" in html
    assert "Capital nécessaire" in html and "de moins par mois" in html
    app.session_state['budget'] = _budget(expenses=21_000.0)
    app.run()
    assert "relancez-le" in app.warning[0].value


def test_sans_date_de_retraite_aucune_pension_n_est_comptee() -> None:
    app = _app(_budget(retire=None))
    assert "aucune pension" in " ".join(c.value for c in app.caption)
    next(b for b in app.button if b.label == "Calculer").click().run()
    assert not app.exception and not app.error
    assert "sans compter de pension" in " ".join(m.value for m in app.markdown)
