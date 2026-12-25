"""Effet carbone des projets : cas calculés à la main."""

from __future__ import annotations

import numpy as np
import pytest

from investment_calculator.carbon_factors import load_carbon_factors
from investment_calculator.modules.household_footprint import Car, HomeEnergy, Household, Travel
from investment_calculator.modules.project_footprint import (
    CarPurchase,
    HeatingChange,
    Trip,
    abatement_cost,
    footprint_path,
    project_effect,
)

FACTORS = load_carbon_factors("fr-2026", allow_draft=True)
OLD_CAR = Car("petrol", "medium", 12_000, consumption_per_100km=7)
HOUSEHOLD = Household(
    residents=3,
    home=HomeEnergy("gas", 100, annual_kwh=12_000, other_electricity_kwh=2_500),
    cars=(OLD_CAR,),
    travel=Travel(),
)
HEAT_PUMP = HeatingChange(
    "Pompe à chaleur", 2,
    HomeEnergy("heat_pump", 100, annual_kwh=3_600, other_electricity_kwh=2_500),
)
GAS_TO_HEAT_PUMP = 3_600 * 0.0461 - 12_000 * 0.215  # kg par an
EV = CarPurchase("Voiture électrique", 1, Car("electric", "medium", 12_000, 20), 0, True)


def test_travaux_a_partir_de_leur_date() -> None:
    effect = project_effect(HOUSEHOLD, HEAT_PUMP, 5, FACTORS)
    assert effect == pytest.approx([0, 0] + [GAS_TO_HEAT_PUMP] * 3)


def test_voiture_neuve_compte_sa_fabrication_l_annee_d_achat() -> None:
    use = 12_000 * (0.2 * 0.0461 + 0.0093 - 0.07 * 3.12 - 0.0027)
    built = 1_800 * 6.6 + 63 * 176.5
    assert project_effect(HOUSEHOLD, EV, 4, FACTORS) == pytest.approx([0, use + built, use, use])


def test_occasion_sans_fabrication_et_ajout() -> None:
    second = CarPurchase("Seconde voiture", 0, OLD_CAR, None, False)
    effect = project_effect(HOUSEHOLD, second, 2, FACTORS)
    assert effect[0] == pytest.approx(effect[1]) and effect[0] > 0


def test_voyage_une_seule_annee() -> None:
    effect = project_effect(HOUSEHOLD, Trip("Tour du monde", 1, long_haul_hours=100), 3, FACTORS)
    assert effect == pytest.approx([0, 100 * 750 * 0.18, 0])


def test_projets_independants_s_additionnent() -> None:
    projects = [EV, HEAT_PUMP]
    together = footprint_path(HOUSEHOLD, projects, 6, FACTORS)
    base = footprint_path(HOUSEHOLD, [], 6, FACTORS)
    alone = sum(project_effect(HOUSEHOLD, p, 6, FACTORS) for p in projects)
    assert together - base == pytest.approx(alone)


def test_deux_chauffages_successifs_le_dernier_l_emporte() -> None:
    pellets = HeatingChange("Granulés", 4, HomeEnergy("wood_pellets", 100, 10_000, None, 2_500))
    path = footprint_path(HOUSEHOLD, [pellets, HEAT_PUMP], 6, FACTORS)
    only_pellets = footprint_path(HOUSEHOLD, [pellets], 6, FACTORS)
    assert path[4:] == pytest.approx(only_pellets[4:])
    assert path[3] < path[0]


def test_projet_apres_l_horizon_sans_effet() -> None:
    late = Trip("Voyage", 30, long_haul_hours=20)
    assert not np.any(project_effect(HOUSEHOLD, late, 10, FACTORS))


def test_cout_par_tonne_des_travaux() -> None:
    result = abatement_cost(
        HOUSEHOLD, HEAT_PUMP, FACTORS, cost=15_000, annual_saving=600, lifetime_years=17
    )
    tonnes = -GAS_TO_HEAT_PUMP * 17 / 1000
    assert result.avoided_tonnes == pytest.approx(tonnes)
    assert result.net_cost == pytest.approx(4_800)
    assert result.euros_per_tonne == pytest.approx(4_800 / tonnes)
    assert result.reason is None


def test_cout_par_tonne_absent_et_explique() -> None:
    car = abatement_cost(HOUSEHOLD, EV, FACTORS, cost=30_000, annual_saving=0, lifetime_years=15)
    assert car.euros_per_tonne is None and "rechange" in str(car.reason)
    worse = HeatingChange("Fioul", 0, HomeEnergy("fuel_oil", 100, 12_000, None, 2_500))
    oil = abatement_cost(HOUSEHOLD, worse, FACTORS, cost=1, annual_saving=0, lifetime_years=5)
    assert oil.euros_per_tonne is None and "aucune" in str(oil.reason)


def test_saisie_incoherente_refusee() -> None:
    with pytest.raises(ValueError, match="voiture"):
        footprint_path(HOUSEHOLD, [CarPurchase("X", 0, OLD_CAR, 4, False)], 3, FACTORS)
    with pytest.raises(ValueError, match="négative"):
        footprint_path(HOUSEHOLD, [Trip("X", -1)], 3, FACTORS)
    with pytest.raises(ValueError, match="heure"):
        Trip("X", 0, long_haul_hours=-3)
