"""
Outils de l'assistant : appelés comme le ferait un modèle parfait, ils doivent
reproduire exactement la saisie attendue des cas d'or ; un appel fautif est
refusé sans toucher au brouillon, avec une raison que le modèle peut suivre.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from financyou_assistant.draft import Draft
from financyou_assistant.tools import ASK_USER, TOOLS, missing_fields, run_tool
from financyou_assistant.validation import coherence_errors, form_errors

GOLDEN = Path(__file__).parent / "golden_cases" / "profil_budget"


def _case(stem: str) -> dict[str, Any]:
    case: dict[str, Any] = json.loads((GOLDEN / f"{stem}.json").read_text(encoding="utf-8"))
    return case


def _said(case: dict[str, Any]) -> list[str]:
    return [*case["messages"], *case["answers"].values()]


def _m(amount: float, per: str = "month") -> dict[str, Any]:
    return {"amount": amount, "per": per}


# Appels d'un modèle parfait, citations recopiées des messages du cas.
IDEAL: dict[str, list[tuple[str, dict[str, Any]]]] = {
    "pb-01-celibataire-locataire": [
        ("set_profile", {"age": 29, "retirement_age": 64, "couple": False, "sources": {
            "age": "j'ai 29 ans", "retirement_age": "à la retraite à 64 ans",
            "couple": "je vis seule"}}),
        ("set_earner", {"index": 0, "taxable_income": _m(2600), "annual_growth_pct": 1,
                        "sources": {"taxable_income": "2 600 € par mois, sur 12 mois",
                                    "annual_growth_pct": "environ 1 % de plus que l'inflation"}}),
        ("set_budget", {"housing": {"status": "tenant", "rent": _m(850)},
                        "current_expenses": _m(1400), "expenses_follow_income": False,
                        "sources": {"housing": "850 € de loyer par mois, charges comprises",
                                    "current_expenses": "autour de 1 400 € par mois",
                                    "expenses_follow_income": "ne suivent pas mes revenus"}}),
    ],
    "pb-02-couple-proprietaire-deux-enfants": [
        ("set_profile", {"age": 45, "retirement_age": 64, "couple": True, "sources": {
            "age": "J'ai 45 ans", "retirement_age": "partir à 64 ans",
            "couple": "on déclare ensemble"}}),
        ("set_earner", {"index": 0, "taxable_income": _m(48000, "year"), "annual_growth_pct": 1.5,
                        "sources": {"taxable_income": "48 000 € par an",
                                    "annual_growth_pct": "environ 1,5 % par an"}}),
        ("set_earner", {"index": 1, "taxable_income": _m(36000, "year"), "annual_growth_pct": 1.5,
                        "sources": {"taxable_income": "le sien de 36 000 €",
                                    "annual_growth_pct": "pour tous les deux"}}),
        ("set_budget", {"housing": {"status": "owner", "home_value": 380000, "loan": {
                            "payment": _m(1450), "rate_pct": 1.8, "years_left": 12}},
                        "children_ages": [9, 13], "children_end_age": 23,
                        "current_expenses": _m(3200), "expenses_follow_income": False,
                        "sources": {"housing": "1 450 € par mois à 1,8 %",
                                    "children_ages": "ont 9 et 13 ans",
                                    "children_end_age": "jusqu'à 23 ans",
                                    "current_expenses": "environ 3 200 € par mois",
                                    "expenses_follow_income": "ça ne suit pas nos revenus"}}),
    ],
    "pb-03-couple-proche-retraite": [
        ("set_profile", {"age": 58, "retirement_age": 62, "couple": True,
                         "projection_end_age": 90, "sources": {
                             "age": "J'ai 58 ans", "retirement_age": "à la retraite à 62 ans",
                             "couple": "déclarons ensemble",
                             "projection_end_age": "jusqu'à mes 90 ans"}}),
        ("set_earner", {"index": 0, "taxable_income": _m(42000, "year"), "annual_growth_pct": 0,
                        "years_to_retirement": 4, "replacement_rate_pct": 55, "sources": {
                            "taxable_income": "42 000 € net imposable par an",
                            "annual_growth_pct": "n'augmenteront plus",
                            "years_to_retirement": "à la retraite à 62 ans",
                            "replacement_rate_pct": "environ 55 %"}}),
        ("set_earner", {"index": 1, "taxable_income": _m(28000, "year"), "annual_growth_pct": 0,
                        "years_to_retirement": 2, "replacement_rate_pct": 60, "sources": {
                            "taxable_income": "elle 28 000 €",
                            "annual_growth_pct": "n'augmenteront plus",
                            "years_to_retirement": "elle dans deux ans",
                            "replacement_rate_pct": "la sienne 60 %"}}),
        ("set_budget", {"housing": {"status": "owner", "home_value": 300000, "loan": None},
                        "current_expenses": _m(30000, "year"), "expenses_follow_income": False,
                        "retirement_expenses_pct": 80, "sources": {
                            "housing": "sans crédit, estimé à 300 000 €",
                            "current_expenses": "30 000 € par an",
                            "expenses_follow_income": "dépenser 20 % de moins",
                            "retirement_expenses_pct": "dépenser 20 % de moins"}}),
    ],
    "pb-04-jeune-couple-enfant-a-venir": [
        ("set_profile", {"age": 32, "retirement_age": 64, "couple": True, "max_equity_pct": 60,
                         "sources": {"age": "J'ai 32 ans", "retirement_age": "retraite prévue à 64",
                                     "couple": "on déclare ensemble",
                                     "max_equity_pct": "pas plus de 60 % d'actions"}}),
        ("set_earner", {"index": 0, "taxable_income": _m(34000, "year"), "annual_growth_pct": 2,
                        "sources": {"taxable_income": "34 000 € net imposable par an",
                                    "annual_growth_pct": "environ 2 % de hausse"}}),
        ("set_earner", {"index": 1, "taxable_income": _m(29000, "year"), "annual_growth_pct": 1,
                        "sources": {"taxable_income": "mon conjoint 29 000 €",
                                    "annual_growth_pct": "avec 1 %"}}),
        ("set_budget", {"housing": {"status": "tenant", "rent": _m(1100)},
                        "children_ages": [2], "children_end_age": 20,
                        "future_children_in_years": [1], "childcare_cost": _m(600),
                        "current_expenses": _m(2300), "expenses_follow_income": False,
                        "sources": {"housing": "1 100 € par mois charges comprises",
                                    "children_ages": "Notre fille a 2 ans",
                                    "children_end_age": "à charge jusqu'à 20 ans",
                                    "future_children_in_years": "pour l'an prochain",
                                    "childcare_cost": "La crèche nous coûte 600 € par mois",
                                    "current_expenses": "Hors loyer on dépense 2 300 € par mois",
                                    "expenses_follow_income": "ne suivent pas nos revenus"}}),
    ],
    "pb-05-donnees-ambigues": [
        ("set_profile", {"age": 51, "retirement_age": 65, "couple": False, "sources": {
            "age": "51 ans", "retirement_age": "65 ans.", "couple": "célibataire"}}),
        ("set_earner", {"index": 0, "taxable_income": _m(52800, "year"), "annual_growth_pct": 0,
                        "sources": {"taxable_income": "net imposable annuel est de 52 800 €",
                                    "annual_growth_pct": "aucune hausse"}}),
        ("set_budget", {"housing": {"status": "tenant", "rent": _m(1200)},
                        "current_expenses": _m(2000), "expenses_follow_income": True,
                        "sources": {"housing": "1 200 € par mois, charges comprises",
                                    "current_expenses": "Les 2 000 € sont hors loyer",
                                    "expenses_follow_income": "plus je gagne, plus je dépense"}}),
    ],
}


@pytest.mark.parametrize("stem", sorted(IDEAL))
def test_les_appels_parfaits_reproduisent_la_saisie_attendue(stem: str) -> None:
    case, draft = _case(stem), Draft()
    for name, args in IDEAL[stem]:
        outcome = run_tool(name, args, draft, _said(case))
        assert not outcome.is_error, outcome.content
    inputs = draft.inputs()
    assert {"form": inputs["form"], "budget": inputs["budget"]} == case["expected"]
    assert missing_fields(inputs) == [] and coherence_errors(inputs) == []
    assert form_errors(inputs) == [] and set(draft.sources)


def test_tous_les_cas_d_or_ont_leurs_appels_parfaits() -> None:
    assert sorted(IDEAL) == sorted(p.stem for p in GOLDEN.glob("*.json"))


SAID = ["J'ai 40 ans, je gagne 3 000 € net par mois."]


@pytest.mark.parametrize("name, args, raison", [
    ("set_profile", {"age": 40, "sources": {}}, "aucune citation"),
    ("set_profile", {"age": 41, "sources": {"age": "j'ai 41 ans"}}, "ne figure pas"),
    ("set_profile", {"age": "40", "sources": {"age": "J'ai 40 ans"}}, "not of type"),
    ("set_profile", {"age": 40, "salaire": 1, "sources": {"age": "J'ai 40 ans"}},
     "Additional properties"),
    ("set_earner", {"index": 1, "taxable_income": _m(3000),
                    "sources": {"taxable_income": "3 000 € net par mois"}}, "dans l'ordre"),
    ("set_budget", {"housing": {"status": "tenant"}, "sources": {"housing": "J'ai 40 ans"}},
     "sans loyer"),
    ("set_budget", {"children_ages": [5], "sources": {"children_ages": "J'ai 40 ans"}},
     "fin de charge"),
    ("inconnu", {}, "inconnu"),
])
def test_un_appel_fautif_est_refuse_sans_toucher_au_brouillon(
    name: str, args: dict[str, Any], raison: str,
) -> None:
    draft = Draft()
    before = draft.inputs()
    outcome = run_tool(name, args, draft, SAID)
    assert outcome.is_error and raison in outcome.content, outcome.content
    assert draft.inputs() == before and draft.sources == {}


def test_ask_user_rend_la_question_sans_toucher_au_brouillon() -> None:
    draft = Draft()
    outcome = run_tool(ASK_USER, {"question": "Quel est votre net imposable ?",
                                  "fields": ["budget.earners[0].taxable_income"]}, draft, SAID)
    assert outcome.question == "Quel est votre net imposable ?" and not outcome.is_error
    assert draft.inputs() == Draft().inputs()


def test_la_reponse_dit_ce_qui_reste_a_obtenir() -> None:
    draft = Draft()
    outcome = run_tool("set_profile", {"age": 40, "sources": {"age": "J'ai 40 ans"}}, draft, SAID)
    assert "form.retirement_age" in outcome.content and "budget.housing" in outcome.content


def test_chaque_outil_a_un_schema_strict() -> None:
    for tool in TOOLS:
        assert tool.input_schema["additionalProperties"] is False
        assert tool.description and set(tool.input_schema["required"]) <= set(
            tool.input_schema["properties"])


def test_effacer_une_valeur_ne_demande_pas_de_citation() -> None:
    draft = Draft()
    said = ["J'ai 40 ans, je gagne 3 000 € net imposable par mois, retraite dans 20 ans."]
    first = run_tool("set_earner", {"index": 0, "taxable_income": _m(3000),
                                    "years_to_retirement": 20, "sources": {
                                        "taxable_income": "3 000 € net imposable par mois",
                                        "years_to_retirement": "retraite dans 20 ans"}},
                     draft, said)
    assert not first.is_error, first.content
    cleared = run_tool("set_earner", {"index": 0, "years_to_retirement": None, "sources": {}},
                       draft, said)
    assert not cleared.is_error, cleared.content
    assert draft.inputs()["budget"]["earners"][0]["retirement_year"] is None


def test_le_budget_peut_venir_avant_les_revenus_et_citer_par_sous_champ() -> None:
    # Deux refus vus au banc réel : citation « housing.status », budget sans adulte.
    draft = Draft()
    said = ["Mon loyer est de 1 200 € par mois charges comprises, et je suis locataire."]
    outcome = run_tool("set_budget", {"housing": {"status": "tenant", "rent": _m(1200)},
                                      "sources": {"housing.status": "je suis locataire",
                                                  "housing.rent": "1 200 € par mois"}},
                       draft, said)
    assert not outcome.is_error, outcome.content
    assert draft.sources["budget.housing"] == "je suis locataire … 1 200 € par mois"
    bad = run_tool("set_budget", {"housing": {"status": "tenant", "rent": _m(900)},
                                  "sources": {"housing.rent": "900 € par mois"}}, draft, said)
    assert bad.is_error and "ne figure pas" in bad.content
