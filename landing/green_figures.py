"""
Chiffres de la page d'accueil du site Green CO₂, calculés par le moteur carbone.

Ils viennent de l'exemple du site (``web_ui/data/saisie-green.json``) et des facteurs
d'émission validés (ADR 0011). ``green_figures.json`` les garde ; ``tests/test_landing.py``
échoue si le moteur ne les redonne plus.

Mise à jour : ``python -m landing.green_figures``.
"""

from __future__ import annotations

import json
from typing import Any

from landing.figures import CATALOG_YEAR, ROOT
from web_ui.carbon_view import carbon_outlook, factors_for
from web_ui.saved_inputs import load_inputs

GREEN_FIGURES = ROOT / "green_figures.json"
INPUTS = ROOT.parent / "web_ui" / "data" / "saisie-green.json"


def compute_green_figures() -> dict[str, Any]:
    """Projeter les émissions de l'exemple et en extraire ce que la page affiche, sans arrondi."""
    inputs = load_inputs(INPUTS.read_text(encoding='utf-8'))
    form, factors = inputs['form'], factors_for('FR')
    if factors is None:
        raise ValueError("Aucun facteur d'émission validé pour la France : la page n'a rien à "
                         "montrer. Voir investment_calculator/carbon_factors.")
    outlook = carbon_outlook(inputs['carbon'], inputs['projects'], first_year=CATALOG_YEAR,
                             n_years=form['retirement_age'] - form['age'], factors=factors)
    pump, car, trip = outlook.projects
    # Tous trois commencent avant l'horizon, et les travaux saisissent leur coût.
    if (pump.cost is None or pump.cost.euros_per_tonne is None or pump.yearly is None
            or car.first_year is None or car.yearly is None or trip.first_year is None):
        raise ValueError("L'exemple n'a plus l'effet complet de ses trois projets : revoyez "
                         "saisie-green.json.")
    # La fabrication est la différence entre l'année de l'achat et une année d'usage.
    manufacturing = car.first_year - car.yearly
    return {
        'residents': outlook.residents, 'first_year': outlook.years[0],
        'last_year': outlook.years[-1],
        # Tonnes par personne et par an.
        'with_projects': outlook.with_projects.round(4).tolist(),
        'today': float(outlook.with_projects[0]), 'last': float(outlook.with_projects[-1]),
        'reference_low': float(outlook.reference_low[-1]),
        'reference_high': float(outlook.reference_high[-1]),
        # Tonnes pour le foyer entier.
        'pump_yearly': -pump.yearly, 'pump_cost_per_tonne': pump.cost.euros_per_tonne,
        'car_manufacturing': manufacturing, 'car_yearly': -car.yearly,
        'car_years': manufacturing / -car.yearly,
        'trip': trip.first_year, 'trip_years': trip.first_year / -pump.yearly,
    }


if __name__ == "__main__":
    GREEN_FIGURES.write_text(json.dumps(compute_green_figures(), indent=2) + "\n",
                             encoding='utf-8')
    print(f"Chiffres écrits dans {GREEN_FIGURES}")
