"""
Décès d'un foyer retraité et ce que ses enfants reçoivent : première étape
de l'enchaînement des générations (lacunes T1, T4 et T16 du squelette
« transmission »).

Un foyer retraité tiré par :mod:`agent_retiree` a une trajectoire de
patrimoine net, année par année, calculée par l'appelant. Ce module :

1. tire l'âge au décès de chaque adulte, dans la table de mortalité de son
   sexe et de son ancienne CSP (:func:`agent_profiles.csp_survival`) ;
2. ouvre une succession à chaque décès qui transmet quelque chose aux
   enfants, et en calcule les droits par enfant avec les règles validées du
   régime fiscal (:func:`estate_tax.inheritance_by_child`).

Pour un couple, ce qui se passe au premier décès dépend du régime
matrimonial et de l'option du conjoint survivant : c'est un choix de
modélisation que l'appelant fait explicitement (``first_death_rule``), sans
valeur par défaut (T16). Cas central choisi par seb le 2026-12-13 :
``"spouse_takes_all"`` ; ``"half_to_children"`` sert de robustesse.

- ``"spouse_takes_all"`` : le survivant reçoit tout, exonéré ; une seule
  succession au second décès, un abattement par enfant ;
- ``"half_to_children"`` : la moitié du patrimoine commun passe aux enfants
  au premier décès (abattement du premier parent), le survivant garde
  l'autre moitié, transmise au second décès (abattement du second parent).

Le nombre d'enfants est une donnée de l'appelant, sans valeur par défaut :
aucune source par CSP n'est encore chargée (voir :data:`KNOWN_GAPS`).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from investment_calculator.modules import agent_profiles as ap
from investment_calculator.modules.estate_tax import (
    KNOWN_GAPS as ESTATE_GAPS,
)
from investment_calculator.modules.estate_tax import (
    Inheritance,
    InheritanceRules,
    inheritance_by_child,
)

logger = logging.getLogger(__name__)

__all__ = ["FIRST_DEATH_RULES", "KNOWN_GAPS", "EstateTransfer", "death_ages", "draw_death_age",
           "estate_transfers"]

FIRST_DEATH_RULES = ("spouse_takes_all", "half_to_children")

LAST_AGE = 105
"""Âge attribué à qui survit au-delà de la table (elle s'arrête à 104 ans)."""

KNOWN_GAPS = [
    *(gap for gap in ESTATE_GAPS if not gap.startswith("Un seul parent")),
    "Âge au décès : quotients 2023-2025 de l'ancienne CSP (voir agent_profiles.KNOWN_GAPS), "
    "fixes dans le temps (pas de gains d'espérance de vie futurs) ; sexe inconnu : moyenne "
    "des quotients femmes et hommes ; survivants à 104 ans décédés à 105 ans.",
    "Couple : les deux conjoints ont l'âge de la personne de référence ; leurs décès sont "
    "indépendants.",
    "Succession ouverte au début de l'année du décès, sur le patrimoine net de ce moment ; "
    "un patrimoine net négatif ne transmet rien (aucune dette reprise par les enfants).",
    "Tout le patrimoine net entre dans la succession : ni assurance-vie hors succession, ni "
    "abattement de la résidence principale (CGI 764 bis), faute de composition du "
    "patrimoine par CSP chargée.",
    "Après un premier décès en « half_to_children », le patrimoine du survivant suit la "
    "trajectoire du couple divisée par deux : le budget n'est pas recalculé (pension de "
    "réversion, perte d'une pension, dépenses d'une personne seule).",
    "Seuils et barème appliqués aux montants en euros constants, comme si la loi suivait "
    "les prix (convention de transmission.py).",
    "Nombre d'enfants fourni par l'appelant, le même pour les deux parents ; ni petits-enfants, "
    "ni donation, ni testament.",
]


@dataclass(frozen=True)
class EstateTransfer:
    """Une succession ouverte au décès d'un parent."""

    year: int
    """Année de la projection (0 = aujourd'hui)."""
    deceased_age: int
    estate: float
    """Patrimoine transmis aux enfants, avant droits."""
    inheritance: Inheritance

    @property
    def duties(self) -> float:
        return self.inheritance.total_taxes

    @property
    def net(self) -> float:
        return self.inheritance.total_net


@lru_cache(maxsize=32)
def _quotients(former_csp: str, sex: str) -> np.ndarray:
    if sex == "?":
        mean: np.ndarray = 0.5 * (ap.csp_survival(former_csp, "F")
                                  + ap.csp_survival(former_csp, "M"))
        return mean
    return ap.csp_survival(former_csp, sex)


def draw_death_age(former_csp: str, sex: str, age: int, rng: np.random.Generator) -> int:
    """
    Âge au décès d'une personne vivante à ``age`` ans, tiré année par année
    dans les quotients de mortalité de son ancienne CSP et de son sexe
    (``"F"``, ``"M"`` ou ``"?"`` si inconnu).
    """
    q = _quotients(former_csp, sex)
    if not 0 <= age < len(q):
        raise ValueError(f"Âge {age} hors de la table de mortalité (0 à {len(q) - 1} ans).")
    deaths = rng.random(len(q) - age) < q[age:]
    hit = np.flatnonzero(deaths)
    return int(age + hit[0]) if hit.size else LAST_AGE


def death_ages(former_csp: str, sexes: Sequence[str], age: int,
               rng: np.random.Generator) -> tuple[int, ...]:
    """Âge au décès de chaque adulte du foyer, tous supposés avoir ``age`` ans."""
    return tuple(draw_death_age(former_csp, sex, age, rng) for sex in sexes)


def _transfer(year: int, deceased_age: int, estate: float, children: int,
              rules: InheritanceRules) -> EstateTransfer:
    estate = max(estate, 0.0)
    return EstateTransfer(year=year, deceased_age=deceased_age, estate=estate,
                          inheritance=inheritance_by_child(estate=estate, children=children,
                                                           rules=rules))


def estate_transfers(wealth: Sequence[float], ages_at_death: Sequence[int], age: int, *,
                     children: int, rules: InheritanceRules,
                     first_death_rule: str | None = None) -> list[EstateTransfer]:
    """
    Successions ouvertes aux décès des adultes du foyer.

    Args:
        wealth: patrimoine net du foyer au début de chaque année, de l'année 0
            (âge ``age``) jusqu'au dernier décès au moins.
        ages_at_death: âge au décès de chaque adulte (:func:`death_ages`).
        age: âge des adultes l'année 0.
        children: enfants héritiers, à parts égales.
        rules: règles validées du régime (:func:`estate_tax.load_inheritance_rules`).
        first_death_rule: pour un couple, ``"spouse_takes_all"`` ou
            ``"half_to_children"`` (voir le module) ; ignoré pour une personne seule.

    Raises:
        ValueError: règle absente ou inconnue pour un couple, trajectoire trop
            courte, plus de deux adultes.
        NotImplementedError: ``spouse_takes_all`` avec un régime où le conjoint
            n'est pas exonéré.
    """
    if not 1 <= len(ages_at_death) <= 2:
        raise ValueError(f"{len(ages_at_death)} adulte(s) : un foyer en compte un ou deux.")
    deaths = sorted(ages_at_death)
    last_year = deaths[-1] - age
    if min(deaths) < age:
        raise ValueError(f"Décès à {min(deaths)} ans avant l'âge actuel {age} ans.")
    if len(wealth) <= last_year:
        raise ValueError(
            f"Trajectoire de patrimoine de {len(wealth)} années, il en faut {last_year + 1} "
            f"(dernier décès à {deaths[-1]} ans) : prolongez la projection jusqu'à "
            f"{LAST_AGE} ans."
        )
    if len(deaths) == 1:
        return [_transfer(last_year, deaths[0], wealth[last_year], children, rules)]

    if first_death_rule not in FIRST_DEATH_RULES:
        raise ValueError(
            f"Règle du premier décès {first_death_rule!r} : pour un couple, choisissez "
            f"parmi {FIRST_DEATH_RULES} (régime matrimonial et option du survivant, T16)."
        )
    first_year = deaths[0] - age
    if first_death_rule == "spouse_takes_all":
        if not rules.spouse_exempt:
            raise NotImplementedError(
                f"Le régime {rules.regime_id} n'exonère pas le conjoint survivant : les "
                "droits du conjoint ne sont pas modélisés. Utilisez « half_to_children »."
            )
        return [_transfer(last_year, deaths[1], wealth[last_year], children, rules)]
    return [
        _transfer(first_year, deaths[0], 0.5 * wealth[first_year], children, rules),
        _transfer(last_year, deaths[1], 0.5 * wealth[last_year], children, rules),
    ]
