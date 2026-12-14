"""
Couche LLM interchangeable : la conversation de test tourne sur Claude par la
seule interface LLMClient (l'adaptateur compatible OpenAI suit). Les SDK sont remplacés
par des doubles qui enregistrent les requêtes et rendent des réponses écrites à
la main au format de chaque fournisseur ; aucun appel réseau.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from financyou_assistant.llm import (
    AssistantTurn,
    LLMClient,
    LLMConfig,
    ToolResult,
    ToolResults,
    ToolSpec,
    Turn,
    UserText,
    make_client,
)

SYSTEM = "Tu remplis la saisie FinancYou. Tu ne calcules rien."
TOOLS = [ToolSpec("set_profile", "Renseigne l'âge.", {
    "type": "object", "properties": {"age": {"type": "integer"}}, "required": ["age"],
    "additionalProperties": False,
})]


class Block(SimpleNamespace):
    """Bloc de réponse, avec le model_dump des objets pydantic des SDK."""

    def model_dump(self, **_: Any) -> dict[str, Any]:
        return {k: v for k, v in vars(self).items() if v is not None}


class FakeSDK:
    """Rend les réponses dans l'ordre et garde chaque requête reçue."""

    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []
        self.messages = SimpleNamespace(create=self._create)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **request: Any) -> Any:
        self.requests.append(json.loads(json.dumps(request, default=vars)))
        return self.responses.pop(0)


def claude(content: list[Block], stop: str) -> Any:
    return SimpleNamespace(content=content, stop_reason=stop, usage=SimpleNamespace(
        input_tokens=100, output_tokens=20, cache_read_input_tokens=80))


SCRIPTS = {
    "anthropic": [
        claude([Block(type="thinking", thinking="", signature="sig"),
                Block(type="tool_use", id="toolu_1", name="set_profile", input={"age": 40})],
               "tool_use"),
        claude([Block(type="text", text="C'est noté : 40 ans.")], "end_turn"),
    ],
}


def run_conversation(client: LLMClient) -> list[Turn]:
    """La boucle, identique pour tous les fournisseurs."""
    history: list[Turn] = [UserText("J'ai 40 ans.")]
    while True:
        response = client.complete(SYSTEM, history, TOOLS)
        history.append(response.turn)
        if response.stop_reason != "tool_use":
            return history
        history.append(ToolResults(tuple(
            ToolResult(call.id, f"age={call.arguments['age']}") for call in response.turn.tool_calls
        )))


@pytest.mark.parametrize("provider", list(SCRIPTS))
def test_la_meme_conversation_tourne_sur_chaque_fournisseur(provider: str) -> None:
    sdk = FakeSDK(SCRIPTS[provider])
    client = make_client(LLMConfig(provider, "modele-de-test"), sdk)  # type: ignore[arg-type]
    history = run_conversation(client)
    first, last = history[1], history[-1]
    assert isinstance(first, AssistantTurn) and isinstance(last, AssistantTurn)
    assert [(c.name, dict(c.arguments)) for c in first.tool_calls] == [("set_profile", {"age": 40})]
    assert last.text == "C'est noté : 40 ans." and len(sdk.requests) == 2


def test_claude_recoit_consignes_en_cache_outils_et_resultats() -> None:
    sdk = FakeSDK(SCRIPTS["anthropic"])
    run_conversation(make_client(LLMConfig("anthropic", "claude-sonnet-5-5", effort="low"), sdk))
    second = sdk.requests[1]
    assert second["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert second["tools"][0]["input_schema"]["required"] == ["age"]
    assert second["output_config"] == {"effort": "low"} and "tool_choice" not in second
    replayed, results = second["messages"][1], second["messages"][2]
    # Le tour du modèle revient à l'identique, bloc de raisonnement compris.
    assert replayed["content"][0] == {"type": "thinking", "thinking": "", "signature": "sig"}
    assert results["content"] == [{"type": "tool_result", "tool_use_id": "toolu_1",
                                   "content": "age=40", "is_error": False}]


@pytest.mark.parametrize("provider, response, expected", [
    ("anthropic", claude([Block(type="text", text="")], "refusal"), "refusal"),
    ("anthropic", claude([Block(type="text", text="…")], "max_tokens"), "max_tokens"),
    ("anthropic", claude([], "pause_turn"), "other"),
])
def test_les_raisons_d_arret_sont_normalisees(provider: str, response: Any, expected: str) -> None:
    client = make_client(LLMConfig(provider, "m"), FakeSDK([response]))  # type: ignore[arg-type]
    result = client.complete(SYSTEM, [UserText("?")], [])
    assert result.stop_reason == expected and result.raw_stop_reason is not None


def test_un_fournisseur_pas_encore_livre_est_declare() -> None:
    with pytest.raises(NotImplementedError, match="sous-étape suivante"):
        make_client(LLMConfig("openai_compatible", "kimi-k2.6"), FakeSDK([]))


def test_l_usage_compte_les_jetons_lus_en_cache() -> None:
    sdk = FakeSDK(SCRIPTS["anthropic"][:1])
    usage = make_client(LLMConfig("anthropic", "m"), sdk).complete(SYSTEM, [], TOOLS).usage
    assert (usage.input_tokens, usage.output_tokens, usage.cache_read_tokens) == (100, 20, 80)


def test_la_configuration_se_lit_dans_l_environnement() -> None:
    config = LLMConfig.from_env({
        "FINANCYOU_LLM_PROVIDER": "openai_compatible", "FINANCYOU_LLM_MODEL": "kimi-k2.6",
        "FINANCYOU_LLM_BASE_URL": "https://api.example.test/v1",
        "FINANCYOU_LLM_API_KEY": "sk-secret-42",
    })
    assert (config.provider, config.model, config.base_url) == (
        "openai_compatible", "kimi-k2.6", "https://api.example.test/v1")
    assert "sk-secret-42" not in repr(config) and config.api_key == "sk-secret-42"


@pytest.mark.parametrize("environ, message", [
    ({}, "FINANCYOU_LLM_PROVIDER, FINANCYOU_LLM_MODEL"),
    ({"FINANCYOU_LLM_PROVIDER": "gemini", "FINANCYOU_LLM_MODEL": "m"}, "inconnu"),
    ({"FINANCYOU_LLM_PROVIDER": "anthropic", "FINANCYOU_LLM_MODEL": " "}, "non renseigné"),
    ({"FINANCYOU_LLM_PROVIDER": "anthropic", "FINANCYOU_LLM_MODEL": "m",
      "FINANCYOU_LLM_MAX_TOKENS": "beaucoup"}, "entier positif"),
])
def test_une_configuration_invalide_dit_quoi_corriger(
    environ: dict[str, str], message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        LLMConfig.from_env(environ)
