"""
Couche LLM interchangeable : un fournisseur se choisit par configuration.

La boucle de l'assistant ne parle qu'à :class:`LLMClient`, avec des types neutres
(:class:`UserText`, :class:`AssistantTurn`, :class:`ToolResults`). Chaque
adaptateur traduit vers l'API de son fournisseur et en revient. Changer de
modèle revient à changer trois valeurs : ``provider``, ``model``, ``base_url``.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

__all__ = [
    "DEFAULT_MODEL",
    "DEFAULT_PROVIDER",
    "PROVIDERS", "AssistantTurn", "LLMClient", "LLMConfig", "LLMResponse", "StopReason",
    "ToolCall", "ToolResult", "ToolResults", "ToolSpec", "Turn", "Usage", "UserText",
    "make_client",
]

Provider = Literal["anthropic", "openai_compatible"]
PROVIDERS: tuple[Provider, ...] = ("anthropic", "openai_compatible")
# Modèle par défaut : décision de seb du 19 décembre 2026, sur la mesure du banc
# (Sonnet 5.5 60/60 conversations exactes, 0,034 $ par conversation avec cache).
DEFAULT_PROVIDER: Provider = "anthropic"
DEFAULT_MODEL = "claude-sonnet-5-5"

# Raison d'arrêt, la même pour tous les fournisseurs. « other » garde la raison
# brute dans LLMResponse.raw_stop_reason : la boucle ne doit pas l'ignorer.
StopReason = Literal["end", "tool_use", "max_tokens", "refusal", "other"]


@dataclass(frozen=True)
class ToolSpec:
    """Un outil offert au modèle : nom, description, schéma JSON des arguments."""

    name: str
    description: str
    input_schema: Mapping[str, Any]


@dataclass(frozen=True)
class ToolCall:
    """Un appel d'outil demandé par le modèle, arguments déjà décodés."""

    id: str
    name: str
    arguments: Mapping[str, Any]


@dataclass(frozen=True)
class ToolResult:
    """Réponse de l'application à un appel d'outil."""

    call_id: str
    content: str
    is_error: bool = False


@dataclass(frozen=True)
class UserText:
    """Ce que l'utilisateur a écrit."""

    text: str


@dataclass(frozen=True)
class AssistantTurn:
    """
    Un tour du modèle. ``native`` est la réponse telle que le fournisseur
    ``provider`` l'a rendue : elle lui est renvoyée à l'identique au tour suivant
    (blocs de raisonnement compris). Un autre fournisseur reconstruit le tour à
    partir de ``text`` et ``tool_calls``.
    """

    text: str
    tool_calls: tuple[ToolCall, ...] = ()
    provider: str = ""
    native: Any = None


@dataclass(frozen=True)
class ToolResults:
    """Les réponses à tous les appels d'outils d'un tour, renvoyées ensemble."""

    results: tuple[ToolResult, ...]


Turn = UserText | AssistantTurn | ToolResults


@dataclass(frozen=True)
class Usage:
    """
    Jetons consommés par un appel. ``input_tokens`` ne compte que l'entrée hors
    cache ; ``cache_read_tokens`` sont lus depuis le cache, ``cache_write_tokens``
    y sont écrits (facturés un peu plus cher que l'entrée, une seule fois).
    """

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


@dataclass(frozen=True)
class LLMResponse:
    """Réponse d'un appel, dans les types neutres."""

    turn: AssistantTurn
    stop_reason: StopReason
    raw_stop_reason: str | None = None
    usage: Usage = field(default_factory=Usage)


class LLMClient(Protocol):
    """Ce que la boucle attend d'un fournisseur."""

    def complete(
        self, system: str, history: Sequence[Turn], tools: Sequence[ToolSpec],
    ) -> LLMResponse:
        """Un appel au modèle sur l'historique complet ; ne modifie pas ``history``."""
        ...


