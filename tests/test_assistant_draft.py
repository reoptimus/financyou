"""Brouillon de l'assistant, provenance et validation en trois couches."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from financyou_assistant.draft import Draft
from financyou_assistant.validation import coherence_errors, form_errors, missing_quotes
from investment_calculator.saisie import FORMAT, load_inputs

GOLDEN = sorted((Path(__file__).parent / "golden_cases").glob("*/*.json"))


def _expected(path: Path) -> dict[str, Any]:
    return {"format": FORMAT, **json.loads(path.read_text(encoding="utf-8"))["expected"]}


def test_le_brouillon_vide_est_une_saisie_rechargeable() -> None:
    inputs = Draft().inputs()
    assert form_errors(inputs) == [] and coherence_errors(inputs) == []
    load_inputs(json.dumps(inputs))


def test_le_brouillon_garde_chaque_valeur_et_sa_phrase() -> None:
    draft = Draft()
    draft.update("form", {"age": 29, "couple": False}, {"age": "j'ai 29 ans"})
    draft.update("form", {"retirement_age": 64}, {"retirement_age": "à 64 ans"})
    draft.update("budget.earners[0]", {"taxable_income": 31200.0}, {"taxable_income": "2 600 €"})
    inputs = draft.inputs()
    assert inputs["form"] == {"age": 29, "couple": False, "retirement_age": 64}
    assert inputs["budget"]["earners"] == [{"taxable_income": 31200.0}]
    assert draft.sources == {"form.age": "j'ai 29 ans", "form.retirement_age": "à 64 ans",
                             "budget.earners[0].taxable_income": "2 600 €"}
    inputs["form"]["age"] = 99
    assert draft.payload["form"]["age"] == 29


def test_un_adulte_ne_se_saisit_pas_avant_le_precedent() -> None:
    with pytest.raises(ValueError, match="dans l'ordre"):
        Draft().update("budget.earners[1]", {"taxable_income": 1.0}, {})


@pytest.mark.parametrize("quote, ok", [
    ("2 600 € par mois", True),
    ("2 600 €  PAR mois", True),
    ("j’ai 29 ans", True),
    ("3 000 € par mois", False),
    ("  ", False),
])
def test_la_citation_doit_venir_de_l_utilisateur(quote: str, ok: bool) -> None:
    said = ["Bonjour, j'ai 29 ans.", "Je touche 2 600 € par mois."]
    problems = missing_quotes({"budget.earners[0].taxable_income": quote}, said)
    assert (problems == []) is ok
    assert all(p.startswith("budget.earners[0].taxable_income : ") for p in problems)


@pytest.mark.parametrize("path", GOLDEN, ids=lambda p: p.stem)
def test_les_saisies_attendues_des_cas_d_or_sont_coherentes(path: Path) -> None:
    expected = _expected(path)
    assert form_errors(expected) == [] and coherence_errors(expected) == []


def _complex() -> dict[str, Any]:
    return _expected(next(p for p in GOLDEN if "pb-02" in p.name))


def _with(change: dict[str, Any]) -> dict[str, Any]:
    inputs = copy.deepcopy(_complex())
    for path, value in change.items():
        section, name = path.split(".")
        inputs[section][name] = value
    return inputs


@pytest.mark.parametrize("change, champ", [
    ({"form.retirement_age": 40}, "form :"),
    ({"form.death_age": 60}, "form.death_age :"),
    ({"form.couple": False}, "budget.earners :"),
    ({"budget.children_end_age": None}, "budget.children_end_age :"),
    ({"budget.rent": 9000.0}, "budget.rent :"),
    ({"budget.retirement_expenses_ratio": 0.8}, "budget.retirement_expenses_ratio :"),
    ({"budget.home": {"owner": False, "value": 380000.0, "loan": None}}, "budget.home :"),
])
def test_une_incoherence_est_signalee_avec_son_champ(change: dict[str, Any], champ: str) -> None:
    problems = coherence_errors(_with(change))
    assert any(p.startswith(champ) for p in problems), problems


def test_depenses_a_la_retraite_et_depenses_indexees_s_excluent() -> None:
    inputs = _with({"budget.retirement_expenses_ratio": 0.8,
                    "budget.expenses_follow_income": True})
    assert any("suivent les revenus" in p for p in coherence_errors(inputs))


def test_la_forme_est_verifiee_jusqu_aux_sous_champs() -> None:
    inputs = _with({"budget.earners": [{"taxable_income": 48000.0, "annual_growth": 1.5}]})
    assert any(p.startswith("budget/earners/0/annual_growth") for p in form_errors(inputs))


def test_une_retraite_sans_taux_de_remplacement_est_signalee() -> None:
    # Trouvé par le banc réel : le moteur exige le taux dès que l'année est donnée.
    inputs = copy.deepcopy(_complex())
    inputs["budget"]["earners"][0]["retirement_year"] = 19
    assert any(p.startswith("budget.earners[0] :") for p in coherence_errors(inputs))
