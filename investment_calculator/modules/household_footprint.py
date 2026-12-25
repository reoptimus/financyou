"""
Empreinte carbone annuelle du foyer : énergie du logement, voitures, avion,
transports, et postes moyens par personne.

Chaque poste multiplie une activité (kWh, km, heures de vol) par un facteur lu
dans :mod:`investment_calculator.carbon_factors`. Aucun facteur n'est écrit ici
(ADR 0011). Les résultats sont en kg de CO2 équivalent par an, pour le foyer
entier ; :func:`per_person` les rapporte à une personne.

Une activité non renseignée vaut ``None`` et prend une moyenne nationale : le
poste est alors listé dans ``estimated``, pour que l'écran le signale. Zéro est
une réponse, jamais une valeur par défaut.

La fabrication d'une voiture déjà possédée n'est pas comptée : elle l'est
l'année d'achat, dans :mod:`project_footprint`. Nos Gestes Climat l'étale sur la
durée de vie ; seul l'usage se compare donc.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields

import numpy as np

from investment_calculator.carbon_factors import CarbonFactors

__all__ = [
    "COMBUSTION",
    "ELECTRIC",
    "Car",
    "Footprint",
    "HomeEnergy",
    "Household",
    "Travel",
    "car_manufacturing_kg",
    "car_use_kg",
    "flight_kg",
    "home_energy_kg",
    "household_footprint",
    "per_person",
    "reference_path",
]

ELECTRIC = "electric"
COMBUSTION = ("petrol", "diesel")
KM_PER_CONSUMPTION_UNIT = 100  # les consommations sont aux 100 km


def _check_positive(owner: object, names: tuple[str, ...]) -> None:
    for name in names:
        value = getattr(owner, name)
        if value is not None and (not np.isfinite(value) or value < 0):
            raise ValueError(f"{name} = {value} : saisissez un nombre positif ou nul.")


@dataclass(frozen=True)
class HomeEnergy:
    """
    Énergie de la résidence principale.

    Attributes:
        energy: clé de ``energies`` (``gas``, ``heat_pump``…), pour le chauffage,
            l'eau chaude et la cuisson.
        surface_m2: surface habitable.
        annual_kwh: consommation facturée de cette énergie, hors autres usages de
            l'électricité ; ``None`` si inconnue.
        dpe: classe du diagnostic, utilisée si ``annual_kwh`` est inconnue.
        other_electricity_kwh: électricité des autres usages ; ``None`` : moyenne.
    """

    energy: str
    surface_m2: float
    annual_kwh: float | None = None
    dpe: str | None = None
    other_electricity_kwh: float | None = None

    def __post_init__(self) -> None:
        _check_positive(self, ("surface_m2", "annual_kwh", "other_electricity_kwh"))
        if self.surface_m2 == 0:
            raise ValueError("surface_m2 = 0 : saisissez la surface du logement en m².")


@dataclass(frozen=True)
class Car:
    """Une voiture : ``power`` vaut petrol, diesel ou electric."""

    power: str
    size: str
    annual_km: float
    consumption_per_100km: float | None = None

    def __post_init__(self) -> None:
        _check_positive(self, ("annual_km", "consumption_per_100km"))
        if self.power not in (*COMBUSTION, ELECTRIC):
            raise ValueError(
                f"Motorisation {self.power!r} non couverte : choisissez parmi "
                f"{(*COMBUSTION, ELECTRIC)}. Les hybrides ne sont pas encore calculées."
            )


@dataclass(frozen=True)
class Travel:
    """Déplacements annuels du foyer, toutes personnes additionnées."""

    short_haul_hours: float = 0.0
    long_haul_hours: float = 0.0
    train_km: float = 0.0
    bus_km: float = 0.0
    metro_km: float = 0.0

    def __post_init__(self) -> None:
        _check_positive(self, tuple(f.name for f in fields(self)))


@dataclass(frozen=True)
class Household:
    """Situation du foyer telle que saisie."""

    residents: int
    home: HomeEnergy
    cars: tuple[Car, ...]
    travel: Travel

    def __post_init__(self) -> None:
        if self.residents < 1:
            raise ValueError(f"{self.residents} habitant(s) : un foyer en compte au moins un.")


@dataclass(frozen=True)
class Footprint:
    """
    Empreinte annuelle en kg de CO2e.

    Attributes:
        items: kg par poste, pour le foyer entier.
        estimated: postes qui reposent, en tout ou partie, sur une moyenne
            nationale et non sur une réponse.
    """

    items: Mapping[str, float]
    estimated: frozenset[str]

    @property
    def total(self) -> float:
        return float(sum(self.items.values()))


def _electricity_factor(factors: CarbonFactors) -> float:
    return factors.value("energies", str(factors.document["electricity_energy"]), "kg_per_kwh")


def _heating_kwh(home: HomeEnergy, factors: CarbonFactors) -> tuple[float, bool]:
    """Consommation facturée, et vrai si elle est estimée."""
    if home.annual_kwh is not None:
        return home.annual_kwh, False
    if home.dpe is not None:
        primary = factors.value("dpe_kwh_per_m2", home.dpe) * home.surface_m2
        final = primary / factors.value("energies", home.energy, "primary_energy_factor")
        return final * factors.value("energies", home.energy, "billing_kwh_per_dpe_kwh"), True
    return factors.value("energies", home.energy, "average_kwh_per_m2") * home.surface_m2, True


def home_energy_kg(home: HomeEnergy, factors: CarbonFactors) -> tuple[float, float, bool, bool]:
    """
    Émissions du logement : (énergie principale, autre électricité, première
    estimée, seconde estimée).
    """
    kwh, estimated = _heating_kwh(home, factors)
    main = kwh * factors.value("energies", home.energy, "kg_per_kwh")
    other = home.other_electricity_kwh
    if other is None:
        per_m2 = factors.value("specific_electricity_kwh_per_m2") + factors.value(
            "energies", home.energy, "extra_electricity_kwh_per_m2"
        )
        return main, per_m2 * home.surface_m2 * _electricity_factor(factors), estimated, True
    return main, other * _electricity_factor(factors), estimated, False


_CONSUMPTION_KEYS = {
    "petrol": "petrol_l_per_100km",
    "diesel": "diesel_l_per_100km",
    ELECTRIC: "electric_kwh_per_100km",
}


def car_use_kg(car: Car, factors: CarbonFactors) -> float:
    """Usage annuel : énergie, entretien et climatisation, hors fabrication."""
    average = factors.value("cars", "sizes", car.size, _CONSUMPTION_KEYS[car.power])
    consumption = average if car.consumption_per_100km is None else car.consumption_per_100km
    if car.power == ELECTRIC:
        unit, upkeep = _electricity_factor(factors), ELECTRIC
    else:
        unit, upkeep = factors.value("cars", "fuels_kg_per_litre", car.power), "combustion"
    per_km = (
        consumption / KM_PER_CONSUMPTION_UNIT * unit
        + factors.value("cars", "upkeep_kg_per_km", upkeep)
        + factors.value("cars", "air_conditioning_kg_per_km")
    )
    return per_km * car.annual_km


def car_manufacturing_kg(car: Car, factors: CarbonFactors) -> float:
    """Fabrication d'une voiture neuve, batterie comprise."""
    weight = factors.value("cars", "sizes", car.size, "weight_kg")
    if car.power != ELECTRIC:
        return weight * factors.value("cars", "manufacturing", "combustion_kg_per_kg")
    battery = factors.value("cars", "sizes", car.size, "battery_kwh")
    return weight * factors.value(
        "cars", "manufacturing", "electric_kg_per_kg"
    ) + battery * factors.value("cars", "manufacturing", "battery_kg_per_kwh")


