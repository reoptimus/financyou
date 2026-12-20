"""
Le script d'essai en terminal : une conversation complète produit un brouillon
que l'application sait recharger. Modèle factice, aucun appel réseau.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest

from investment_calculator.saisie import load_inputs
from tests.test_assistant_bench import CASES, IDEAL, FakeModel

SCRIPT = Path(__file__).resolve().parents[1] / "examples" / "assistant_terminal.py"


def test_la_conversation_en_terminal_donne_une_saisie_rechargeable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    case = CASES["sc-01-foyer-exemple"]
    # Le récit, puis une réponse groupée aux questions, puis le refus du questionnaire.
    answers = case["answers"]
    grouped = " ".join(v for k, v in answers.items() if not k.startswith("risk"))
    said = iter([*case["messages"], grouped, answers["risk.answers[0]"]])
    spec = importlib.util.spec_from_file_location("assistant_terminal", SCRIPT)
    assert spec and spec.loader
    module: Any = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(module, "make_client",
                        lambda config: FakeModel(case, IDEAL[case["id"]]))
    monkeypatch.setattr("builtins.input", lambda prompt="": next(said))
    assert module.main() == 0
    inputs = load_inputs((tmp_path / "brouillon_assistant.json").read_text(encoding="utf-8"))
    assert {k: inputs[k] for k in case["expected"]} == case["expected"]
    out = capsys.readouterr().out
    assert "Brouillon enregistré" in out and "Encore à compléter" not in out
