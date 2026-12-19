"""
Couche LLM interchangeable : une même conversation tourne sur Claude et sur une
API compatible OpenAI sans changer le code de la boucle. Les SDK sont remplacés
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
    ToolCall,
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
        input_tokens=100, output_tokens=20, cache_read_input_tokens=80,
        cache_creation_input_tokens=30))


def chat(content: str | None, calls: list[Any], finish: str) -> Any:
    message = Block(role="assistant", content=content, tool_calls=calls or None,
                    annotations=[], reasoning_content="je réfléchis" if calls else None)
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason=finish)],
        usage=SimpleNamespace(prompt_tokens=100, completion_tokens=20,
                              prompt_tokens_details=SimpleNamespace(cached_tokens=64)))


def function_call(call_id: str, name: str, arguments: str) -> Block:
    return Block(id=call_id, type="function",
                 function=SimpleNamespace(name=name, arguments=arguments))


SCRIPTS = {
    "anthropic": [
        claude([Block(type="thinking", thinking="", signature="sig"),
                Block(type="tool_use", id="toolu_1", name="set_profile", input={"age": 40})],
               "tool_use"),
        claude([Block(type="text", text="C'est noté : 40 ans.")], "end_turn"),
    ],
    "openai_compatible": [
        chat(None, [function_call("call_1", "set_profile", '{"age": 40}')], "tool_calls"),
        chat("C'est noté : 40 ans.", [], "stop"),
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


def test_l_api_compatible_recoit_consignes_et_reponses_d_outil() -> None:
    sdk = FakeSDK(SCRIPTS["openai_compatible"])
    run_conversation(make_client(LLMConfig("openai_compatible", "kimi-k2.6"), sdk))
    messages = sdk.requests[1]["messages"]
    assert messages[0] == {"role": "system", "content": SYSTEM}
    assert sdk.requests[1]["tools"][0]["function"]["parameters"]["required"] == ["age"]
    assert messages[2]["reasoning_content"] == "je réfléchis" and "annotations" not in messages[2]
    assert messages[3] == {"role": "tool", "tool_call_id": "call_1", "content": "age=40"}


def test_un_tour_d_un_autre_fournisseur_est_reconstruit() -> None:
    turn = AssistantTurn("Je note.", (ToolCall("toolu_9", "set_profile", {"age": 52}),),
                         "anthropic", [{"type": "thinking", "signature": "x"}])
    history: list[Turn] = [UserText("52 ans"), turn,
                           ToolResults((ToolResult("toolu_9", "refusé", is_error=True),))]
    sdk = FakeSDK([chat("D'accord.", [], "stop")])
    make_client(LLMConfig("openai_compatible", "mistral"), sdk).complete(SYSTEM, history, TOOLS)
    assistant, tool = sdk.requests[0]["messages"][2:4]
    assert "thinking" not in json.dumps(assistant)
    assert json.loads(assistant["tool_calls"][0]["function"]["arguments"]) == {"age": 52}
    assert tool["content"] == "ERREUR : refusé"


@pytest.mark.parametrize("provider, response, expected", [
    ("anthropic", claude([Block(type="text", text="")], "refusal"), "refusal"),
    ("anthropic", claude([Block(type="text", text="…")], "max_tokens"), "max_tokens"),
    ("anthropic", claude([], "pause_turn"), "other"),
    ("openai_compatible", chat("", [], "content_filter"), "refusal"),
    ("openai_compatible", chat("…", [], "length"), "max_tokens"),
])
def test_les_raisons_d_arret_sont_normalisees(provider: str, response: Any, expected: str) -> None:
    client = make_client(LLMConfig(provider, "m"), FakeSDK([response]))  # type: ignore[arg-type]
    result = client.complete(SYSTEM, [UserText("?")], [])
    assert result.stop_reason == expected and result.raw_stop_reason is not None


def test_des_arguments_illisibles_ne_sont_pas_devines() -> None:
    sdk = FakeSDK([chat(None, [function_call("c", "set_profile", "{age: quarante")],
                        "tool_calls")])
    result = make_client(LLMConfig("openai_compatible", "m"), sdk).complete(SYSTEM, [], TOOLS)
    assert result.turn.tool_calls[0].arguments == {}


def test_l_usage_compte_les_jetons_lus_en_cache() -> None:
    sdk = FakeSDK(SCRIPTS["anthropic"][:1])
    usage = make_client(LLMConfig("anthropic", "m"), sdk).complete(SYSTEM, [], TOOLS).usage
    assert (usage.input_tokens, usage.output_tokens, usage.cache_read_tokens,
            usage.cache_write_tokens) == (100, 20, 80, 30)


@pytest.mark.parametrize("cache_history", [True, False])
def test_l_historique_se_met_en_cache_sauf_si_on_le_coupe(cache_history: bool) -> None:
    sdk = FakeSDK(SCRIPTS["anthropic"][:1])
    config = LLMConfig("anthropic", "m", cache_history=cache_history)
    make_client(config, sdk).complete(SYSTEM, [UserText("?")], TOOLS)
    request = sdk.requests[0]
    assert ("cache_control" in request) is cache_history
    assert request["system"][0]["cache_control"] == {"type": "ephemeral"}


def test_le_cache_d_historique_se_coupe_par_l_environnement() -> None:
    env = {"FINANCYOU_LLM_PROVIDER": "anthropic", "FINANCYOU_LLM_MODEL": "m"}
    assert LLMConfig.from_env(env).cache_history
    assert not LLMConfig.from_env({**env, "FINANCYOU_LLM_CACHE_HISTORY": "0"}).cache_history


def test_la_configuration_se_lit_dans_l_environnement() -> None:
    config = LLMConfig.from_env({
        "FINANCYOU_LLM_PROVIDER": "openai_compatible", "FINANCYOU_LLM_MODEL": "kimi-k2.6",
        "FINANCYOU_LLM_BASE_URL": "https://api.example.test/v1",
        "FINANCYOU_LLM_API_KEY": "sk-secret-42",
    })
    assert (config.provider, config.model, config.base_url) == (
        "openai_compatible", "kimi-k2.6", "https://api.example.test/v1")
    assert "sk-secret-42" not in repr(config) and config.api_key == "sk-secret-42"


def test_sans_configuration_le_modele_par_defaut_est_sonnet() -> None:
    config = LLMConfig.from_env({})
    assert (config.provider, config.model, config.cache_history) == (
        "anthropic", "claude-sonnet-5-5", True)


@pytest.mark.parametrize("environ, message", [
    ({"FINANCYOU_LLM_PROVIDER": "openai_compatible"}, "FINANCYOU_LLM_MODEL"),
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
