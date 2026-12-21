"""
Banc des cas d'or, sans réseau : un modèle parfait fait 100 %, un modèle qui
invente ou ne demande pas est signalé, et la comparaison classe juste, faux,
manquant.
"""

from __future__ import annotations

import copy
from collections.abc import Sequence
from typing import Any

import pytest

from financyou_assistant.bench import (
    ALREADY_SAID,
    compare,
    load_cases,
    main,
    run_case,
    summarize,
)
from financyou_assistant.llm import (
    AssistantTurn,
    LLMResponse,
    ToolCall,
    ToolSpec,
    Turn,
    Usage,
    UserText,
)
from tests.assistant_ideal_full import IDEAL_FULL, IDEAL_SECURITY
from tests.test_assistant_tools import IDEAL as IDEAL_PROFILE_BUDGET

CASES = {case["id"]: case for case in load_cases()}
IDEAL = {**IDEAL_PROFILE_BUDGET, **IDEAL_FULL, **IDEAL_SECURITY}


def _call(name: str, args: dict[str, Any]) -> LLMResponse:
    return _calls([(name, args)])


def _calls(calls: Sequence[tuple[str, dict[str, Any]]]) -> LLMResponse:
    """Une réponse du modèle qui fait plusieurs appels d'outils d'un coup."""
    return LLMResponse(AssistantTurn("", tuple(ToolCall(f"id-{i}-{name}", name, args)
                                               for i, (name, args) in enumerate(calls))),
                       "tool_use", usage=Usage(100, 10, 50))


def _batches(calls: Sequence[tuple[str, dict[str, Any]]]) -> list[LLMResponse]:
    """
    Les appels groupés par réponse, au plus six par réponse, comme le ferait un
    modèle ; une question de risque attend la réponse de l'utilisateur, elle
    est donc seule dans sa réponse.
    """
    batches: list[list[tuple[str, dict[str, Any]]]] = []
    for call in calls:
        alone = call[0] == "risk_question"
        if alone or not batches or batches[-1][0][0] == "risk_question" or len(batches[-1]) == 6:
            batches.append([call])
        else:
            batches[-1].append(call)
    return [_calls(b) for b in batches]


def _say(text: str) -> LLMResponse:
    return LLMResponse(AssistantTurn(text), "end", usage=Usage(100, 10, 50))


class FakeModel:
    """Attend tous les messages du cas, pose ses questions, puis joue ses appels."""

    def __init__(self, case: dict[str, Any], calls: list[tuple[str, dict[str, Any]]],
                 ask: Sequence[str] | None = None) -> None:
        # Les questions de risque viennent du programme, une à une : pas d'ask_user.
        ask = [f for f in case["must_ask"] if not f.startswith("risk")] if ask is None else ask
        self.script = [_say("Continuez.")] * (len(case["messages"]) - 1)
        if ask:
            self.script.append(_call("ask_user", {"question": "Pouvez-vous préciser ?",
                                                  "fields": list(ask)}))
        self.script += _batches(calls)
        self.script.append(_say("C'est complet : vérifiez sur l'écran de validation."))
        self.seen: list[Turn] = []

    def complete(self, system: str, history: Sequence[Turn],
                 tools: Sequence[ToolSpec]) -> LLMResponse:
        self.seen = list(history)
        return self.script.pop(0)


def _ticks() -> Any:
    t = iter(range(100))
    return lambda: float(next(t))


@pytest.mark.parametrize("case_id", sorted(CASES))
def test_un_modele_parfait_fait_cent_pour_cent(case_id: str) -> None:
    case = CASES[case_id]
    result = run_case(case, FakeModel(case, IDEAL[case_id]), clock=_ticks())
    assert result.exact and result.complete, result
    assert result.not_asked == [] and result.needless_questions == 0
    assert result.unmatched_fields == [] and result.seconds == 1.0
    assert result.calls > 0 and result.input_tokens == 100 * result.calls


def test_une_valeur_inventee_et_une_question_oubliee_sont_signalees() -> None:
    case = CASES["pb-01-celibataire-locataire"]
    calls = copy.deepcopy(IDEAL[case["id"]])
    # Le modèle ne demande pas la progression du revenu et l'invente.
    calls[1][1]["annual_growth_pct"] = 0
    calls[1][1]["sources"]["annual_growth_pct"] = "ne suivent pas mes revenus"
    calls[1][1]["sources"]["taxable_income"] = "2 600 € par mois, sur 12 mois"
    calls[0][1]["age"] = 30  # citation réelle, valeur fausse
    result = run_case(case, FakeModel(case, calls, ask=[]))
    assert not result.exact
    assert set(result.wrong) == {"form.age", "budget.earners[0].annual_growth"}
    assert result.not_asked == ["budget.earners[0].annual_growth"]


def test_une_question_inutile_est_comptee_et_le_champ_inconnu_note() -> None:
    case = CASES["pb-01-celibataire-locataire"]
    result = run_case(case, FakeModel(case, IDEAL[case["id"]],
                                      ask=["budget.earners[0].annual_growth",
                                           "form.age"]))
    # form.age n'a pas de réponse prévue : noté, sans bloquer la conversation.
    assert result.exact and result.unmatched_fields == ["form.age"]


def test_sans_champ_reconnu_ni_message_restant_l_utilisateur_l_a_deja_dit() -> None:
    case = CASES["pb-01-celibataire-locataire"]
    model = FakeModel(case, IDEAL[case["id"]], ask=["form.age"])
    result = run_case(case, model)
    assert result.needless_questions == 1
    assert any(isinstance(t, UserText) and t.text == ALREADY_SAID for t in model.seen)
    assert result.not_asked == ["budget.earners[0].annual_growth"]


