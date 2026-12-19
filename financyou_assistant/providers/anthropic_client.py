"""Adaptateur Claude : API Messages du SDK officiel ``anthropic``."""

from __future__ import annotations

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

PROVIDER = "anthropic"

_STOP_REASONS: dict[str, StopReason] = {
    "end_turn": "end", "stop_sequence": "end", "tool_use": "tool_use",
    "max_tokens": "max_tokens", "refusal": "refusal",
}


class AnthropicClient:
    """
    Appels à Claude. Consignes et outils sont mis en cache (préfixe identique
    d'un tour à l'autre) ; le choix d'outil reste au modèle (« auto »), seul mode
    accepté par les modèles Claude récents.
    """

    def __init__(self, config: LLMConfig, sdk_client: Any = None) -> None:
        self.config = config
        if sdk_client is None:
            try:
                import anthropic
            except ImportError as error:
                raise ImportError(
                    "Le SDK anthropic n'est pas installé : pip install 'financyou[assistant]'."
                ) from error
            sdk_client = anthropic.Anthropic(api_key=config.api_key, base_url=config.base_url)
        self.sdk = sdk_client

    def complete(
        self, system: str, history: Sequence[Turn], tools: Sequence[ToolSpec],
    ) -> LLMResponse:
        request: dict[str, Any] = {
            "model": self.config.model,
            "max_tokens": self.config.max_tokens,
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": [_message(turn) for turn in history],
        }
        if tools:
            request["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": dict(t.input_schema)}
                for t in tools
            ]
        if self.config.cache_history:
            # Cache automatique : le point de cache suit la fin de la conversation,
            # chaque tour relit le précédent depuis le cache au lieu de le refacturer.
            request["cache_control"] = {"type": "ephemeral"}
        if self.config.effort:
            request["output_config"] = {"effort": self.config.effort}
        response = self.sdk.messages.create(**request)
        return _response(response)


def _message(turn: Turn) -> dict[str, Any]:
    if isinstance(turn, UserText):
        return {"role": "user", "content": turn.text}
    if isinstance(turn, ToolResults):
        return {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": r.call_id, "content": r.content,
             "is_error": r.is_error}
            for r in turn.results
        ]}
    if turn.provider == PROVIDER and turn.native is not None:
        # Rendu à l'identique : les blocs de raisonnement doivent revenir inchangés.
        return {"role": "assistant", "content": turn.native}
    content: list[dict[str, Any]] = [{"type": "text", "text": turn.text}] if turn.text else []
    content += [
        {"type": "tool_use", "id": c.id, "name": c.name, "input": dict(c.arguments)}
        for c in turn.tool_calls
    ]
    return {"role": "assistant", "content": content}


def _response(response: Any) -> LLMResponse:
    texts: list[str] = []
    calls: list[ToolCall] = []
    for block in response.content:
        if block.type == "text":
            texts.append(block.text)
        elif block.type == "tool_use":
            calls.append(ToolCall(block.id, block.name, dict(block.input)))
    native = [block.model_dump(mode="json", exclude_none=True) for block in response.content]
    raw = response.stop_reason
    stop = _STOP_REASONS.get(raw or "", "other")
    if stop == "other":
        logger.warning("Raison d'arrêt Claude non prévue : %r", raw)
    usage = response.usage
    return LLMResponse(
        turn=AssistantTurn("".join(texts), tuple(calls), PROVIDER, native),
        stop_reason=stop, raw_stop_reason=raw,
        usage=Usage(int(usage.input_tokens or 0), int(usage.output_tokens or 0),
                    int(getattr(usage, "cache_read_input_tokens", 0) or 0),
                    int(getattr(usage, "cache_creation_input_tokens", 0) or 0)),
    )
