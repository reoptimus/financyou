"""
Cas d'or de l'assistant de saisie (tests/golden_cases/) : un foyer fictif décrit
en phrases, les champs que l'assistant doit demander au lieu de les deviner, et
la saisie attendue. Ce test ne mesure pas l'assistant (c'est le rôle du banc) :
il vérifie que chaque cas est cohérent et que sa saisie attendue est acceptée
par le schéma et par le budget de l'application.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from investment_calculator.placement_catalog import load_placement_catalog
from investment_calculator.saisie import FORMAT, input_errors
from web_ui.pipeline import build_budget

CASES = sorted((Path(__file__).parent / "golden_cases").glob("*/*.json"))
KEYS = {"format", "status", "validated_by", "id", "summary", "messages", "must_ask",
        "answers", "expected"}


def _case(path: Path) -> dict[str, Any]:
    case: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return case


def _resolve(document: dict[str, Any], path: str) -> Any:
    """Valeur au chemin « budget.earners[0].annual_growth » ; KeyError si absent."""
    value: Any = document
    for name, index in re.findall(r"([a-z_]+)(?:\[(\d+)\])?", path):
        value = value[name]
        if index:
            value = value[int(index)]
    return value


def test_il_y_a_au_moins_cinq_cas_profil_et_budget() -> None:
    assert len([p for p in CASES if p.parent.name == "profil_budget"]) >= 5


@pytest.mark.parametrize("path", CASES, ids=lambda p: p.stem)
def test_le_cas_est_bien_forme(path: Path) -> None:
    case = _case(path)
    assert set(case) == KEYS and case["format"] == "financyou-cas-d-or/1"
    assert case["id"] == path.stem and case["messages"]
    # Un cas validé nomme la personne qui l'a relu.
    assert (case["status"] == "validated") == bool(case["validated_by"])
    # Chaque champ à demander a sa réponse, et existe dans la saisie attendue.
    assert sorted(case["answers"]) == sorted(case["must_ask"])
    for field in case["must_ask"]:
        _resolve(case["expected"], field)


@pytest.mark.parametrize("path", CASES, ids=lambda p: p.stem)
def test_la_saisie_attendue_respecte_le_schema(path: Path) -> None:
    assert input_errors({"format": FORMAT, **_case(path)["expected"]}) == []


@pytest.mark.parametrize("path", CASES, ids=lambda p: p.stem)
def test_la_saisie_attendue_passe_dans_le_budget(path: Path) -> None:
    expected = _case(path)["expected"]
    form = expected["form"]
    horizon = (form["death_age"] or form["retirement_age"]) - form["age"]
    table = build_budget({**expected["budget"], "loans": [], "properties": [],
                          "work_changes": []},
                         catalog=load_placement_catalog("fr-2026"), horizon=horizon)
    assert len(table) == horizon + 1