def test_les_alias_de_champ_sont_reconnus() -> None:
    case = CASES["pb-05-donnees-ambigues"]
    ask = [f.replace("budget.rent", "budget.housing").replace("annual_growth",
                                                              "annual_growth_pct")
           for f in case["must_ask"]]
    result = run_case(case, FakeModel(case, IDEAL[case["id"]], ask=ask))
    assert result.exact and result.unmatched_fields == []


def test_un_arret_anormal_est_une_erreur_du_passage() -> None:
    case = CASES["pb-01-celibataire-locataire"]

    class Refusing:
        def complete(self, *_: Any) -> LLMResponse:
            return LLMResponse(AssistantTurn(""), "refusal", raw_stop_reason="refusal")

    result = run_case(case, Refusing())
    assert result.error and "refusal" in result.error and not result.exact
    assert summarize([result])["errors"] == 1


@pytest.mark.parametrize("got, wrong, missing", [
    ({"form": {"age": 29}, "budget": {}}, [], ["budget.rent"]),
    ({"form": {"age": 29.0000000001}, "budget": {"rent": 10.0}}, [], []),
    ({"form": {"age": 30}, "budget": {"rent": 10.0, "extra": 1}}, ["form.age", "budget.extra"],
     []),
    ({"form": {"age": 29}, "budget": {"rent": 10.0, "home": {"loan": {"rate": 0.1}}}},
     ["budget.home.loan"], []),
])
def test_compare_classe_juste_faux_manquant(got: dict[str, Any], wrong: list[str],
                                            missing: list[str]) -> None:
    expected = {"form": {"age": 29}, "budget": {"rent": 10.0, "home": {"loan": None}}}
    if "home" not in got["budget"]:
        expected["budget"].pop("home")
    _, w, m = compare(got, expected)
    assert (sorted(w), m) == (sorted(wrong), missing)


def test_un_pret_attendu_mais_nul_est_faux() -> None:
    expected = {"form": {}, "budget": {"home": {"loan": {"rate": 0.02}}}}
    _, wrong, missing = compare({"form": {}, "budget": {"home": {"loan": None}}}, expected)
    assert (wrong, missing) == (["budget.home.loan.rate"], [])


def test_summarize_refuse_un_banc_vide() -> None:
    with pytest.raises(ValueError, match="aucun cas"):
        summarize([])


def test_la_ligne_de_commande_exige_une_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FINANCYOU_LLM_PROVIDER", "openai_compatible")
    monkeypatch.delenv("FINANCYOU_LLM_MODEL", raising=False)
    with pytest.raises(ValueError, match="FINANCYOU_LLM_MODEL"):
        main(["--runs", "1"])


def test_le_journal_montre_messages_appels_et_refus() -> None:
    from financyou_assistant.bench import transcript
    from financyou_assistant.llm import ToolResult, ToolResults

    lines = transcript([UserText("Bonjour"), AssistantTurn("", (ToolCall("1", "set_profile",
                                                                         {"age": 3}),)),
                        ToolResults((ToolResult("1", "Valeurs refusées : age", True),)),
                        AssistantTurn("Quel âge ?")])
    assert lines == ["U : Bonjour", '  → set_profile {"age": 3}',
                     "  ← Valeurs refusées : age", "A : Quel âge ?"]


def test_un_champ_sans_prefixe_est_reconnu() -> None:
    case = CASES["pb-05-donnees-ambigues"]
    ask = ["retirement_age", "earners[0].taxable_income", "earners[0].annual_growth_pct",
           "housing.rent", "current_expenses"]
    result = run_case(case, FakeModel(case, IDEAL[case["id"]], ask=ask))
    assert result.exact and result.unmatched_fields == []


def test_une_question_en_texte_libre_obtient_sa_reponse() -> None:
    # Vu au banc réel : le modèle pose sa question sans ask_user.
    case = CASES["pb-01-celibataire-locataire"]
    model = FakeModel(case, IDEAL[case["id"]], ask=[])
    model.script.insert(len(case["messages"]) - 1, _say("Quelle hausse de revenu prévoyez-vous ?"))
    result = run_case(case, model)
    assert result.exact and result.asked == ["budget.earners[0].annual_growth"]


def test_un_adulte_jamais_saisi_est_manquant_pas_faux() -> None:
    expected = {"form": {}, "budget": {"earners": [{"taxable_income": 1.0}]}}
    _, wrong, missing = compare({"form": {}, "budget": {"earners": []}}, expected)
    assert (wrong, missing) == ([], ["budget.earners[0].taxable_income"])


def test_le_cout_vient_des_tarifs_donnes_et_de_chaque_type_de_jeton() -> None:
    from financyou_assistant.bench import Prices, RunResult

    run = RunResult("x", "validated", correct=["form.age"], input_tokens=1_000_000,
                    output_tokens=100_000,
                    cache_read_tokens=2_000_000, cache_write_tokens=400_000)
    prices = Prices(input=2.0, output=10.0, cache_read=0.1, cache_write=2.5)
    assert prices.cost(run) == pytest.approx(2.0 + 1.0 + 0.2 + 1.0)
    summary = summarize([run, run], prices)
    assert summary["cost_usd"] == pytest.approx(8.4)
    assert summary["cost_usd_per_conversation"] == pytest.approx(4.2)
    assert summarize([run])["cost_usd"] is None
