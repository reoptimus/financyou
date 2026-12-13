"""
Âge de décès suggéré, à partir de la table de mortalité de l'Insee (ADR 0007).

La projection jusqu'au décès demande un âge de fin. L'utilisateur le saisit ;
l'application lui suggère l'âge auquel il lui reste
:data:`SUGGESTED_SURVIVAL_PROBABILITY` chance(s) d'être encore en vie, lu dans
la table de mortalité triennale 2023-2025 de l'Insee (France, ensemble des
CSP). C'est une suggestion : rien n'est rempli à la place de l'utilisateur.

Choix de seb (2026-12-09) : âge saisi avec cette suggestion ; un âge de décès
tiré au hasard par scénario viendra en mode expert.

Choix de seb (2026-12-13) : d'abord une analyse, sans changer le plan.
:func:`death_age_outlook` donne la loi de l'âge de décès, d'une personne ou du
dernier survivant d'un couple, pour dire en mode expert combien de fois la vie
dure plus longtemps que l'âge de fin choisi. Le tirage par scénario suivra.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np

from investment_calculator.modules.agent_profiles import AgentData, load_agent_data

logger = logging.getLogger(__name__)

__all__ = [
    "COUPLE_GAP",
    "KNOWN_GAPS",
    "DeathAgeOutlook",
    "SEXES",
    "SUGGESTED_SURVIVAL_PROBABILITY",
    "death_age_outlook",
    "survival_curve",
    "suggested_death_age",
]

SUGGESTED_SURVIVAL_PROBABILITY = 0.25
"""Une chance sur quatre d'être encore en vie à l'âge suggéré : la projection
prévoit alors plus long que l'espérance de vie, sans viser l'extrême."""

SEXES = {"F": "f", "M": "m", None: "all"}
"""Colonne de la table selon le sexe : ``None`` pour l'ensemble."""

KNOWN_GAPS = [
    "Mortalité de la période 2023-2025 (table du moment) : les progrès futurs de "
    "l'espérance de vie ne sont pas projetés, ce qui rajeunit l'âge suggéré.",
    "Table de l'ensemble des CSP : l'écart d'espérance de vie selon la catégorie "
    "sociale (jusqu'à six ans à 35 ans entre cadres et ouvriers) n'est pas appliqué.",
    "La table s'arrête à 104 ans : au-delà, aucun âge n'est suggéré.",
]

COUPLE_GAP = (
    "Couple : deux personnes du même âge, de durées de vie indépendantes, lues dans la "
    "table de l'ensemble de la population. Le sexe et l'âge du conjoint ne sont pas "
    "demandés : un écart d'âge ou une femme plus jeune allongerait la durée du dernier "
    "survivant."
)


@dataclass(frozen=True)
class DeathAgeOutlook:
    """
    Loi de l'âge de décès, d'une personne ou du dernier survivant d'un couple.

    Attributes:
        ages: âges, de l'âge actuel à la fin de la table.
        alive: probabilité qu'au moins une des personnes soit en vie à chaque âge.
        couple: dernier survivant d'un couple, ou une seule personne.
    """

    ages: np.ndarray
    alive: np.ndarray
    couple: bool

    def alive_at(self, age: int) -> float | None:
        """Probabilité d'être (au moins un) encore en vie à ``age`` ; ``None`` hors table."""
        index = int(age) - int(self.ages[0])
        if not 0 <= index < self.ages.size:
            return None
        return float(self.alive[index])

    def age_with(self, probability: float) -> int | None:
        """
        Premier âge où la probabilité d'être (au moins un) en vie tombe à
        ``probability`` ou moins ; ``None`` si la table s'arrête avant.
        """
        below = np.flatnonzero(self.alive <= probability)
        return None if below.size == 0 else int(self.ages[below[0]])


def death_age_outlook(age: int, *, couple: bool, sex: str | None = None,
                      data: AgentData | None = None) -> DeathAgeOutlook:
    """
    Loi de l'âge de décès depuis ``age`` (table de mortalité de l'Insee).

    Pour un couple, c'est l'âge du décès du dernier survivant, les deux étant
    supposés du même âge, de durées de vie indépendantes et lus dans la même
    table (:data:`COUPLE_GAP`) : la probabilité qu'au moins un soit en vie vaut
    ``1 − (1 − S)²``, ``S`` étant la survie d'une personne.

    Raises:
        ValueError: voir :func:`survival_curve`.
    """
    alive = survival_curve(age, sex, data)
    if couple:
        alive = 1.0 - (1.0 - alive) ** 2
    ages = np.arange(age, age + alive.size)
    return DeathAgeOutlook(ages=ages, alive=alive, couple=couple)


def survival_curve(age: int, sex: str | None = None,
                   data: AgentData | None = None) -> np.ndarray:
    """
    Probabilité d'être en vie à chaque âge de ``age`` à 104 ans, sachant
    qu'on est en vie à ``age`` (survivants de la table rapportés à ceux de
    ``age``).

    Raises:
        ValueError: sexe inconnu, ou âge hors de la table.
    """
    if sex not in SEXES:
        raise ValueError(f"sex={sex!r} : choisissez 'F', 'M' ou None (ensemble).")
    data = data or load_agent_data()
    table = data.mortality.set_index("age")
    survivors = table[f"survivors_{SEXES[sex]}"].to_numpy(dtype=float)
    last_age = int(table.index.max())
    if not 0 <= age <= last_age:
        raise ValueError(
            f"Âge {age} hors de la table de mortalité (0 à {last_age} ans) : "
            "saisissez un âge compris dans cet intervalle."
        )
    curve: np.ndarray = survivors[age:] / survivors[age]
    return curve


def suggested_death_age(
    age: int, sex: str | None = None, *,
    probability: float = SUGGESTED_SURVIVAL_PROBABILITY,
    data: AgentData | None = None,
) -> int | None:
    """
    Premier âge auquel la probabilité d'être encore en vie, depuis ``age``,
    tombe à ``probability`` ou moins. ``None`` si la table s'arrête avant.

    Raises:
        ValueError: ``probability`` hors de ]0, 1[, ou voir :func:`survival_curve`.
    """
    if not 0 < probability < 1:
        raise ValueError(
            f"Probabilité {probability} : donnez une probabilité strictement entre 0 et 1."
        )
    curve = survival_curve(age, sex, data)
    below = np.flatnonzero(curve <= probability)
    if below.size == 0:
        logger.info("Âge %d : plus de %.0f %% de survie à la fin de la table", age,
                    100 * probability)
        return None
    return age + int(below[0])
