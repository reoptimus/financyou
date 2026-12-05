"""
Page Projection : ce que le calcul utilisera, dit avant de le lancer, et la
saisie téléchargeable sans passer par le panneau latéral, caché sur téléphone
(audit UI/UX du 2026-12-03, derniers points).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).parent.parent / "web_ui" / "app_enhanced.py")


@pytest.fixture(scope="module")
def example() -> AppTest:
    app = AppTest.from_file(APP, default_timeout=300)
    app.run()
    next(b for b in app.button if b.label == "Essayer avec un exemple").click().run()
    assert not app.exception
    return app


def _summary(app: AppTest) -> str:
    return next(c.value for c in app.caption if c.value.startswith("Le calcul utilisera"))


def test_la_ligne_compte_chaque_element_de_la_saisie(example: AppTest) -> None:
    state = example.session_state
    text = _summary(example)
    assert text.startswith("Le calcul utilisera votre profil, votre budget")
    for items, singular, plural in (
        (state.holdings, "avoir", "avoirs"), (state.projects, "projet", "projets"),
        (state.loans, "crédit", "crédits"),
    ):
        n = len(items)
        if n:
            assert f"{n} {singular if n == 1 else plural}" in text
    assert text.endswith(".")


def test_la_ligne_suit_la_saisie(example: AppTest) -> None:
    example.session_state.projects = []
    example.session_state.holdings = []
    example.session_state.loans = []
    example.session_state.properties = []
    example.session_state.work_changes = []
    example.run()
    assert _summary(example) == "Le calcul utilisera votre profil et votre budget."


def test_la_saisie_se_telecharge_depuis_la_projection(example: AppTest) -> None:
    keys = [element.proto.id for element in example.get("download_button")]
    assert any("projection_inputs_download" in key for key in keys)
