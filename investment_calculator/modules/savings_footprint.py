"""
Émissions financées par l'épargne, par émetteur (ADR 0018).

Un placement finance un ou plusieurs émetteurs : États, entreprises, immeubles.
Chaque euro placé reçoit les émissions de son émetteur. Les groupes d'émetteurs
restent séparés, sans total : les émissions d'un pays contiennent déjà celles de
ses entreprises. Rien ici ne s'ajoute à l'empreinte du foyer (ADR 0011).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from investment_calculator.financed_emissions import FinancedEmissions

__all__ = ["IssuerShare", "SavingsFootprint", "savings_footprint"]

EUROS_PER_FACTOR = 1000  # les facteurs sont donnés pour 1 000 € placés


@dataclass(frozen=True)
class IssuerShare:
    """
    Ce qu'un placement finance chez un émetteur.

    ``with_scope3_kg`` vaut ``None`` quand la source ne le publie pas ou qu'il
    n'a pas de sens ; ``scope3_status`` dit lequel des deux.
    """

    placement: str
    issuer: str
    group: str
    euros: float
    direct_kg: float
    with_scope3_kg: float | None
    scope3_status: str


@dataclass(frozen=True)
class SavingsFootprint:
    """Émissions financées en une année, et euros sans facteur par placement."""

    shares: tuple[IssuerShare, ...]
    uncounted: dict[str, float]

    @property
    def groups(self) -> list[str]:
        """Groupes d'émetteurs financés, du plus gros montant placé au plus petit."""
        euros: dict[str, float] = {}
        for share in self.shares:
            euros[share.group] = euros.get(share.group, 0.0) + share.euros
        return sorted(euros, key=lambda g: -euros[g])

    def group(self, name: str) -> tuple[IssuerShare, ...]:
        """Lignes d'un groupe, les seules qui se somment entre elles."""
        return tuple(s for s in self.shares if s.group == name)


def savings_footprint(
    amounts: Mapping[str, float], emissions: FinancedEmissions
) -> SavingsFootprint:
    """
    Émissions financées par des montants placés, en kg de CO2e par an.

    Args:
        amounts: euros placés aujourd'hui, par placement du catalogue.
        emissions: émissions des émetteurs et composition des placements.

    Raises:
        ValueError: montant négatif.
    """
    placements = emissions.document["placements"]
    issuers = emissions.document["issuers"]
    shares: list[IssuerShare] = []
    uncounted: dict[str, float] = {}
    for placement, euros in amounts.items():
        if euros < 0:
            raise ValueError(
                f"Montant négatif pour {placement} ({euros:.2f} €) : un placement ne peut "
                "financer des émissions négatives. Vérifiez les montants du plan."
            )
        if euros == 0:
            continue
        if placement not in placements:
            uncounted[placement] = euros
            continue
        mix = placements[placement]
        if mix["uncounted_share"]:
            uncounted[placement] = euros * mix["uncounted_share"]
        for name, weight in mix["issuers"].items():
            issuer = issuers[name]
            placed = euros * weight
            total = issuer["with_scope3_kg_per_1000_eur"]
            shares.append(IssuerShare(
                placement=placement, issuer=name, group=issuer["group"], euros=placed,
                direct_kg=placed / EUROS_PER_FACTOR * issuer["direct_kg_per_1000_eur"],
                with_scope3_kg=None if total is None else placed / EUROS_PER_FACTOR * total,
                scope3_status=issuer["scope3_status"],
            ))
    return SavingsFootprint(shares=tuple(shares), uncounted=uncounted)
