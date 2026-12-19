"""
Boucle de conversation : l'utilisateur écrit, le modèle remplit le brouillon par
les outils ou pose une question. Rien n'est appliqué à la saisie de
l'application ici : le brouillon attend l'écran de validation.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from financyou_assistant.draft import Draft
from financyou_assistant.llm import (
    LLMClient,
    ToolCall,
    ToolResult,
    ToolResults,
    Turn,
    UserText,
)
from financyou_assistant.tools import TOOLS, missing_fields, run_tool
from financyou_assistant.validation import coherence_errors, form_errors, incomplete

__all__ = ["SYSTEM_PROMPT", "Reply", "Session"]

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """\
Tu aides un particulier à remplir la saisie de FinancYou, un outil qui projette \
son patrimoine. Ton seul rôle : transformer ce qu'il dit en valeurs de saisie, \
par les outils set_profile, set_earner et set_budget.

Règles :
- Tu ne calcules rien et tu ne conseilles rien. Tu ne commentes ni sa situation \
ni ce que l'outil projettera.
- Tu n'inventes aucune valeur. Si une valeur manque ou est ambiguë, tu la \
demandes avec ask_user ; tu peux regrouper plusieurs questions dans un message. \
Toute question passe par ask_user, jamais par un simple texte.
- Un montant sans période (par mois ou par an) est ambigu : demande la période.
- Recopie les montants avec leur période (par mois ou par an) et les \
pourcentages en points, tels que l'utilisateur les a dits. Le programme convertit.
- Pour chaque valeur, cite dans sources les mots exacts de l'utilisateur.
- Le revenu est le net imposable. Un « net » sans précision ou un net à payer \
ne suffit pas : demande le net imposable.
- Le loyer s'entend charges comprises. Si l'utilisateur ne dit pas si son \
loyer comprend les charges, demande.
- Les dépenses courantes s'entendent hors loyer, remboursements de crédit et \
impôt sur le revenu. Un montant donné sans parler d'impôt s'entend hors impôt : \
ne pose pas la question. Demande seulement si l'utilisateur paie un loyer ou un \
crédit et n'a pas dit s'il l'a compté.
- Si l'utilisateur dit comment ses dépenses changeront à la retraite (en %), \
ses dépenses ne suivent pas ses revenus : expenses_follow_income vaut false.
- La retraite de chaque adulte se compte en années à partir d'aujourd'hui. Ne la \
renseigne que si l'utilisateur parle aussi de sa pension.
- Ne redemande pas ce que l'utilisateur a déjà répondu.
- Quand un outil refuse une valeur, suis la raison donnée : corrige ou demande.
- Quand tout est rempli, dis-le en une phrase : l'utilisateur vérifiera chaque \
valeur sur l'écran de validation.
Réponds en français, brièvement."""

REVIEW_PREFIX = "[Contrôle automatique, pas un message de l'utilisateur]"


@dataclass(frozen=True)
class Reply:
    """Ce que l'interface affiche après un message de l'utilisateur."""

    text: str
    complete: bool = False
    error: bool = False
    asked_fields: tuple[str, ...] = ()
    # Champs encore manquants quand le modèle a répondu en texte (question libre ou fin).
    open_fields: tuple[str, ...] = ()


@dataclass
class Session:
    """
    Une conversation de remplissage. ``max_calls`` borne les appels au modèle
    par message de l'utilisateur ; ``max_messages`` borne la conversation.
    """

    client: LLMClient
    draft: Draft = field(default_factory=Draft)
    max_calls: int = 8
    max_messages: int = 30
    history: list[Turn] = field(default_factory=list)
    user_messages: list[str] = field(default_factory=list)
    calls: int = 0

    def send(self, text: str) -> Reply:
        """Traite un message de l'utilisateur et rend la réponse à afficher."""
        if len(self.user_messages) >= self.max_messages:
            return Reply(f"La conversation a atteint sa limite de {self.max_messages} messages. "
                         "Vérifiez le brouillon et complétez la saisie dans les pages de "
                         "l'application.", error=True)
        self.user_messages.append(text)
        self.history.append(UserText(text))
        reviewed = False
        for _ in range(self.max_calls):
            self.calls += 1
            response = self.client.complete(SYSTEM_PROMPT, self.history, TOOLS)
            self.history.append(response.turn)
            if response.stop_reason == "tool_use":
                question, fields = self._run_tools(response.turn.tool_calls)
                if question is not None:
                    return Reply(question, complete=self.is_complete(), asked_fields=fields)
                continue
            if response.stop_reason != "end":
                logger.warning("Arrêt du modèle : %s", response.raw_stop_reason)
                return Reply("L'assistant n'a pas pu répondre "
                             f"({response.raw_stop_reason or response.stop_reason}). "
                             "Reformulez votre message, ou continuez dans les pages de "
                             "l'application.", error=True)
            problems = self.problems()
            if problems and not reviewed and not missing_fields(self.draft.inputs()):
                # Brouillon complet mais incohérent : une relance, pas davantage.
                reviewed = True
                self.history.append(UserText(f"{REVIEW_PREFIX} Corrige ou demande :\n"
                                             + "\n".join(problems)))
                continue
            return Reply(response.turn.text, complete=self.is_complete(),
                         open_fields=tuple(missing_fields(self.draft.inputs())))
        return Reply("L'assistant n'a pas abouti sur ce message. Reformulez, ou continuez "
                     "dans les pages de l'application.", error=True)

    def problems(self) -> list[str]:
        """Écarts de forme et de cohérence du brouillon, hors champs manquants."""
        inputs = self.draft.inputs()
        shape = [e for e in form_errors(inputs) if not incomplete(e)]
        return shape + coherence_errors(inputs)

    def is_complete(self) -> bool:
        """Profil et budget remplis, sans écart : prêt pour l'écran de validation."""
        return not missing_fields(self.draft.inputs()) and not self.problems()

    def _run_tools(self, calls: tuple[ToolCall, ...]) -> tuple[str | None, tuple[str, ...]]:
        results, questions, fields = [], [], []
        for call in calls:
            outcome = run_tool(call.name, call.arguments, self.draft, self.user_messages)
            results.append(ToolResult(call.id, outcome.content, outcome.is_error))
            if outcome.question:
                questions.append(outcome.question)
                fields += [str(f) for f in call.arguments.get("fields", [])]
        # Tous les résultats repartent ensemble, avant le prochain message.
        self.history.append(ToolResults(tuple(results)))
        return ("\n".join(questions) if questions else None), tuple(fields)
