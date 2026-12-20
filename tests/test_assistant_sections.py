"""
Outils du reste de la saisie : avoirs, épargne disponible, projets, crédits,
biens locatifs, changements professionnels, questionnaire de risque.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from financyou_assistant.bench import ordered
from financyou_assistant.draft import FULL, Draft
from financyou_assistant.tools import draft_missing, run_tool, tools_for
from investment_calculator.saisie import input_errors
from tests.assistant_ideal_full import IDEAL_FULL
from web_ui.project_templates import loan_annuity
from web_ui.risk_view import question_text

SAID = [
    "J'ai un PEA de 30 000 €, j'y ai versé 20 000 € depuis 6 ans. J'ai aussi 5 000 € "
    "de côté pour mes projets.",
    "Dans 5 ans, une voiture à 15 000 €, payée à crédit sur 5 ans à 4 %.",
    "Je rembourse un prêt travaux de 250 € par mois à 3 % pendant encore 4 ans.",
    "Dans 2 ans, un studio à 150 000 €, 162 000 € frais compris, 20 000 € d'apport, "
    "crédit 20 ans à 3,5 %, loué 600 € par mois hors charges, 95 % encaissé, "
    "1 200 € de charges par an, loyer qui suit l'inflation, au micro-foncier.",
    "Mon conjoint passera à 80 % dans 3 ans, pendant 2 ans.",
    "Oui",
    "Non",
    "Je n'ai pas de crédit",
    "Ehpad pour ma mère dans 10 ans, 1 800 € par mois pendant 3 ans",
]


def _m(amount: float, per: str = "month") -> dict[str, Any]:
    return {"amount": amount, "per": per}


def _full() -> Draft:
    return Draft(scope=FULL)


def _run(draft: Draft, name: str, args: dict[str, Any]) -> Any:
    outcome = run_tool(name, args, draft, SAID)
    assert not outcome.is_error, outcome.content
    return outcome


HOLDING = ("set_holding", {"index": 0, "placement": "pea_actions", "value": 30000,
                           "contributions": 20000, "years_held": 6,
                           "sources": {"placement": "J'ai un PEA", "value": "un PEA de 30 000 €",
                                       "contributions": "j'y ai versé 20 000 €",
                                       "years_held": "depuis 6 ans"}})


def test_les_outils_du_reste_ne_sont_offerts_qu_en_saisie_complete() -> None:
    names = {t.name for t in tools_for(FULL)}
    assert {"set_holding", "set_project", "risk_question", "declare_none"} <= names
    assert "set_holding" not in {t.name for t in tools_for(("form", "budget"))}
    outcome = run_tool(*HOLDING, Draft(), SAID)
    assert outcome.is_error and "inconnu" in outcome.content


def test_un_avoir_est_recopie_avec_sa_citation() -> None:
    draft = _full()
    _run(draft, *HOLDING)
    assert draft.payload["holdings"] == [{"placement": "pea_actions", "value": 30000.0,
                                          "contributions": 20000.0, "years_held": 6.0}]
    assert draft.sources["holdings[0].contributions"] == "j'y ai versé 20 000 €"
    assert "holdings" not in draft_missing(draft)


def test_un_projet_a_credit_prend_l_annuite_du_modele_de_l_application() -> None:
    draft = _full()
    _run(draft, "set_project", {
        "index": 0, "name": "Voiture", "template": "loan",
        "answers": {"start": 5, "principal": 15000, "rate": 4, "years": 5},
        "sources": {"answers": "Dans 5 ans, une voiture à 15 000 €, payée à crédit sur 5 ans "
                               "à 4 %"}})
    project = draft.payload["projects"][0]
    assert project["annual_payment"] == pytest.approx(loan_annuity(15000, 0.04, 5))
    assert project["fixed_annual_payment"] is True and project["template"] == "loan"
    assert project["answers"] == {"start": 5.0, "principal": 15000.0, "rate": 4.0,
                                  "years": 5.0}
    assert project["funding_priority"] is None


def test_un_reste_a_charge_mensuel_reste_mensuel_et_l_enjeu_suit_le_modele() -> None:
    draft = _full()
    _run(draft, "set_project", {
        "index": 0, "name": "Ehpad", "template": "care_home",
        "answers": {"start": 10, "monthly": _m(1800), "years": 3},
        "sources": {"answers.start": "Ehpad pour ma mère dans 10 ans",
                    "answers.monthly": "1 800 € par mois", "answers.years": "pendant 3 ans"}})
    project = draft.payload["projects"][0]
    assert project["answers"]["monthly"] == 1800.0
    assert project["initial_payment"] == 21600.0 and project["duration_years"] == 2
    # Même enjeu proposé que la page Projets pour ce modèle.
    assert project["funding_priority"] == "essential"


@pytest.mark.parametrize("answers, raison", [
    ({"start": 5, "cost": 15000, "couleur": 1}, "réponses inconnues"),
    ({"start": 5, "cost": _m(15000)}, "versé en une fois"),
    ({"start": 5.5, "cost": 15000}, "entier"),
    ({"start": 5}, "À renseigner"),
])
def test_un_projet_mal_decrit_est_refuse(answers: dict[str, Any], raison: str) -> None:
    draft = _full()
    outcome = run_tool("set_project", {"index": 0, "name": "Voiture", "template": "one_off",
                                       "answers": answers,
                                       "sources": {"answers": "une voiture à 15 000 €"}},
                       draft, SAID)
    assert outcome.is_error and raison in outcome.content
    assert draft.payload["projects"] == []


def test_un_credit_est_annualise() -> None:
    draft = _full()
    _run(draft, "set_loan", {"index": 0, "name": "Prêt travaux", "payment": _m(250),
                             "rate_pct": 3, "years_left": 4,
                             "sources": {"payment": "250 € par mois", "rate_pct": "à 3 %",
                                         "years_left": "pendant encore 4 ans"}})
    assert draft.payload["loans"] == [{"name": "Prêt travaux", "annual_payment": 3000.0,
                                       "rate": 0.03, "years_left": 4}]


RENTAL = {
    "index": 0, "name": "Studio", "purchase_in_years": 2, "total_cost": 162000,
    "property_value": 150000, "down_payment": 20000, "loan_rate_pct": 3.5, "loan_years": 20,
    "rent": _m(600), "collected_pct": 95, "owner_charges": _m(1200, "year"),
    "rent_growth_pct": 0, "rental_regime": "micro_foncier",
    "sources": {"purchase_in_years": "Dans 2 ans", "total_cost": "162 000 € frais compris",
                "property_value": "un studio à 150 000 €", "down_payment": "20 000 € d'apport",
                "loan_rate_pct": "crédit 20 ans à 3,5 %", "loan_years": "crédit 20 ans",
                "rent": "loué 600 € par mois hors charges", "collected_pct": "95 % encaissé",
                "owner_charges": "1 200 € de charges par an",
                "rent_growth_pct": "loyer qui suit l'inflation",
                "rental_regime": "au micro-foncier"},
}


def test_le_rendement_locatif_est_calcule_par_le_programme() -> None:
    draft = _full()
    _run(draft, "set_rental_property", RENTAL)
    prop = draft.payload["properties"][0]
    assert prop["gross_yield"] == 7200 / 162000 and prop["collected_share"] == 0.95
    assert prop["annual_charges"] == 1200.0 and prop["landlord_status"] is None
    assert draft.payload["rental_regime"] == "micro_foncier"
    assert "rental_regime" not in draft.sources.get("properties[0].rental_regime", "")
    assert draft.sources["rental_regime"] == "au micro-foncier"
    assert "rental_regime" not in draft_missing(draft)


def test_un_bien_loue_demande_la_part_encaissee_et_le_regime() -> None:
    draft = _full()
    args = {k: v for k, v in RENTAL.items() if k != "collected_pct"}
    args["sources"] = {k: v for k, v in RENTAL["sources"].items() if k != "collected_pct"}
    outcome = run_tool("set_rental_property", args, draft, SAID)
    assert outcome.is_error and "part du loyer encaissée" in outcome.content
    args = {k: v for k, v in RENTAL.items() if k != "rental_regime"}
    args["sources"] = {k: v for k, v in RENTAL["sources"].items() if k != "rental_regime"}
    _run(draft, "set_rental_property", args)
    assert "rental_regime" in draft_missing(draft)


def test_un_bien_non_loue_n_a_pas_de_part_encaissee_a_demander() -> None:
    draft = _full()
    args = {k: v for k, v in RENTAL.items() if k not in ("collected_pct", "rental_regime")}
    args["rent"] = _m(0)
    args["sources"] = {k: v for k, v in RENTAL["sources"].items()
                       if k not in ("collected_pct", "rental_regime", "rent")}
    args["sources"]["rent"] = "Je n'ai pas de crédit"
    _run(draft, "set_rental_property", args)
    prop = draft.payload["properties"][0]
    assert prop["gross_yield"] == 0.0 and prop["collected_share"] == 1.0
    assert "rental_regime" not in draft_missing(draft)


def test_un_changement_pour_un_conjoint_absent_est_signale() -> None:
    from financyou_assistant.validation import coherence_errors

    draft = _full()
    draft.update("form", {"couple": False}, {})
    _run(draft, "set_work_change", {"index": 0, "name": "Temps partiel", "earner": 1,
                                    "start_in_years": 3, "years": 2, "worked_pct": 80,
                                    "sources": {"earner": "Mon conjoint",
                                                "start_in_years": "dans 3 ans",
                                                "years": "pendant 2 ans",
                                                "worked_pct": "passera à 80 %"}})
    assert draft.payload["work_changes"][0]["worked_share"] == 0.8
    assert any("work_changes[0]" in p for p in coherence_errors(draft.inputs()))


def test_le_questionnaire_de_risque_pose_les_questions_de_l_application() -> None:
    draft = _full()
    first = _run(draft, "risk_question", {"sources": {}})
    assert first.question == question_text("1/3") and first.fields == ("risk.answers[0]",)
    second = _run(draft, "risk_question", {"answer": True, "sources": {"answer": "Oui"}})
    assert second.question and second.question != first.question
    assert second.fields == ("risk.answers[1]",)
    last = _run(draft, "risk_question", {"answer": False, "sources": {"answer": "Non"}})
    # Oui puis non : le questionnaire de l'application s'arrête après deux réponses.
    assert last.question is None and draft.payload["risk"]["answers"] == [True, False]
    assert draft.sources["risk.answers[1]"] == "Non" and "risk" not in draft_missing(draft)
    assert run_tool("risk_question", {"answer": True, "sources": {"answer": "Oui"}},
                    draft, SAID).is_error


def test_une_reponse_de_risque_sans_citation_est_refusee() -> None:
    draft = _full()
    _run(draft, "risk_question", {"sources": {}})
    outcome = run_tool("risk_question", {"answer": True, "sources": {}}, draft, SAID)
    assert outcome.is_error and draft.payload["risk"]["answers"] == []


def test_aucune_rubrique_ne_manque_une_fois_chacune_traitee() -> None:
    draft = _full()
    assert draft_missing(draft)[-7:] == ["holdings", "available_savings", "projects", "loans",
                                         "properties", "work_changes", "risk"]
    _run(draft, *HOLDING)
    _run(draft, "set_available_savings", {"amount": 5000, "sources": {
        "amount": "5 000 € de côté pour mes projets"}})
    for section in ("projects", "loans", "properties", "work_changes", "risk"):
        _run(draft, "declare_none", {"section": section,
                                     "sources": {"section": "Je n'ai pas de crédit"}})
    assert [m for m in draft_missing(draft) if "." not in m and m != "budget"] == []
    assert draft.payload["available_savings"] == 5000.0 and draft.payload["risk"] is None
    assert draft.sources["loans"] == "Je n'ai pas de crédit"


def test_on_ne_declare_pas_vide_une_rubrique_remplie() -> None:
    draft = _full()
    _run(draft, *HOLDING)
    outcome = run_tool("declare_none", {"section": "holdings",
                                        "sources": {"section": "Non"}}, draft, SAID)
    assert outcome.is_error and "remove_item" in outcome.content


def test_retirer_un_element_renumerote_les_citations() -> None:
    draft = _full()
    _run(draft, *HOLDING)
    second = (HOLDING[0], {**HOLDING[1], "index": 1, "placement": "livret_a"})
    _run(draft, *second)
    _run(draft, "remove_item", {"section": "holdings", "index": 0})
    assert [h["placement"] for h in draft.payload["holdings"]] == ["livret_a"]
    assert set(k for k in draft.sources if k.startswith("holdings")) == {
        "holdings[0].placement", "holdings[0].value", "holdings[0].contributions",
        "holdings[0].years_held"}
    assert run_tool("remove_item", {"section": "holdings", "index": 3}, draft, SAID).is_error


def test_un_element_hors_rang_est_refuse() -> None:
    outcome = run_tool(HOLDING[0], {**HOLDING[1], "index": 2}, _full(), SAID)
    assert outcome.is_error and "dans l'ordre" in outcome.content


def test_le_brouillon_complet_respecte_le_contrat() -> None:
    draft = _full()
    _run(draft, *HOLDING)
    _run(draft, "set_rental_property", RENTAL)
    _run(draft, "risk_question", {"sources": {}})
    assert [e for e in input_errors(draft.inputs())
            if not e.startswith(("form", "budget"))] == []


FULL_CASES = {p.stem: p for p in
              (Path(__file__).parent / "golden_cases" / "saisie_complete").glob("*.json")}


def test_chaque_cas_de_saisie_complete_a_ses_appels_parfaits() -> None:
    assert sorted(IDEAL_FULL) == sorted(FULL_CASES)


@pytest.mark.parametrize("stem", sorted(IDEAL_FULL))
def test_les_appels_parfaits_donnent_la_saisie_complete_attendue(stem: str) -> None:
    from financyou_assistant.validation import coherence_errors

    case = json.loads(FULL_CASES[stem].read_text(encoding="utf-8"))
    said = [*case["messages"], *case["answers"].values()]
    draft = _full()
    for name, args in IDEAL_FULL[stem]:
        outcome = run_tool(name, args, draft, said)
        assert not outcome.is_error, f"{name} : {outcome.content}"
    inputs = draft.inputs()
    assert draft_missing(draft) == [] and coherence_errors(inputs) == []
    assert input_errors(inputs) == []
    got, want = ordered(inputs), ordered({"format": inputs["format"], **case["expected"]})
    for key in want:
        assert _unnamed(got[key]) == _unnamed(want[key]), key


def _unnamed(value: Any) -> Any:
    """La valeur sans les noms d'éléments, que l'assistant choisit lui-même."""
    if isinstance(value, dict):
        return {k: _unnamed(v) for k, v in value.items() if k != "name"}
    if isinstance(value, list):
        return [_unnamed(v) for v in value]
    return value


def test_les_citations_sous_un_nom_naturel_sont_acceptees() -> None:
    draft = _full()
    _run(draft, "declare_none", {"section": "loans",
                                 "sources": {"loans": "Je n'ai pas de crédit"}})
    _run(draft, "set_project", {
        "index": 0, "name": "Ehpad", "template": "care_home",
        "answers": {"start": 10, "monthly": _m(1800), "years": 3},
        "sources": {"start": "Ehpad pour ma mère dans 10 ans", "monthly": "1 800 € par mois",
                    "years": "pendant 3 ans"}})
    assert draft.sources["loans"] == "Je n'ai pas de crédit"
    assert draft.sources["projects[0].answers"].startswith("Ehpad pour ma mère")