def flight_kg(short_haul_hours: float, long_haul_hours: float, factors: CarbonFactors) -> float:
    """Émissions d'heures de vol, toutes personnes additionnées."""
    return sum(
        hours
        * factors.value("flights", haul, "km_per_hour")
        * factors.value("flights", haul, "kg_per_km")
        for haul, hours in (("short_haul", short_haul_hours), ("long_haul", long_haul_hours))
    )


def household_footprint(household: Household, factors: CarbonFactors) -> Footprint:
    """
    Empreinte d'une année du foyer, poste par poste.

    Raises:
        KeyError: énergie, classe de DPE ou gabarit absent des facteurs.
    """
    heating, electricity, heating_estimated, electricity_estimated = home_energy_kg(
        household.home, factors
    )
    travel = household.travel
    items = {
        "home_energy": heating,
        "other_electricity": electricity,
        "cars": float(sum(car_use_kg(car, factors) for car in household.cars)),
        "flights": flight_kg(travel.short_haul_hours, travel.long_haul_hours, factors),
        "public_transport": travel.train_km * factors.value("transport", "train_kg_per_km")
        + travel.bus_km * factors.value("transport", "bus_kg_per_km")
        + travel.metro_km * factors.value("transport", "metro_kg_per_km"),
    }
    estimated = set(factors.document["fixed_items"])
    if heating_estimated:
        estimated.add("home_energy")
    if electricity_estimated:
        estimated.add("other_electricity")
    if any(car.consumption_per_100km is None for car in household.cars):
        estimated.add("cars")
    for key in factors.document["fixed_items"]:
        items[key] = household.residents * factors.value("fixed_items", key, "kg_per_person")
    return Footprint(items=items, estimated=frozenset(estimated))


def per_person(kg: float, household: Household) -> float:
    """Part d'une personne : le total du foyer divisé par ses habitants."""
    return kg / household.residents


def reference_path(factors: CarbonFactors, first_year: int, n_years: int) -> dict[str, np.ndarray]:
    """
    Repère national par personne, bornes basse et haute, en kg par an.

    Descente en ligne droite entre l'année de départ et l'année d'arrivée, puis
    palier : hypothèse de FinancYou, pas une trajectoire officielle.

    Raises:
        ValueError: année antérieure au départ du repère, ou durée nulle.
    """
    start, end = (int(factors.value("reference_path", k)) for k in ("start_year", "end_year"))
    if first_year < start or n_years < 1:
        raise ValueError(
            f"Repère demandé pour {n_years} an(s) à partir de {first_year} : il commence "
            f"en {start} et couvre au moins une année."
        )
    years = np.arange(first_year, first_year + n_years)
    start_kg = factors.value("reference_path", "start_kg")
    return {
        name: np.interp(years, [start, end], [start_kg, factors.value("reference_path", key)])
        for name, key in (("low", "end_low_kg"), ("high", "end_high_kg"))
    }
