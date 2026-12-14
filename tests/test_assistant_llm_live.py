"""
La conversation de test, sur les vrais fournisseurs. Ignoré par défaut : ces
appels coûtent et demandent des clés. Pour le lancer :

    FINANCYOU_LLM_LIVE=1 ANTHROPIC_API_KEY=... python -m pytest tests/test_assistant_llm_live.py
    FINANCYOU_LLM_LIVE=1 FINANCYOU_LLM_LIVE_MODEL=... FINANCYOU_LLM_BASE_URL=... \\
        FINANCYOU_LLM_API_KEY=... python -m pytest tests/test_assistant_llm_live.py

Le modèle Claude se choisit par FINANCYOU_LLM_LIVE_CLAUDE_MODEL ; sans lui, le
test Claude est ignoré. Le test compatible OpenAI demande FINANCYOU_LLM_BASE_URL.
"""

from __future__ import annotations

import os

import pytest

from financyou_assistant.llm import AssistantTurn, LLMConfig, make_client
from tests.test_assistant_llm import run_conversation

pytestmark = pytest.mark.skipif(
    os.environ.get("FINANCYOU_LLM_LIVE") != "1",
    reason="appels réels désactivés : FINANCYOU_LLM_LIVE=1 pour les lancer",
)


def _configs() -> list[LLMConfig]:
    configs = []
    if model := os.environ.get("FINANCYOU_LLM_LIVE_CLAUDE_MODEL"):
        configs.append(LLMConfig("anthropic", model, max_tokens=4000))
    if (model := os.environ.get("FINANCYOU_LLM_LIVE_MODEL")) and os.environ.get(
            "FINANCYOU_LLM_BASE_URL"):
        configs.append(LLMConfig("openai_compatible", model,
                                 base_url=os.environ["FINANCYOU_LLM_BASE_URL"],
                                 api_key=os.environ.get("FINANCYOU_LLM_API_KEY"),
                                 max_tokens=4000))
    return configs


@pytest.mark.parametrize("config", _configs(), ids=lambda c: f"{c.provider}:{c.model}")
def test_la_conversation_de_test_sur_un_vrai_modele(config: LLMConfig) -> None:
    history = run_conversation(make_client(config))
    calls = [c for t in history if isinstance(t, AssistantTurn) for c in t.tool_calls]
    assert calls and calls[0].name == "set_profile" and calls[0].arguments.get("age") == 40
