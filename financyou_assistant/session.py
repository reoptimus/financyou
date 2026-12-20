"""
Boucle de conversation : l'utilisateur écrit, le modèle remplit le brouillon par
les outils ou pose une question. Rien n'est appliqué à la saisie de
l'application ici : le brouillon attend l'écran de validation.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from financyou_assistant.draft import PROFILE_BUDGET, Draft
from financyou_assistant.llm import (
    LLMClient,
    ToolCall,
    ToolResult,
    ToolResults,
    Turn,
    UserText,
)
from financyou_assistant.tools import draft_missing, run_tool, tools_for
from financyou_assistant.validation import coherence_errors, form_errors, incomplete

__all__ = ["FULL_RULES", "SYSTEM_PROMPT", "Reply", "Session", "system_prompt"]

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

FULL_RULES = """

Reste de la saisie. Après le profil et le budget, couvre chaque rubrique, sans \
en sauter : placements déjà ouverts (set_holding), épargne disponible pour les \
projets (set_available_savings), projets à venir (set_project), crédits autres \
que celui de la résidence principale (set_loan), biens locatifs à acheter \
(set_rental_property), temps partiel ou congé à venir (set_work_change), et \
questionnaire de risque (risk_question). Tu peux regrouper ces questions.
- Quand l'utilisateur n'a rien dans une rubrique, ou ne veut pas répondre au \
questionnaire, appelle declare_none en citant sa réponse.
- Un bien locatif loué demande la part du loyer encaissée et le régime \
d'imposition des loyers (micro-foncier ou régime réel). Un loyer conventionné \
(intermédiaire, social) n'est pas un régime d'imposition.
- Pour un placement, il faut sa valeur, le total des versements et depuis \
combien d'années il est ouvert. Une année d'ouverture ne suffit pas : demande \
depuis combien d'années.
- Pour un projet, choisis le modèle qui correspond et donne ses réponses. Le \
programme fait les calculs, l'annuité d'un crédit comprise. Un bien acheté \
pour être loué va dans set_rental_property, pas dans les projets.
- Un bien locatif déjà acheté les années passées ne peut pas être saisi ici : \
dis-le à l'utilisateur et invite-le à le saisir dans la page Locatif.
- Pour le questionnaire de risque, ne demande pas à l'utilisateur s'il veut \
y répondre : appelle directement risk_question sans réponse, la question est \
posée telle quelle ; s'il refuse de répondre, appelle declare_none. Ensuite, \
transmets chaque réponse (oui ou non) par risk_question, jusqu'à la fin du \
questionnaire."""


def system_prompt(scope: tuple[str, ...]) -> str:
    """Consignes du modèle pour la portée de la conversation."""
    return SYSTEM_PROMPT if scope == PROFILE_BUDGET else SYSTEM_PROMPT + FULL_RULES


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
    max_calls: int = 12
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
            response = self.client.complete(system_prompt(self.draft.scope), self.history,
                                            tools_for(self.draft.scope))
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
            if problems and not reviewed and not draft_missing(self.draft):
                # Brouillon complet mais incohérent : une relance, pas davantage.
                reviewed = True
                self.history.append(UserText(f"{REVIEW_PREFIX} Corrige ou demande :\n"
                                             + "\n".join(problems)))
                continue
            return Reply(response.turn.text, complete=self.is_complete(),
                         open_fields=tuple(draft_missing(self.draft)))
        return Reply("L'assistant n'a pas abouti sur ce message. Reformulez, ou continuez "
                     "dans les pages de l'application.", error=True)

    def problems(self) -> list[str]:
        """Écarts de forme et de cohérence du brouillon, hors champs manquants."""
        inputs = self.draft.inputs()
        shape = [e for e in form_errors(inputs) if not incomplete(e)]
        return shape + coherence_errors(inputs)

    def is_complete(self) -> bool:
        """Portée remplie, sans écart : prêt pour l'écran de validation."""
        return not draft_missing(self.draft) and not self.problems()

    def _run_tools(self, calls: tuple[ToolCall, ...]) -> tuple[str | None, tuple[str, ...]]:
        results, questions, fields = [], [], []
        for call in calls:
            outcome = run_tool(call.name, call.arguments, self.draft, self.user_messages)
            results.append(ToolResult(call.id, outcome.content, outcome.is_error))
            if outcome.question:
                questions.append(outcome.question)
                fields += [str(f) for f in call.arguments.get("fields", outcome.fields)]
        # Tous les résultats repartent ensemble, avant le prochain message.
        self.history.append(ToolResults(tuple(results)))
        return ("\n".join(questions) if questions else None), tuple(fields)
