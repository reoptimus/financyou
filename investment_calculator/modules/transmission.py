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
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd

from investment_calculator.modules.estate_tax import (
    KNOWN_GAPS as ESTATE_GAPS,
)
from investment_calculator.modules.estate_tax import (
    DeathSocialContributions,
    InheritanceRules,
    inheritance_by_child,
)
from investment_calculator.placement_catalog import PlacementCatalog

logger = logging.getLogger(__name__)

__all__ = ["KNOWN_GAPS", "LIFE_INSURANCE_COMPARISON_GAPS", "LIFE_INSURANCE_WRAPPER",
           "Transmission", "life_insurance_weights", "split_life_insurance", "transmission"]

LIFE_INSURANCE_WRAPPER = "assurance_vie"
"""Enveloppe transmise hors succession (régime de l'assurance-vie au décès)."""

# Le partage d'un couple en deux successions est modélisé ici (``parents``).
KNOWN_GAPS = [
    *(gap for gap in ESTATE_GAPS if not gap.startswith("Un seul parent")),
    "Résidence principale et biens loués ne sont pas comptés dans la succession : seuls "
    "les placements le sont.",
    "Plan d'épargne retraite compté dans la succession : un PER assurantiel suit en "
    "réalité les règles de l'assurance-vie au décès.",
    "Couple : le patrimoine est supposé commun pour moitié à chaque parent, les deux "
    "parents décédés à l'âge de fin de projection et les enfants héritiers directs à chaque "
    "décès (deux abattements par enfant) ; l'usufruit ou la donation au dernier vivant ne "
    "sont pas modélisés.",
    "Valeur de l'assurance-vie répartie entre primes d'avant et d'après 70 ans au prorata "
    "des primes nettes ; l'épargne existante saisie est supposée versée aujourd'hui.",
]


# Support de l'assurance-vie qui remplace chaque classe d'actifs dans la
# comparaison « par l'assurance-vie » : même classe si le contrat la propose,
# sinon la plus proche. Hypothèse de modélisation, pas une règle fiscale.
LIFE_INSURANCE_SUBSTITUTES = {
    "equity_eu": ("equity",),
    "bond": ("euro_fund",),
    "money_market": ("euro_fund",),
    "real_estate": ("real_estate_fund",),
}

LIFE_INSURANCE_COMPARISON_GAPS = [
    "Comparaison : seules les sommes gardées jusqu'au bout passent par l'assurance-vie ; "
    "le reste du plan (sommes retirées pour les projets, surplus réinvestis, épargne "
    "existante) est inchangé, et la répartition n'est pas réoptimisée.",
    "Comparaison : chaque classe d'actifs est remplacée par le support du contrat de même "
    "classe ; à défaut, obligations et livret par le fonds en euros, immobilier par la "
    "SCPI en unités de compte, actions européennes par les actions.",
]


def life_insurance_weights(
    weights: pd.DataFrame, catalog: PlacementCatalog, available: Sequence[str],
) -> pd.DataFrame:
    """
    Les mêmes répartitions par durée, chaque placement remplacé par un support
    d'assurance-vie de la même classe d'actifs (ou de la plus proche, voir
    :data:`LIFE_INSURANCE_SUBSTITUTES`).

    Args:
        weights: poids par placement (lignes) et par durée (colonnes).
        catalog: catalogue des placements.
        available: placements que le calcul sait projeter (colonnes du GSE+).

    Raises:
        ValueError: une classe d'actifs sans support d'assurance-vie projetable ;
            le message la nomme.
    """
    by_class: dict[str, str] = {}
    for pid in available:
        placement = catalog.placement(pid)
        if placement["wrapper"] == LIFE_INSURANCE_WRAPPER:
            by_class.setdefault(str(placement["asset_class"]), pid)
    rows: dict[str, pd.Series] = {}
    for pid, row in weights.iterrows():
        asset = str(catalog.placement(str(pid))["asset_class"])
        target = by_class.get(asset)
        for substitute in LIFE_INSURANCE_SUBSTITUTES.get(asset, ()):
            target = target or by_class.get(substitute)
        if target is None:
            raise ValueError(f"Aucun support d'assurance-vie pour la classe « {asset} » "
                             f"({pid}) : ajoutez-en un au catalogue ou une équivalence à "
                             "LIFE_INSURANCE_SUBSTITUTES.")
        rows[target] = rows.get(target, pd.Series(0.0, index=weights.columns)) + row
    return pd.DataFrame(rows).T.reindex(columns=weights.columns).fillna(0.0)


