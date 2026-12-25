"""
Chiffres affichés sur la page d'accueil, calculés par le moteur.

Ils viennent tous de la saisie d'exemple « foyer à contraintes multiples »
(``web_ui/data/saisie-foyer-complexe.json``), projetée comme dans l'application.
``figures.json`` les garde pour que la page se construise sans recalcul ;
``tests/test_landing.py`` échoue si le moteur ne les redonne plus.

Mise à jour : ``python -m landing.figures``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from web_ui.pipeline import build_profile_config, build_projects, run_projection
from web_ui.saved_inputs import load_inputs

ROOT = Path(__file__).parent
FIGURES = ROOT / "figures.json"
INPUTS = ROOT.parent / "web_ui" / "data" / "saisie-foyer-complexe.json"

# Réglages par défaut de l'application (panneau « Réglages du calcul »).
CATALOG_ID = "fr-2026"
CATALOG_YEAR = 2026
NUM_SCENARIOS = 1000
RISK_AVERSION = 5.0


def compute_figures() -> dict[str, Any]:
    """Projeter la saisie d'exemple et en extraire ce que la page affiche, sans arrondi."""
    inputs = load_inputs(INPUTS.read_text(encoding='utf-8'))
    form = inputs['form']
    budget = {**inputs['budget'], 'loans': inputs['loans'], 'properties': inputs['properties'],
              'work_changes': inputs['work_changes'], 'rental_regime': inputs['rental_regime']}
    income = sum(float(earner['taxable_income']) for earner in budget['earners'])
    results = run_projection(
        build_profile_config({**form, 'annual_income': income, 'holdings': inputs['holdings']}),
        num_scenarios=NUM_SCENARIOS, catalog_id=CATALOG_ID, risk_aversion=RISK_AVERSION,
        couple=form['couple'], projects=build_projects(inputs['projects']),
        available_savings=inputs['available_savings'], budget=budget,
    )
    plan = results['plan']
    today = plan['todays_euros']['statistics']
    waterfall = plan['waterfall']
    bands = results['todays_euros']['wealth_bands']
    placed = sum(float(holding['value']) for holding in inputs['holdings'])
    older, younger = inputs['projects']
    return {
        'num_scenarios': NUM_SCENARIOS,
        'age': form['age'],
        'retirement_age': form['retirement_age'],
        'horizon': plan['horizon'],
        'end_year': CATALOG_YEAR + plan['horizon'],
        'income': income,
        'savings': placed + float(inputs['available_savings']),
        'older_studies_age': form['age'] + older['start_year'],
        'younger_studies_age': form['age'] + younger['start_year'],
        'studies_cost': older['answers']['annual_cost'],
        'studies_years': older['answers']['years'],
        'sabbatical_age': form['age'] + inputs['work_changes'][0]['start_year'],
        'second_home_age': form['age'] + inputs['properties'][0]['purchase_year'],
        # Patrimoine net à la retraite, après impôt de sortie, en euros d'aujourd'hui.
        'low': today['percentiles']['5'],
        'median': today['median_terminal_wealth'],
        'high': today['percentiles']['95'],
        # Décomposition moyenne, en euros de l'époque.
        'waterfall': {name: float(getattr(waterfall, name)) for name in (
            'existing_savings', 'contributions', 'projects', 'market_gains', 'fees',
            'income_tax', 'exit_tax', 'net_wealth')},
        # Éventail année par année, avant impôt de sortie, en euros d'aujourd'hui.
        'bands': {name: np.asarray(bands.iloc[:, k], dtype=float).round(2).tolist()
                  for k, name in enumerate(('p5', 'p10', 'p50', 'p90', 'p95'))},
    }


if __name__ == "__main__":
    FIGURES.write_text(json.dumps(compute_figures(), indent=2) + "\n", encoding='utf-8')
    print(f"Chiffres écrits dans {FIGURES}")
