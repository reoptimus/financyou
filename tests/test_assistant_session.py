"""
Boucle de conversation, avec un modèle scripté : questions, outils, relance sur
incohérence, arrêts anormaux et plafonds. Aucun appel réseau.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from financyou_assistant.llm import (
    AssistantTurn,
    LLMResponse,
    StopReason,
    ToolCall,
    ToolResults,
    ToolSpec,
    Turn,
    UserText,
)
from financyou_assistant.session import REVIEW_PREFIX, SYSTEM_PROMPT, Session


class ScriptedModel:
    """Rend les réponses prévues dans l'ordre et garde l'historique reçu à chaque appel."""

    def __init__(self, script: list[LLMResponse]) -> None:
        self.script = list(script)
        self.seen: list[list[Turn]] = []

    def complete(self, system: str, history: Sequence[Turn],
                 tools: Sequence[ToolSpec]) -> LLMResponse:
        assert system == SYSTEM_PROMPT and {t.name for t in tools} >= {"ask_user", "set_budget"}
        self.seen.append(list(history))
        return self.script.pop(0)


def call(name: str, **args: Any) -> LLMResponse:
    return LLMResponse(AssistantTurn("", (ToolCall(f"id-{name}", name, args),)), "tool_use")


def say(text: str, stop: StopReason = "end") -> LLMResponse:
    return LLMResponse(AssistantTurn(text), stop, raw_stop_reason=stop)


M = {"amount": 2600, "per": "month"}
PROFILE = call("set_profile", age=29, retirement_age=64, couple=False, sources={
    "age": "j'ai 29 ans", "retirement_age": "à 64 ans", "couple": "je vis seule"})


def test_un_parcours_complet_en_deux_messages() -> None:
    model = ScriptedModel([
        PROFILE,
        call("ask_user", question="Quel est votre revenu net imposable ?",
             fields=["budget.earners[0].taxable_income"]),
        call("set_earner", index=0, taxable_income=M, annual_growth_pct=1, sources={
            "taxable_income": "2 600 € par mois", "annual_growth_pct": "1 % par an"}),
        call("set_budget", housing={"status": "tenant", "rent": {"amount": 850, "per": "month"}},
             current_expenses={"amount": 1400, "per": "month"}, expenses_follow_income=False,
             sources={"housing": "850 € de loyer", "current_expenses": "1 400 € par mois",
                      "expenses_follow_income": "ne suivent pas"}),
        say("C'est complet : vérifiez chaque valeur sur l'écran de validation."),
    ])
    session = Session(model)
    first = session.send("Bonjour, j'ai 29 ans, je vis seule, retraite à 64 ans.")
    assert first.text == "Quel est votre revenu net imposable ?" and not first.complete
    second = session.send("2 600 € par mois, en hausse de 1 % par an. 850 € de loyer ; "
                          "hors loyer 1 400 € par mois, qui ne suivent pas mes revenus.")
    assert second.complete and "écran de validation" in second.text
    assert session.draft.payload["budget"]["rent"] == 10200.0
    # Le résultat de la question est rendu au modèle avant le message suivant.
    before_second = model.seen[2]
    assert isinstance(before_second[-2], ToolResults) and isinstance(before_second[-1], UserText)


def test_une_valeur_refusee_revient_au_modele_avec_sa_raison() -> None:
    bad = call("set_profile", age=31, sources={"age": "j'ai 31 ans"})
    model = ScriptedModel([bad, say("Pardon, quel âge avez-vous ?")])
    reply = Session(model).send("J'ai 29 ans.")
    result = model.seen[1][-1]
    assert isinstance(result, ToolResults) and result.results[0].is_error
    assert "ne figure pas" in result.results[0].content
    assert reply.text == "Pardon, quel âge avez-vous ?" and not reply.complete


def test_un_brouillon_incomplet_n_est_pas_relance() -> None:
    model = ScriptedModel([
        call("set_profile", age=29, retirement_age=64, couple=True, sources={
            "age": "j'ai 29 ans", "retirement_age": "à 64 ans", "couple": "en couple"}),
        call("set_earner", index=0, taxable_income=M, annual_growth_pct=1, sources={
            "taxable_income": "2 600 € par mois", "annual_growth_pct": "1 %"}),
        say("Fini."),
        say("Il manque les revenus de votre conjoint : combien gagne-t-il ?"),
    ])
    session = Session(model)
    reply = session.send("j'ai 29 ans, en couple, à 64 ans, 2 600 € par mois, 1 %")
    # Il manque des champs : pas de relance, la réponse du modèle passe telle quelle.
    assert reply.text == "Fini." and not reply.complete
    assert not any(isinstance(t, UserText) and t.text.startswith(REVIEW_PREFIX)
                   for t in session.history)


def test_un_brouillon_complet_mais_incoherent_est_relance_une_fois() -> None:
    said = ("j'ai 29 ans, je vis seule, à 64 ans, 2 600 € par mois, 1 %, 850 € de loyer, "
            "1 400 € par mois, ça suit mes revenus, 80 % à la retraite")
    model = ScriptedModel([
        PROFILE,
        call("set_earner", index=0, taxable_income=M, annual_growth_pct=1, sources={
            "taxable_income": "2 600 € par mois", "annual_growth_pct": "1 %"}),
        call("set_budget", housing={"status": "tenant", "rent": {"amount": 850, "per": "month"}},
             current_expenses={"amount": 1400, "per": "month"}, expenses_follow_income=True,
             retirement_expenses_pct=80, sources={
                 "housing": "850 € de loyer", "current_expenses": "1 400 € par mois",
                 "expenses_follow_income": "ça suit mes revenus",
                 "retirement_expenses_pct": "80 % à la retraite"}),
        say("Fini."),
        say("Vos dépenses suivent-elles vos revenus, ou baissent-elles de 20 % à la retraite ?"),
    ])
    session = Session(model)
    reply = session.send(said)
    review = model.seen[-1][-1]
    assert isinstance(review, UserText) and review.text.startswith(REVIEW_PREFIX)
    assert "suivent les revenus" in review.text and len(model.seen) == 5
    assert reply.text.startswith("Vos dépenses") and not reply.complete
    # La relance n'est pas un message de l'utilisateur : elle ne peut pas servir de citation.
    assert session.user_messages == [said]


def test_un_arret_anormal_est_dit_a_l_utilisateur() -> None:
    reply = Session(ScriptedModel([say("", "refusal")])).send("Bonjour")
    assert reply.error and "refusal" in reply.text


def test_le_nombre_d_appels_par_message_est_borne() -> None:
    model = ScriptedModel([PROFILE] * 3)
    reply = Session(model, max_calls=3).send("j'ai 29 ans, je vis seule, à 64 ans")
    assert reply.error and "n'a pas abouti" in reply.text and len(model.seen) == 3


def test_la_conversation_est_bornee() -> None:
    session = Session(ScriptedModel([say("Bonjour.")]), max_messages=1)
    session.send("Bonjour")
    reply = session.send("Encore moi")
    assert reply.error and "limite de 1 messages" in reply.text


def test_les_consignes_interdisent_calcul_conseil_et_invention() -> None:
    for rule in ("ne calcules rien", "ne conseilles rien", "n'inventes aucune valeur",
                 "net imposable", "hors loyer"):
        assert rule in SYSTEM_PROMPT
