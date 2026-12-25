"""Empreinte du foyer, comparée au modèle Nos Gestes Climat (tests/reference_ngc/)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from investment_calculator.carbon_factors import load_carbon_factors
from investment_calculator.modules.household_footprint import (
    Car,
    HomeEnergy,
    Household,
    Travel,
    car_manufacturing_kg,
    car_use_kg,
    flight_kg,
    home_energy_kg,
    household_footprint,
    per_person,
    reference_path,
)

FACTORS = load_carbon_factors("fr-2026", allow_draft=True)
NGC = json.loads(
    (Path(__file__).parent / "reference_ngc" / "outputs.json").read_text(encoding="utf-8")
)
# Les valeurs du fichier sont arrondies à 3 ou 4 chiffres significatifs.
ROUNDING = 2e-3


def _home_kg(home: HomeEnergy) -> float:
    main, other, _, _ = home_energy_kg(home, FACTORS)
    return main + other


@pytest.mark.parametrize("energy", NGC["home_average_100m2"])
def test_logement_moyen_comme_nos_gestes_climat(energy: str) -> None:
    expected = NGC["home_average_100m2"][energy]
    got = _home_kg(HomeEnergy(energy, 100))
    assert got == pytest.approx(expected["fuel_kg"] + expected["electricity_kg"], rel=ROUNDING)


def test_gaz_mesure_comme_nos_gestes_climat() -> None:
    home = HomeEnergy("gas", 100, annual_kwh=12_000, other_electricity_kwh=2_500)
    main, other, *_ = home_energy_kg(home, FACTORS)
    assert main == pytest.approx(NGC["home_exact_gas"]["fuel_kg"], rel=ROUNDING)
    assert other == pytest.approx(NGC["home_exact_gas"]["electricity_kg"], rel=ROUNDING)


@pytest.mark.parametrize("case", NGC["cars_12000km"])
def test_voiture_comme_nos_gestes_climat(case: str) -> None:
    power, size = case.split("_")
    car = Car(power, size, 12_000)
    expected = NGC["cars_12000km"][case]
    assert car_use_kg(car, FACTORS) == pytest.approx(expected["use_kg"], rel=ROUNDING)
    assert car_manufacturing_kg(car, FACTORS) == pytest.approx(
        expected["manufacturing_kg"], rel=ROUNDING
    )


def test_avion_et_train_comme_nos_gestes_climat() -> None:
    assert flight_kg(3, 16, FACTORS) == pytest.approx(NGC["flights_3h_16h"]["kg"], rel=ROUNDING)
    train = 3_000 * FACTORS.value("transport", "train_kg_per_km")
    assert train == pytest.approx(NGC["train_3000km"]["kg"], rel=ROUNDING)


@pytest.mark.parametrize("item", FACTORS.document["fixed_items"])
def test_postes_moyens_comme_nos_gestes_climat(item: str) -> None:
    got = FACTORS.value("fixed_items", item, "kg_per_person")
    assert got == pytest.approx(NGC["average_person"][item], rel=ROUNDING)


def _household(**home: object) -> Household:
    return Household(
        residents=2,
        home=HomeEnergy("gas", 100, **home),
        cars=(Car("petrol", "medium", 10_000, consumption_per_100km=7),),
        travel=Travel(train_km=1_000),
    )


def test_total_calcule_a_la_main() -> None:
    footprint = household_footprint(
        _household(annual_kwh=12_000, other_electricity_kwh=2_500), FACTORS
    )
    assert footprint.items["home_energy"] == pytest.approx(12_000 * 0.215)
    assert footprint.items["cars"] == pytest.approx(10_000 * (0.07 * 3.12 + 0.0027 + 0.0020775))
    assert footprint.items["flights"] == 0
    assert footprint.items["food"] == pytest.approx(2 * 2159)
    assert footprint.total == pytest.approx(sum(footprint.items.values()))
    assert per_person(footprint.total, _household()) == pytest.approx(footprint.total / 2)


def test_une_moyenne_est_signalee_une_reponse_ne_l_est_pas() -> None:
    fixed = set(FACTORS.document["fixed_items"])
    known = household_footprint(_household(annual_kwh=12_000, other_electricity_kwh=0), FACTORS)
    assert known.estimated == fixed
    unknown = household_footprint(_household(dpe="D"), FACTORS)
    assert unknown.estimated == fixed | {"home_energy", "other_electricity"}


def test_dpe_convertit_l_energie_primaire() -> None:
    main, *_ = home_energy_kg(HomeEnergy("electricity", 100, dpe="D"), FACTORS)
    assert main == pytest.approx(215 * 100 / 1.9 * 0.0461)


@pytest.mark.parametrize("energy", ["gas", "fuel_oil", "propane"])
def test_dpe_proche_de_nos_gestes_climat(energy: str) -> None:
    """
    Combustibles seulement, à 5 % près : le modèle d'origine traite la cuisson à part.

    L'électricité n'est pas comparée. Le modèle 5.5.0 multiplie l'énergie primaire
    par 1,9 pour obtenir l'énergie finale, alors qu'il faut diviser (1 kWh final =
    1,9 kWh primaire) ; voir docs/validation/carbone-facteurs-fr-2026.md.
    """
    main, *_ = home_energy_kg(HomeEnergy(energy, 100, dpe="D"), FACTORS)
    assert main == pytest.approx(NGC["home_dpe_d_100m2"][energy]["fuel_kg"], rel=0.05)


def test_repere_national() -> None:
    path = reference_path(FACTORS, 2026, 30)
    assert path["low"][24] == pytest.approx(2300) and path["high"][24] == pytest.approx(3100)
    assert path["low"][-1] == pytest.approx(2300)  # palier après 2050
    assert path["low"][:25].sum() == pytest.approx(129_500)
    assert path["high"][:25].sum() == pytest.approx(139_900)
    with pytest.raises(ValueError, match="2025"):
        reference_path(FACTORS, 2020, 5)


@pytest.mark.parametrize("build, message", [
    (lambda: HomeEnergy("gas", 0), "surface"),
    (lambda: HomeEnergy("gas", 50, annual_kwh=-1), "positif"),
    (lambda: Car("hybrid", "medium", 1), "hybrides"),
    (lambda: Travel(train_km=float("nan")), "positif"),
    (lambda: Household(0, HomeEnergy("gas", 50), (), Travel()), "au moins un"),
])
def test_saisie_incoherente_refusee(build, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        build()
