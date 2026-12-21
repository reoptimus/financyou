"""
Accès par mot de passe : sans FINANCYOU_PASSWORD l'application s'ouvre ; avec,
elle s'arrête sur la demande de mot de passe jusqu'au bon.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from web_ui.access import password_ok

APP = str(Path(__file__).parent.parent / "web_ui" / "app_enhanced.py")


def test_comparaison_du_mot_de_passe() -> None:
    assert password_ok("secret", "secret")
    assert not password_ok("secreT", "secret")
    assert not password_ok("", "secret")


def test_sans_variable_l_application_s_ouvre(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FINANCYOU_PASSWORD", raising=False)
    app = AppTest.from_file(APP, default_timeout=60).run()
    assert not app.exception and len(app.button) > 0


def test_avec_variable_il_faut_le_bon_mot_de_passe(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FINANCYOU_PASSWORD", "secret")
    app = AppTest.from_file(APP, default_timeout=60).run()
    assert not app.exception and len(app.button) == 0
    app.text_input[0].set_value("faux").run()
    assert len(app.button) == 0 and app.error
    app.text_input[0].set_value("secret").run()
    assert not app.exception and len(app.button) > 0