SOCIAL_GAP = ("Prélèvements sociaux dus au décès (gains de l'assurance-vie et du PEA) non "
              "comptés : leur règle n'est pas encore validée dans le régime fiscal.")
SOCIAL_COUNTED = ("Prélèvements sociaux dus au décès comptés sur les gains de {wrappers}, "
                  "au taux de {rate} ; un PER suit en réalité ses propres règles.")


@dataclass(frozen=True)
class Transmission:
    """Montants par enfant et par scénario, en euros d'aujourd'hui."""

    children: int
    parents: int
    gross_per_child: np.ndarray
    taxes_per_child: np.ndarray
    life_insurance_per_child: np.ndarray
    social_contributions_per_child: np.ndarray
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
    terminal_basis: Mapping[str, np.ndarray] | None = None,
    social: DeathSocialContributions | None = None,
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
        terminal_basis: prix de revient de chaque enveloppe à l'horizon, requis
            avec ``social``.
        social: prélèvements sociaux dus au décès
            (:func:`estate_tax.load_death_social_contributions`) ; ``None`` les
            laisse de côté, et la lacune se déclare. Ceux de l'assurance-vie
            réduisent le capital versé ; les autres sont une dette de la
            succession.

    Raises:
        ValueError: ``parents`` hors de 1 ou 2, ou aucun enfant.
    """
    if social is not None and terminal_basis is None:
        raise ValueError("Prélèvements sociaux au décès sans prix de revient : donnez "
                         "terminal_basis (sortie du plan par tranches).")
    if parents not in (1, 2) or children < 1:
        raise ValueError(f"{parents} parent(s) et {children} enfant(s) : la transmission se "
                         "calcule pour 1 ou 2 parents et au moins un enfant.")
    # Chaque parent transmet sa moitié : on divise l'indice, ce qui divise tous
    # les montants, puis on multiplie le résultat par enfant.
    index = np.asarray(price_index, dtype=float) * parents
    life = np.asarray(terminal_value.get(LIFE_INSURANCE_WRAPPER, np.zeros_like(index)))
    # Succession : tout le reste, avant impôt de sortie (plus-values purgées au décès).
    estate = net_terminal + sum(exit_tax.values(), np.zeros_like(index)) - life
    levies = np.zeros_like(index)
    if social is not None and terminal_basis is not None:
        for wrapper, value in terminal_value.items():
            due = social.on_gains(wrapper, np.asarray(value), np.asarray(terminal_basis[wrapper]))
            levies = levies + due
            if wrapper == LIFE_INSURANCE_WRAPPER:
                life = life - due
            else:
                estate = estate - due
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
    gaps = [*KNOWN_GAPS, SOCIAL_GAP if social is None else SOCIAL_COUNTED.format(
        wrappers=", ".join(social.wrappers), rate=f"{social.rate * 100:.1f} %".replace(".", ","))]
    logger.info("Transmission à %d enfant(s) : net médian %.0f € d'aujourd'hui par enfant",
                children, float(np.median(gross - taxes)))
    return Transmission(children=children, parents=parents, gross_per_child=gross,
                        taxes_per_child=taxes, life_insurance_per_child=insurance,
                        social_contributions_per_child=levies / index * parents / children,
                        known_gaps=tuple(gaps))