@dataclass(frozen=True)
class LLMConfig:
    """
    Choix du fournisseur et du modèle.

    ``api_key`` vide : chaque SDK lit sa variable habituelle (``ANTHROPIC_API_KEY``,
    ``OPENAI_API_KEY``). ``effort`` ne sert qu'aux modèles Claude qui l'acceptent.
    ``cache_history`` met aussi en cache l'historique de la conversation (Claude) ;
    les consignes et les outils le sont toujours.
    """

    provider: Provider
    model: str
    base_url: str | None = None
    api_key: str | None = field(default=None, repr=False)
    max_tokens: int = 16000
    effort: str | None = None
    cache_history: bool = True

    def __post_init__(self) -> None:
        if self.provider not in PROVIDERS:
            raise ValueError(
                f"Fournisseur LLM {self.provider!r} inconnu : choisissez parmi "
                f"{', '.join(PROVIDERS)} (variable FINANCYOU_LLM_PROVIDER)."
            )
        if not self.model.strip():
            raise ValueError(
                "Modèle LLM non renseigné : indiquez-le (variable FINANCYOU_LLM_MODEL), "
                "par exemple claude-sonnet-5-5."
            )
        if self.max_tokens <= 0:
            raise ValueError(f"max_tokens vaut {self.max_tokens} : donnez un entier positif.")

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> LLMConfig:
        """
        Configuration lue dans ``FINANCYOU_LLM_PROVIDER`` et ``FINANCYOU_LLM_MODEL``
        (par défaut ``anthropic`` et ``claude-sonnet-5-5``, choix de seb du
        19 décembre 2026 après le banc), ``FINANCYOU_LLM_BASE_URL``
        et, facultatives, ``FINANCYOU_LLM_API_KEY``,
        ``FINANCYOU_LLM_MAX_TOKENS``, ``FINANCYOU_LLM_EFFORT``,
        ``FINANCYOU_LLM_CACHE_HISTORY`` (``0`` pour ne cacher que les consignes).

        Raises:
            ValueError: une variable obligatoire manque ou est invalide ; le
                message la nomme.
        """
        env = os.environ if environ is None else environ
        provider = env.get("FINANCYOU_LLM_PROVIDER") or DEFAULT_PROVIDER
        model = env.get("FINANCYOU_LLM_MODEL") or (
            DEFAULT_MODEL if provider == DEFAULT_PROVIDER else "")
        if not model:
            raise ValueError(
                f"Configuration LLM incomplète : définissez FINANCYOU_LLM_MODEL pour le "
                f"fournisseur {provider!r} (fournisseurs possibles : {', '.join(PROVIDERS)})."
            )
        max_tokens = env.get("FINANCYOU_LLM_MAX_TOKENS") or "16000"
        if not max_tokens.isdigit():
            raise ValueError(
                f"FINANCYOU_LLM_MAX_TOKENS vaut {max_tokens!r} : donnez un entier positif."
            )
        return cls(
            provider=provider,  # type: ignore[arg-type]
            model=model,
            base_url=env.get("FINANCYOU_LLM_BASE_URL") or None,
            api_key=env.get("FINANCYOU_LLM_API_KEY") or None,
            max_tokens=int(max_tokens),
            effort=env.get("FINANCYOU_LLM_EFFORT") or None,
            cache_history=env.get("FINANCYOU_LLM_CACHE_HISTORY", "1") != "0",
        )


def make_client(config: LLMConfig, sdk_client: Any = None) -> LLMClient:
    """
    Le client du fournisseur choisi. ``sdk_client`` remplace le client du SDK
    (tests) ; sinon il est construit depuis ``config``.
    """
    if config.provider == "anthropic":
        from financyou_assistant.providers.anthropic_client import AnthropicClient

        return AnthropicClient(config, sdk_client)
    from financyou_assistant.providers.openai_client import OpenAICompatibleClient

    return OpenAICompatibleClient(config, sdk_client)
