"""
Émissions financées par l'épargne d'un foyer (ADR 0017).

Un compteur séparé de l'empreinte du foyer (ADR 0011, point 2) : rien ici ne
s'additionne à :mod:`household_footprint`. Le calcul est une multiplication, le
montant détenu par les tonnes par million d'euros de sa classe d'actifs. Une
classe sans valeur sourcée reste ``None`` et sort du total, qui dit sur quel
montant il porte.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from investment_calculator.financed_emissions import MEASURES, FinancedEmissions

__all__ = ["FinancedFootprint", "FinancedLine", "MeasuredTotal", "financed_footprint"]

EUROS_PER_MILLION = 1_000_000


@dataclass(frozen=True)
class FinancedLine:
    """Un avoir : tonnes par an pour chaque mesure, ``None`` si elle n'est pas sourcée."""

    label: str
    amount: float
    tonnes: dict[str, float | None]
    reference: str
    missing_reason: str | None


@dataclass(frozen=True)
class MeasuredTotal:
    """Total d'une mesure et montant sur lequel elle porte ; ``None`` si rien n'est mesuré."""

    tonnes: float | None
    covered: float


@dataclass(frozen=True)
class FinancedFootprint:
    """Émissions financées de tous les avoirs."""

    lines: list[FinancedLine]
    amount: float
    totals: dict[str, MeasuredTotal]


def financed_footprint(
    holdings: Sequence[tuple[str, str, float]], factors: FinancedEmissions
) -> FinancedFootprint:
    """
    Émissions financées par des avoirs ``(libellé, classe d'actifs, montant en euros)``.

    Raises:
        KeyError: classe d'actifs absente du jeu de données.
        ValueError: montant négatif.
    """
    lines = []
    for label, asset_class, amount in holdings:
        if amount < 0:
            raise ValueError(f"« {label} » a un montant négatif ({amount}) : corrigez-le.")
        row = factors.asset_class(asset_class)
        lines.append(FinancedLine(
            label=label, amount=amount, reference=row["reference"],
            missing_reason=row["missing_reason"],
            tonnes={m: None if row[m] is None else amount * row[m] / EUROS_PER_MILLION
                    for m in MEASURES},
        ))
    totals = {}
    for measure in MEASURES:
        known = [(line.amount, value) for line in lines
                 if (value := line.tonnes[measure]) is not None]
        totals[measure] = MeasuredTotal(
            tonnes=sum(value for _, value in known) if known else None,
            covered=sum(amount for amount, _ in known))
    return FinancedFootprint(lines, sum(line.amount for line in lines), totals)
