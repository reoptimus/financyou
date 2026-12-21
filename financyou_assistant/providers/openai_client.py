"""
Adaptateur compatible OpenAI (Chat Completions) : Kimi, Mistral et les autres
fournisseurs qui exposent cette API, choisis par ``base_url``.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from typing import Any

from financyou_assistant.llm import (
    AssistantTurn,
    LLMConfig,
    LLMResponse,
    StopReason,
    ToolCall,
    ToolResults,
    ToolSpec,
    Turn,
    Usage,
    UserText,
)

logger = logging.getLogger(__name__)

PROVIDER = "openai_compatible"

_STOP_REASONS: dict[str, StopReason] = {
    "stop": "end", "tool_calls": "tool_use", "length": "max_tokens",
    "content_filter": "refusal",
}


class OpenAICompatibleClient:
    """Appels à une API Chat Completions, via le SDK ``openai``."""

    def __init__(self, config: LLMConfig, sdk_client: Any = None) -> None:
        self.config = config
        if sdk_client is None:
            try:
                import openai
            except ImportError as error:
                raise ImportError(
                    "Le SDK openai n'est pas installé : pip install 'financyou[assistant]'."
                ) from error
            sdk_client = openai.OpenAI(api_key=config.api_key, base_url=config.base_url)
        self.sdk = sdk_client

    def complete(
        self, system: str, history: Sequence[Turn], tools: Sequence[ToolSpec],
    ) -> LLMResponse:
        messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
        for turn in history:
            messages += _messages(turn)
        request: dict[str, Any] = {
            "model": self.config.model,
            "max_tokens": self.config.max_tokens,
            "messages": messages,
        }
        if tools:
            request["tools"] = [
                {"type": "function", "function": {
                    "name": t.name, "description": t.description,
                    "parameters": dict(t.input_schema)}}
                for t in tools
            ]
        response = self.sdk.chat.completions.create(**request)
        return _response(response)


def _messages(turn: Turn) -> list[dict[str, Any]]:
    if isinstance(turn, UserText):
        return [{"role": "user", "content": turn.text}]
    if isinstance(turn, ToolResults):
        # L'API n'a pas de drapeau d'erreur : il est porté dans le contenu.
        return [
            {"role": "tool", "tool_call_id": r.call_id,
             "content": f"ERREUR : {r.content}" if r.is_error else r.content}
            for r in turn.results
        ]
    if turn.provider == PROVIDER and turn.native is not None:
        return [turn.native]
    message: dict[str, Any] = {"role": "assistant", "content": turn.text or None}
    if turn.tool_calls:
        message["tool_calls"] = [
            {"id": c.id, "type": "function", "function": {
                "name": c.name, "arguments": json.dumps(dict(c.arguments), ensure_ascii=False)}}
            for c in turn.tool_calls
        ]
    return [message]


def _arguments(name: str, raw: str | None) -> dict[str, Any]:
    """
    Arguments d'un appel, décodés. Un JSON illisible n'est pas deviné : l'appel
    est rendu sans arguments et la validation du brouillon le refusera.
    """
    try:
        decoded = json.loads(raw or "{}")
    except json.JSONDecodeError:
        # Les arguments citent l'utilisateur : on ne journalise que leur taille.
        logger.warning("Arguments illisibles pour l'outil %s (%d caractères).", name,
                       len(raw or ""))
        return {}
    return decoded if isinstance(decoded, dict) else {}


def _response(response: Any) -> LLMResponse:
    choice = response.choices[0]
    message = choice.message
    calls = tuple(
        ToolCall(c.id, c.function.name, _arguments(c.function.name, c.function.arguments))
        for c in (message.tool_calls or [])
    )
    # Seuls les champs que l'API relit ; reasoning_content (Kimi en mode
    # raisonnement) doit revenir avec les appels d'outils.
    dumped = message.model_dump(mode="json", exclude_none=True)
    native = {"role": "assistant", "content": dumped.get("content"),
              **{k: dumped[k] for k in ("tool_calls", "reasoning_content") if k in dumped}}
    raw = choice.finish_reason
    stop = _STOP_REASONS.get(raw or "", "other")
    if stop == "other":
        logger.warning("Raison d'arrêt non prévue : %r", raw)
    usage = response.usage
    cached = getattr(getattr(usage, "prompt_tokens_details", None), "cached_tokens", 0)
    return LLMResponse(
        turn=AssistantTurn(message.content or "", calls, PROVIDER, native),
        stop_reason=stop, raw_stop_reason=raw,
        usage=Usage(int(getattr(usage, "prompt_tokens", 0) or 0),
                    int(getattr(usage, "completion_tokens", 0) or 0), int(cached or 0)),
    )
