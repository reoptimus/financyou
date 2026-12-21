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
from web_ui.pipeline import build_budget, build_projects, build_property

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
        # Questionnaire refusé : la première question est posée, la saisie reste vide.
        if field == "risk.answers[0]" and case["expected"].get("risk", {}) is None:
            continue
        _resolve(case["expected"], field)


@pytest.mark.parametrize("path", CASES, ids=lambda p: p.stem)
def test_la_saisie_attendue_respecte_le_schema(path: Path) -> None:
    assert input_errors({"format": FORMAT, **_case(path)["expected"]}) == []


@pytest.mark.parametrize("path", CASES, ids=lambda p: p.stem)
def test_la_saisie_attendue_passe_dans_le_budget(path: Path) -> None:
    expected = _case(path)["expected"]
    form = expected["form"]
    horizon = (form["death_age"] or form["retirement_age"]) - form["age"]
    lists = {k: expected.get(k) or [] for k in ("loans", "properties", "work_changes")}
    regime = {"rental_regime": expected["rental_regime"]} if "rental_regime" in expected else {}
    table = build_budget({**expected["budget"], **lists, **regime},
                         catalog=load_placement_catalog("fr-2026"), horizon=horizon)
    assert len(table) == horizon + 1


FULL = [p for p in CASES if p.parent.name == "saisie_complete"]


def test_il_y_a_quinze_cas_de_saisie_complete() -> None:
    assert len(FULL) >= 15


@pytest.mark.parametrize("path", FULL, ids=lambda p: p.stem)
def test_les_projets_et_les_biens_attendus_se_construisent(path: Path) -> None:
    expected = _case(path)["expected"]
    assert len(build_projects(expected["projects"])) == len(expected["projects"])
    for row in expected["properties"]:
        build_property(row)


# Ce que l'assistant écrit toujours et que les fichiers d'exemple omettent : des
# valeurs vides, et le modèle de projet qui permet de rouvrir un projet.
ASSISTANT_ONLY = {"death_age": None, "death_age_random": False,
                  "retirement_expenses_ratio": None, "funding_priority": None, "risk": None}


def _strip(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _strip(v) for k, v in value.items()
                if k not in ("template", "answers", "name", "format")
                and not (k in ASSISTANT_ONLY and v == ASSISTANT_ONLY[k])}
    if isinstance(value, list):
        return [_strip(v) for v in value]
    return value


@pytest.mark.parametrize("stem, example", [
    ("sc-01-foyer-exemple", "saisie-exemple.json"),
    ("sc-02-foyer-complexe", "saisie-foyer-complexe.json"),
])
def test_les_deux_foyers_d_exemple_sont_des_cas_d_or(stem: str, example: str) -> None:
    data = Path(__file__).parent.parent / "web_ui" / "data" / example
    expected = _case(Path(__file__).parent / "golden_cases" / "saisie_complete" / f"{stem}.json")
    assert _strip(expected["expected"]) == _strip(json.loads(data.read_text(encoding="utf-8")))
