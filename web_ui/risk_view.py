"""
Rapport au risque de l'utilisateur, à l'écran (ADR 0006).

En mode simple, l'aversion au risque λ₀ vient du questionnaire de loteries
(:mod:`investment_calculator.modules.risk_preferences`) ; en mode expert, elle
se règle au curseur. L'épargne retraite peut suivre un profil de gestion
pilotée du PER, qui relève λ sur les courtes durées.

La saisie est un dictionnaire de session ``risk`` :
``{'answers': [bool, ...], 'manual': float | None, 'retirement_profile': str | None}``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from fractions import Fraction
from functools import cache
from typing import Any

from investment_calculator.market_assumptions import load_market_assumptions
from investment_calculator.modules.risk_preferences import (
    LotteryQuestionnaire,
    RetirementGlidePath,
    load_glide_path,
    load_questionnaire,
    long_run_equity_share,
)

__all__ = [
    "DEFAULT_RISK_AVERSION", "RISK_AVERSION_STEPS", "aversion_source_text", "current_question",
    "equity_share_text", "glide_path", "questionnaire", "retirement_profile_labels",
    "risk_aversion",
]

# Valeurs du curseur expert : celles de l'ancien curseur, 0,5 à 20.
RISK_AVERSION_STEPS = [step / 2 for step in range(1, 41)]
# Aversion tant que le questionnaire n'est pas rempli : l'ancienne valeur par
# défaut du curseur, gardée pour que les saisies existantes donnent les mêmes chiffres.
DEFAULT_RISK_AVERSION = 5.0

# La réduction de revenu de chaque question, en mots.
CUT_WORDS = {"1/10": "10 %", "1/5": "20 %", "1/3": "un tiers", "1/2": "moitié",
             "3/4": "trois quarts"}


@cache
def questionnaire() -> LotteryQuestionnaire:
    """Le questionnaire de référence, validé (chargé une fois)."""
    return load_questionnaire()


@cache
def glide_path() -> RetirementGlidePath:
    """La gestion pilotée du PER de référence, validée (chargée une fois)."""
    return load_glide_path()


def retirement_profile_labels() -> dict[str | None, str]:
    """Choix proposés pour l'épargne retraite, du plus dynamique au plus prudent."""
    labels = glide_path().profile_labels
    return {
        None: "Aucun : la même aversion à toutes les durées",
        **{key: labels[key] for key in ('dynamic', 'balanced', 'prudent') if key in labels},
    }


def current_question(answers: Sequence[bool]) -> str | None:
    """
    Réduction de revenu de la question à poser après ``answers``, ou ``None``
    quand le questionnaire est fini.
    """
    step = questionnaire().first_cut
    for accepts in answers:
        if step.startswith("class_"):
            break
        step = questionnaire().next_step(step, accepts)
    return None if step.startswith("class_") else step


def question_text(cut: str) -> str:
    """Texte de la question pour une réduction de revenu ``cut`` (« 1/3 »)."""
    words = CUT_WORDS.get(cut, f"{float(Fraction(cut)):.0%}".replace("%", "\u00a0%"))
    return questionnaire().question.replace("{cut}", words).replace(" de un ", " d'un ")


def risk_aversion(risk: Mapping[str, Any] | None) -> tuple[float, str]:
    """
    λ₀ retenu et sa provenance : ``'expert'`` (curseur), ``'questionnaire'``
    (réponses complètes) ou ``'default'`` (rien de saisi).
    """
    risk = risk or {}
    if risk.get('manual') is not None:
        return float(risk['manual']), 'expert'
    answers = list(risk.get('answers') or [])
    if answers and current_question(answers) is None:
        return questionnaire().risk_aversion(answers), 'questionnaire'
    return DEFAULT_RISK_AVERSION, 'default'


def aversion_source_text(source: str) -> str:
    """D'où vient l'aversion affichée, en une phrase."""
    return {
        'expert': "réglée au curseur (mode expert)",
        'questionnaire': "déduite de vos réponses",
        'default': "valeur par défaut : répondez aux questions pour obtenir la vôtre",
    }[source]


def equity_share_text(aversion: float) -> str:
    """
    Repère de lecture : part d'actions de long terme qui découle de λ face au
    taux sans risque (Merton), avec les hypothèses de marché de l'application.
    """
    assumptions = load_market_assumptions()
    share = long_run_equity_share(
        aversion, expected_return=assumptions.risk_free_rate_mean
        + assumptions.equity_risk_premium,
        volatility=assumptions.equity_volatility,
        risk_free_rate=assumptions.risk_free_rate_mean,
    )
    return (
        f"À titre de repère, cette aversion conduit à environ {share:.0%} d'actions "
        "face à un placement sans risque, sur le long terme".replace("%", "\u00a0%")
        + f" (prime de risque des actions {assumptions.equity_risk_premium:.0%}, "
        f"volatilité {assumptions.equity_volatility:.0%}).".replace("%", "\u00a0%")
    )
