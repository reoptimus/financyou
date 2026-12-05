"""
Une saisie modifiée n'efface plus les résultats en silence : ils restent
affichés, grisés, sous un bandeau qui invite à recalculer (audit UI/UX du
2026-12-03, point 3).
"""

from __future__ import annotations

from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).parent.parent / "web_ui" / "app_enhanced.py")
ANSWER = "À 60 ans, votre patrimoine net serait d'environ"


def _answer_shown(app: AppTest) -> bool:
    return any(ANSWER in m.value for m in app.markdown)


def _button(app: AppTest, label: str):
    return next(b for b in app.button if b.label == label)


def test_une_saisie_modifiee_garde_le_resultat_et_propose_de_recalculer() -> None:
    app = AppTest.from_file(APP, default_timeout=300)
    app.run()
    _button(app, "Essayer avec un exemple").click().run()
    assert not app.exception
    assert _answer_shown(app)
    assert not app.warning
    assert _button(app, "Relancer la projection")

    # Un avoir de plus, comme le ferait la page Épargne.
    app.session_state.holdings = [*app.session_state.holdings, {
        'placement': 'livret_a', 'value': 5_000.0, 'contributions': 5_000.0,
        'years_held': 1.0,
    }]
    app.run()
    assert _answer_shown(app), "le résultat précédent reste affiché"
    assert any("Votre saisie a changé" in w.value for w in app.warning)
    # Le résultat affiché garde ses propres hypothèses, pas la saisie modifiée.
    assert app.session_state.results['inputs']['form']['age'] == 40

    _button(app, "Recalculer").click().run()
    assert not app.exception
    assert not app.warning
    assert _answer_shown(app)
    assert _button(app, "Relancer la projection")


def test_un_reglage_du_panneau_rend_aussi_le_resultat_perime() -> None:
    app = AppTest.from_file(APP, default_timeout=300)
    app.run()
    _button(app, "Essayer avec un exemple").click().run()
    app.sidebar.slider[0].set_value(500).run()
    assert any("Votre saisie a changé" in w.value for w in app.warning)
    assert _answer_shown(app)
