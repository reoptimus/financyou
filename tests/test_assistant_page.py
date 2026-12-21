"""
Page « Assistant » de l'application : cachée sans FINANCYOU_ASSISTANT=1 ; une
conversation menée jusqu'au bout remplit le profil et le budget, sans toucher
au reste de la saisie, puis ouvre le Profil pour vérification. Modèle factice.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from financyou_assistant.draft import FULL, Draft
from financyou_assistant.session import Session
from tests.test_assistant_bench import CASES, IDEAL, FakeModel
from web_ui.assistant_page import source_rows, with_draft

APP = str(Path(__file__).parent.parent / "web_ui" / "app_enhanced.py")
CASE = CASES["pb-01-celibataire-locataire"]
HOLDING = {
    "placement": "pea_actions",
    "value": 30000.0,
    "contributions": 20000.0,
    "years_held": 6.0,
}


def _labels(app: AppTest) -> list[str]:
    return [b.label for b in app.button]


def test_sans_drapeau_la_page_n_existe_pas(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FINANCYOU_ASSISTANT", raising=False)
    app = AppTest.from_file(APP, default_timeout=60).run()
    assert not app.exception and "Assistant" not in _labels(app)


def test_une_conversation_remplit_profil_et_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FINANCYOU_ASSISTANT", "1")
    app = AppTest.from_file(APP, default_timeout=60).run()
    assert "Assistant" in _labels(app)
    app.session_state["page"] = "Assistant"
    app.session_state["assistant_session"] = Session(FakeModel(CASE, IDEAL[CASE["id"]]))
    app.session_state["assistant_chat"] = []
    app.session_state["holdings"] = [dict(HOLDING)]
    app.run()
    for text in [*CASE["messages"], *CASE["answers"].values()]:
        app.chat_input[0].set_value(text).run()
        assert not app.exception
    assert len(app.chat_message) == 2 * (len(CASE["messages"]) + len(CASE["answers"]))
    next(b for b in app.button if b.label.startswith("Appliquer")).click().run()
    assert not app.exception
    assert app.session_state["form"] == CASE["expected"]["form"]
    assert app.session_state["budget"] == CASE["expected"]["budget"]
    assert app.session_state["holdings"] == [HOLDING]
    assert app.session_state["page"] == "Profile"


def test_une_conversation_remplit_toute_la_saisie(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FINANCYOU_ASSISTANT", "1")
    case = CASES["sc-02-foyer-complexe"]
    app = AppTest.from_file(APP, default_timeout=60).run()
    app.session_state["page"] = "Assistant"
    app.session_state["assistant_session"] = Session(FakeModel(case, IDEAL[case["id"]]),
                                                     draft=Draft(scope=FULL))
    app.session_state["assistant_chat"] = []
    app.session_state["holdings"] = [dict(HOLDING)]
    app.run()
    answers = case["answers"]
    grouped = " ".join(v for k, v in answers.items() if not k.startswith("risk"))
    for text in [*case["messages"], grouped, answers["risk.answers[0]"]]:
        app.chat_input[0].set_value(text).run()
        assert not app.exception
    next(b for b in app.button if b.label.startswith("Appliquer")).click().run()
    assert not app.exception and app.session_state["page"] == "Profile"
    for section, value in case["expected"].items():
        assert app.session_state[section] == value, section


def test_les_elements_de_liste_et_les_rubriques_vides_ont_un_libelle() -> None:
    rows = source_rows({"holdings[1].contributions": "40 000 € versés",
                        "loans": "Aucun crédit.", "risk.answers[0]": "Oui"})
    assert [r["Valeur"] for r in rows] == ["Placement 2 : versements", "Crédit : aucun",
                                           "Question de risque 1"]


def test_un_brouillon_incomplet_n_est_pas_applique() -> None:
    draft = {"form": {"age": 40}, "budget": None}
    with pytest.raises(ValueError, match="Brouillon incomplet"):
        with_draft({}, draft)


def test_chaque_valeur_est_montree_avec_sa_phrase() -> None:
    rows = source_rows({"form.age": "j'ai 29 ans",
                        "budget.earners[1].taxable_income": "elle 28 000 €"})
    assert rows == [{"Valeur": "Âge", "Ce que vous avez dit": "j'ai 29 ans"},
                    {"Valeur": "Revenu net imposable (votre conjoint)",
                     "Ce que vous avez dit": "elle 28 000 €"}]


def test_la_page_affiche_la_validation_rgpd_en_attente(monkeypatch: pytest.MonkeyPatch) -> None:
    from financyou_assistant import KNOWN_GAPS

    monkeypatch.setenv("FINANCYOU_ASSISTANT", "1")
    app = AppTest.from_file(APP, default_timeout=60).run()
    app.session_state["page"] = "Assistant"
    app.session_state["assistant_session"] = Session(FakeModel(CASE, IDEAL[CASE["id"]]))
    app.session_state["assistant_chat"] = []
    app.run()
    assert not app.exception
    shown = [w.value for w in app.warning]
    assert any("juriste" in text for text in shown)
    assert all(any(gap in text for text in shown) for gap in KNOWN_GAPS)
