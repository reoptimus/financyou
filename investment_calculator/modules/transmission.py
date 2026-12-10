"""
Ce que chaque enfant reçoit au décès, scénario par scénario (ADR 0007).

Au dernier âge de la projection, le patrimoine se partage en deux :

- l'assurance-vie, transmise hors succession. Sa valeur se répartit entre
  primes versées avant et après l'âge limite du régime (70 ans en France), au
  prorata des primes nettes de chaque période (:func:`split_life_insurance`) ;
- le reste, qui forme la succession, à sa valeur avant impôt de sortie :
  au décès, aucun impôt sur le revenu n'est dû sur les plus-values latentes.

Les droits se calculent en euros d'aujourd'hui (chaque scénario divisé par
son indice des prix), comme si les seuils suivaient les prix : c'est la
convention de l'impôt sur le revenu dans l'application (ADR 0005).

Pour un couple, chaque parent transmet la moitié du patrimoine : les droits
se calculent sur chaque moitié, avec les abattements de chaque parent.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np

from investment_calculator.modules.estate_tax import (
    KNOWN_GAPS as ESTATE_GAPS,
)
from investment_calculator.modules.estate_tax import (
    InheritanceRules,
    inheritance_by_child,
)

logger = logging.getLogger(__name__)

__all__ = ["KNOWN_GAPS", "LIFE_INSURANCE_WRAPPER", "Transmission", "split_life_insurance",
           "transmission"]

LIFE_INSURANCE_WRAPPER = "assurance_vie"
"""Enveloppe transmise hors succession (régime de l'assurance-vie au décès)."""

KNOWN_GAPS = [
    *ESTATE_GAPS,
    "Résidence principale et biens loués ne sont pas comptés dans la succession : seuls "
    "les placements le sont.",
    "Plan d'épargne retraite compté dans la succession : un PER assurantiel suit en "
    "réalité les règles de l'assurance-vie au décès.",
    "Prélèvements sociaux dus au décès (unités de compte de l'assurance-vie, PEA, PER) "
    "non comptés.",
    "Couple : le patrimoine est supposé commun pour moitié à chaque parent, les deux "
    "parents décédés à l'âge de fin de projection et les enfants héritiers directs à chaque "
    "décès (deux abattements par enfant) ; l'usufruit ou la donation au dernier vivant ne "
    "sont pas modélisés.",
    "Valeur de l'assurance-vie répartie entre primes d'avant et d'après 70 ans au prorata "
    "des primes nettes ; l'épargne existante saisie est supposée versée aujourd'hui.",
]


@dataclass(frozen=True)
class Transmission:
    """Montants par enfant et par scénario, en euros d'aujourd'hui."""

    children: int
    parents: int
    gross_per_child: np.ndarray
    taxes_per_child: np.ndarray
    life_insurance_per_child: np.ndarray
    known_gaps: tuple[str, ...]

    @property
    def net_per_child(self) -> np.ndarray:
        return np.asarray(self.gross_per_child - self.taxes_per_child, dtype=float)


def split_life_insurance(
    value: np.ndarray, premiums_by_year: np.ndarray, first_late_year: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Partager la valeur d'une assurance-vie entre primes d'avant et d'après
    ``first_late_year`` (année des 70 ans), au prorata des primes nettes.

    Returns:
        ``(capital des primes d'avant, primes d'après, produits des primes
        d'après)``, chacun par scénario. Sans prime nette positive, tout
        compte comme versé avant.
    """
    first = max(first_late_year, 0)
    early = np.clip(premiums_by_year[:, :first].sum(axis=1), 0.0, None)
    late = np.clip(premiums_by_year[:, first:].sum(axis=1), 0.0, None)
    total = early + late
    late_share = np.divide(late, total, out=np.zeros_like(total), where=total > 0)
    late_value = value * late_share
    late_gains = np.clip(late_value - late, 0.0, None)
    late_premiums = late_value - late_gains
    return value - late_value, late_premiums, late_gains


def transmission(
    *,
    terminal_value: Mapping[str, np.ndarray],
    exit_tax: Mapping[str, np.ndarray],
    net_terminal: np.ndarray,
    premiums_by_year: Mapping[str, np.ndarray],
    existing_premiums: Mapping[str, float],
    price_index: np.ndarray,
    age: int,
    children: int,
    rules: InheritanceRules,
    parents: int = 1,
) -> Transmission:
    """
    Transmission au dernier âge de la projection, scénario par scénario.

    Args:
        terminal_value, exit_tax, net_terminal, premiums_by_year: sorties du
            plan par tranches (:func:`tranche_plan.plan_tranches`).
        existing_premiums: versements de l'épargne existante par enveloppe,
            comptés à l'année 0.
        price_index: indice des prix cumulé de chaque scénario à l'horizon.
        age: âge aujourd'hui.
        children: nombre d'enfants héritiers.
        rules: :func:`estate_tax.load_inheritance_rules`.
        parents: 2 pour un couple (une succession par moitié), 1 sinon.

    Raises:
        ValueError: ``parents`` hors de 1 ou 2, ou aucun enfant.
    """
    if parents not in (1, 2) or children < 1:
        raise ValueError(f"{parents} parent(s) et {children} enfant(s) : la transmission se "
                         "calcule pour 1 ou 2 parents et au moins un enfant.")
    # Chaque parent transmet sa moitié : on divise l'indice, ce qui divise tous
    # les montants, puis on multiplie le résultat par enfant.
    index = np.asarray(price_index, dtype=float) * parents
    life = np.asarray(terminal_value.get(LIFE_INSURANCE_WRAPPER, np.zeros_like(index)))
    # Succession : tout le reste, avant impôt de sortie (plus-values purgées au décès).
    estate = net_terminal + sum(exit_tax.values(), np.zeros_like(index)) - life
    premiums = premiums_by_year.get(LIFE_INSURANCE_WRAPPER)
    if premiums is None:
        premiums = np.zeros((index.size, 1))
    premiums = premiums.copy()
    premiums[:, 0] += existing_premiums.get(LIFE_INSURANCE_WRAPPER, 0.0)
    early, late_premiums, late_gains = split_life_insurance(
        life, premiums, rules.life_insurance_age_limit - age,
    )
    gross = np.empty(index.size)
    taxes = np.empty(index.size)
    insurance = np.empty(index.size)
    for k in range(index.size):
        result = inheritance_by_child(
            estate=max(float(estate[k] / index[k]), 0.0), children=children, rules=rules,
            life_insurance_before_limit=float(early[k] / index[k]),
            life_insurance_after_limit_premiums=float(late_premiums[k] / index[k]),
            life_insurance_after_limit_gains=float(late_gains[k] / index[k]),
        )
        gross[k] = result.per_child.gross
        taxes[k] = result.per_child.taxes
        insurance[k] = result.per_child.life_insurance
    gross, taxes, insurance = gross * parents, taxes * parents, insurance * parents
    logger.info("Transmission à %d enfant(s) : net médian %.0f € d'aujourd'hui par enfant",
                children, float(np.median(gross - taxes)))
    return Transmission(children=children, parents=parents, gross_per_child=gross,
                        taxes_per_child=taxes, life_insurance_per_child=insurance,
                        known_gaps=tuple(KNOWN_GAPS))
