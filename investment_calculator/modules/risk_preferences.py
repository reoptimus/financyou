"""
Préférences face au risque : niveau de départ de l'aversion et sa pente avec
l'âge (ADR 0006).

Deux données d'entrée sourcées (``risk_preferences/*.json``), aucune valeur
dans le code :

- le questionnaire de loteries sur le revenu (Barsky et al., 1997) donne
  l'aversion de départ λ₀ ;
- la gestion pilotée du plan d'épargne retraite (arrêté du 7 août 2019) donne,
  selon le profil et le nombre d'années avant la retraite, la part minimale
  d'actifs à faible risque, sur laquelle la pente avec l'âge est calée.

λ est lu comme l'aversion relative au risque d'une utilité CRRA, dont la
fonction moyenne-variance de l'optimiseur est l'approximation du second ordre.
Un fichier non validé (``validated_by`` vide) est refusé au chargement, sauf
demande explicite : une valeur non validée ne doit pas atteindre un utilisateur.
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

from scipy.optimize import brentq

logger = logging.getLogger(__name__)

__all__ = [
    "LotteryQuestionnaire",
    "RetirementGlidePath",
    "indifference_risk_aversion",
    "load_glide_path",
    "load_questionnaire",
    "long_run_equity_share",
]

PREFERENCES_DIR = Path(__file__).resolve().parent.parent / "risk_preferences"


def _load(document_id: str, *, allow_unvalidated: bool) -> dict[str, Any]:
    path = PREFERENCES_DIR / f"{document_id}.json"
    if not path.exists():
        available = sorted(p.stem for p in PREFERENCES_DIR.glob("*.json"))
        raise FileNotFoundError(
            f"Préférences « {document_id} » introuvables : choisissez parmi "
            f"{', '.join(available)}."
        )
    document: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    if not document.get("validated_by") and not allow_unvalidated:
        raise ValueError(
            f"« {document_id} » n'est pas validé (statut {document.get('status')}) : une "
            "valeur non validée ne doit pas atteindre un utilisateur. Faites relire ses "
            "valeurs et ses sources, puis renseignez validated_by."
        )
    return document


def indifference_risk_aversion(cut: float) -> float:
    """
    Aversion relative au risque γ d'un épargnant indifférent entre garder son
    revenu et une chance sur deux de le doubler ou de le réduire de ``cut``,
    en utilité CRRA : 0,5·u(2) + 0,5·u(1 − cut) = u(1). Au-dessus de γ, il
    refuse ; en dessous, il accepte.

    Raises:
        ValueError: ``cut`` hors de ]0, 1[.
    """
    if not 0 < cut < 1:
        raise ValueError(f"Réduction de revenu de {cut} : donnez une part entre 0 et 1.")

    def gap(gamma: float) -> float:
        if abs(gamma - 1.0) < 1e-12:
            return 0.5 * math.log(2.0) + 0.5 * math.log(1.0 - cut)
        value = 0.5 * 2.0 ** (1 - gamma) + 0.5 * (1.0 - cut) ** (1 - gamma) - 1.0
        return float(value / (1 - gamma))

    return float(brentq(gap, 1e-6, 200.0))


@dataclass(frozen=True)
class LotteryQuestionnaire:
    """Le questionnaire de loteries : questions enchaînées, classes et leur λ."""

    id: str
    question: str
    first_cut: str
    tree: Mapping[str, Mapping[str, str]]
    classes: Mapping[str, float]
    known_gaps: tuple[str, ...]

    def next_step(self, cut: str, accepts: bool) -> str:
        """Réduction de la question suivante, ou classe obtenue (``class_…``)."""
        return self.tree[cut]["yes" if accepts else "no"]

    def classify(self, answers: Sequence[bool]) -> str:
        """
        Classe obtenue par une suite de réponses (vrai : l'emploi est accepté).

        Raises:
            ValueError: trop ou trop peu de réponses pour conclure.
        """
        step = self.first_cut
        for k, accepts in enumerate(answers):
            if step.startswith("class_"):
                raise ValueError(
                    f"{len(answers)} réponses pour {k} questions : le questionnaire s'arrête "
                    "dès que la classe est connue."
                )
            step = self.next_step(step, accepts)
        if not step.startswith("class_"):
            raise ValueError(
                f"Questionnaire inachevé après {len(answers)} réponse(s) : répondez à la "
                f"question sur une réduction de {step}."
            )
        return step

    def risk_aversion(self, answers: Sequence[bool]) -> float:
        """λ₀ de la classe obtenue."""
        return self.classes[self.classify(answers)]

    def class_bounds(self) -> dict[str, tuple[float, float]]:
        """
        Intervalle théorique de γ de chaque classe, déduit des seuils
        d'indifférence des questions qui y mènent (0 et l'infini aux bords).
        """
        bounds: dict[str, tuple[float, float]] = {}

        def walk(step: str, low: float, high: float) -> None:
            if step.startswith("class_"):
                bounds[step] = (low, high)
                return
            threshold = indifference_risk_aversion(float(Fraction(step)))
            walk(self.next_step(step, True), low, min(high, threshold))
            walk(self.next_step(step, False), max(low, threshold), high)

        walk(self.first_cut, 0.0, math.inf)
        return bounds


def load_questionnaire(
    questionnaire_id: str = "lottery-bjks-1997", *, allow_unvalidated: bool = False
) -> LotteryQuestionnaire:
    """Charger le questionnaire de loteries (refusé s'il n'est pas validé)."""
    document = _load(questionnaire_id, allow_unvalidated=allow_unvalidated)
    return LotteryQuestionnaire(
        id=str(document["id"]), question=str(document["question"]),
        first_cut=str(document["first_cut"]), tree=document["tree"],
        classes={k: float(v["risk_aversion"]) for k, v in document["classes"].items()},
        known_gaps=tuple(document["known_gaps"]),
    )


@dataclass(frozen=True)
class RetirementGlidePath:
    """Parts minimales d'actifs à faible risque de la gestion pilotée, par profil."""

    id: str
    profiles: Mapping[str, Sequence[Mapping[str, float]]]
    profile_labels: Mapping[str, str]
    low_risk_placements: frozenset[str]
    known_gaps: tuple[str, ...]
    classified_placements: frozenset[str] = frozenset()

    def minimum_low_risk_share(self, profile: str, years_before: float) -> float:
        """
        Part minimale d'actifs à faible risque à ``years_before`` années de la
        retraite : palier dont ``years_before_from`` est le plus grand seuil
        strictement inférieur (ou 0 à la retraite).

        Raises:
            ValueError: profil inconnu, ou nombre d'années négatif.
        """
        if profile not in self.profiles:
            raise ValueError(
                f"Profil « {profile} » inconnu : choisissez parmi {', '.join(self.profiles)}."
            )
        if years_before < 0:
            raise ValueError(
                f"{years_before} années avant la retraite : donnez un nombre positif ou nul."
            )
        steps = sorted(self.profiles[profile], key=lambda s: -float(s["years_before_from"]))
        for step in steps:
            if years_before > float(step["years_before_from"]):
                return float(step["share"])
        return float(steps[-1]["share"])


def load_glide_path(
    glide_path_id: str = "per-gestion-pilotee-2019", *, allow_unvalidated: bool = False
) -> RetirementGlidePath:
    """Charger la gestion pilotée de référence (refusée si elle n'est pas validée)."""
    document = _load(glide_path_id, allow_unvalidated=allow_unvalidated)
    profiles = document["profiles"]
    return RetirementGlidePath(
        id=str(document["id"]),
        profiles={k: v["minimum_low_risk_share"] for k, v in profiles.items()},
        profile_labels={k: str(v["label"]) for k, v in profiles.items()},
        low_risk_placements=frozenset(
            pid for pid, entry in document["low_risk_placements"].items() if entry["low_risk"]
        ),
        known_gaps=tuple(document["known_gaps"]),
        classified_placements=frozenset(document["low_risk_placements"]),
    )


def long_run_equity_share(
    risk_aversion: float, *, expected_return: float, volatility: float, risk_free_rate: float
) -> float:
    """
    Part d'actions qui découle de λ face à un actif sans risque (Merton) :
    (μ − r) / (λ σ²), bornée à [0, 1]. Repère de lecture du λ, pas une
    répartition calculée par l'optimiseur.

    Raises:
        ValueError: λ ou volatilité non strictement positifs.
    """
    if risk_aversion <= 0 or volatility <= 0:
        raise ValueError(
            f"λ = {risk_aversion}, volatilité = {volatility} : donnez des valeurs strictement "
            "positives."
        )
    share = (expected_return - risk_free_rate) / (risk_aversion * volatility ** 2)
    return float(min(max(share, 0.0), 1.0))
