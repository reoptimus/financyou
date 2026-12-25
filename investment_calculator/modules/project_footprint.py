"""
Effet carbone des projets datés du foyer, et coût par tonne évitée.

Un projet modifie la situation du foyer à partir de son année de début
(:class:`HeatingChange`, :class:`CarPurchase`) ou ajoute des émissions une seule
année (:class:`Trip`). L'effet d'un projet est l'écart avec la situation
actuelle, projet pris seul. La trajectoire, elle, applique tous les projets
ensemble : sa différence avec la somme des effets seuls vient de leurs
interactions (deux changements successifs du même chauffage, par exemple).

La fabrication d'une voiture neuve compte l'année de l'achat (ADR 0011).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

import numpy as np

from investment_calculator.carbon_factors import CarbonFactors
from investment_calculator.modules.household_footprint import (
    Car,
    HomeEnergy,
    Household,
    car_manufacturing_kg,
    flight_kg,
    household_footprint,
)

__all__ = [
    "AbatementCost",
    "CarPurchase",
    "HeatingChange",
    "Trip",
    "abatement_cost",
    "footprint_path",
    "project_effect",
]

KG_PER_TONNE = 1000


@dataclass(frozen=True)
class HeatingChange:
    """Travaux : le logement prend la situation ``new_home`` dès ``start_year``."""

    name: str
    start_year: int
    new_home: HomeEnergy


@dataclass(frozen=True)
class CarPurchase:
    """
    Achat d'une voiture.

    ``replaces`` est la position, dans ``Household.cars``, de la voiture
    remplacée ; ``None`` ajoute une voiture. ``is_new`` compte sa fabrication.
    """

    name: str
    start_year: int
    car: Car
    replaces: int | None
    is_new: bool


@dataclass(frozen=True)
class Trip:
    """Voyage ponctuel : heures de vol, toutes personnes et aller-retour compris."""

    name: str
    start_year: int
    short_haul_hours: float = 0.0
    long_haul_hours: float = 0.0

    def __post_init__(self) -> None:
        for hours in (self.short_haul_hours, self.long_haul_hours):
            if not np.isfinite(hours) or hours < 0:
                raise ValueError(
                    f"{self.name} : {hours} heure(s) de vol. Saisissez un nombre positif ou nul."
                )


Project = HeatingChange | CarPurchase | Trip


def _apply(household: Household, project: Project) -> Household:
    """Situation du foyer une fois le projet réalisé."""
    if isinstance(project, HeatingChange):
        return replace(household, home=project.new_home)
    if isinstance(project, CarPurchase):
        cars = list(household.cars)
        if project.replaces is None:
            cars.append(project.car)
        elif 0 <= project.replaces < len(cars):
            cars[project.replaces] = project.car
        else:
            raise ValueError(
                f"{project.name} remplace la voiture n° {project.replaces + 1}, mais le foyer "
                f"en compte {len(cars)}. Choisissez une voiture existante ou un ajout."
            )
        return replace(household, cars=tuple(cars))
    return household


def _one_off_kg(project: Project, factors: CarbonFactors) -> float:
    """Émissions comptées la seule année de début."""
    if isinstance(project, Trip):
        return flight_kg(project.short_haul_hours, project.long_haul_hours, factors)
    if isinstance(project, CarPurchase) and project.is_new:
        return car_manufacturing_kg(project.car, factors)
    return 0.0


def footprint_path(
    household: Household,
    projects: Sequence[Project],
    n_years: int,
    factors: CarbonFactors,
) -> np.ndarray:
    """
    Empreinte annuelle du foyer en kg, projets compris, sur ``n_years`` années.

    L'année 0 est l'année en cours. Un projet s'applique dès son année de début
    et jusqu'à la fin ; un projet au-delà de l'horizon n'a pas d'effet.

    Raises:
        ValueError: horizon nul, année de début négative, voiture inexistante.
    """
    if n_years < 1:
        raise ValueError(f"Projection sur {n_years} an(s) : demandez au moins une année.")
    late = [p.name for p in projects if p.start_year < 0]
    if late:
        raise ValueError(f"Année de début négative pour {late} : 0 désigne cette année.")
    path = np.empty(n_years)
    path[:] = household_footprint(household, factors).total
    current = household
    for project in sorted(projects, key=lambda p: p.start_year):
        current = _apply(current, project)
        if project.start_year < n_years:
            path[project.start_year:] = household_footprint(current, factors).total
    for project in projects:
        if project.start_year < n_years:
            path[project.start_year] += _one_off_kg(project, factors)
    return path


def project_effect(
    household: Household, project: Project, n_years: int, factors: CarbonFactors
) -> np.ndarray:
    """Écart annuel en kg dû à ce projet seul ; négatif s'il réduit l'empreinte."""
    with_project = footprint_path(household, [project], n_years, factors)
    effect: np.ndarray = with_project - footprint_path(household, [], n_years, factors)
    return effect


@dataclass(frozen=True)
class AbatementCost:
    """
    Coût par tonne évitée ; ``euros_per_tonne`` est ``None`` quand il n'a pas de
    sens, et ``reason`` dit alors pourquoi.
    """

    avoided_tonnes: float
    net_cost: float | None
    euros_per_tonne: float | None
    reason: str | None


def abatement_cost(
    household: Household,
    project: Project,
    factors: CarbonFactors,
    *,
    cost: float,
    annual_saving: float,
    lifetime_years: int,
) -> AbatementCost:
    """
    Coût net par tonne évitée sur la durée de vie, en euros d'aujourd'hui.

    Le coût net est le coût des travaux moins les économies annuelles saisies,
    sans actualisation. Un résultat négatif signale un projet qui fait gagner de
    l'argent et du carbone. Seuls des travaux d'énergie s'y prêtent : pour une
    voiture, le coût de la solution de rechange n'est pas saisi.

    Raises:
        ValueError: durée de vie nulle.
    """
    if lifetime_years < 1:
        raise ValueError(
            f"Durée de vie de {lifetime_years} an(s) : saisissez au moins une année."
        )
    # Le projet démarre l'année 0 : la date ne change pas les tonnes évitées.
    effect = project_effect(household, replace(project, start_year=0), lifetime_years, factors)
    avoided = -float(effect.sum()) / KG_PER_TONNE
    if not isinstance(project, HeatingChange):
        return AbatementCost(
            avoided, None, None,
            "Le coût de la solution de rechange n'est pas connu : comparer le prix total "
            "aux tonnes évitées serait trompeur.",
        )
    net_cost = cost - annual_saving * lifetime_years
    if avoided <= 0:
        return AbatementCost(avoided, net_cost, None, "Ce projet n'évite aucune émission.")
    return AbatementCost(avoided, net_cost, net_cost / avoided, None)
