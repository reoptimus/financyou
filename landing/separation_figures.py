"""
Chiffres de la page d'accueil du site Séparation, calculés par le moteur.

Ils viennent de l'exemple du site (``web_ui/data/saisie-separation.json``), avec les
réglages par défaut de l'application. ``separation_figures.json`` les garde ;
``tests/test_landing.py`` échoue si le moteur ne les redonne plus.

Mise à jour : ``python -m landing.separation_figures``.
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np

from landing.figures import CATALOG_ID, NUM_SCENARIOS, RISK_AVERSION, ROOT
from web_ui.pipeline import build_profile_config, build_projects, run_projection
from web_ui.saved_inputs import load_inputs

SEPARATION_FIGURES = ROOT / "separation_figures.json"
INPUTS = ROOT.parent / "web_ui" / "data" / "saisie-separation.json"


def compute_separation_figures() -> dict[str, Any]:
    """Projeter l'exemple du site et en extraire ce que la page affiche, sans arrondi."""
    inputs = load_inputs(INPUTS.read_text(encoding='utf-8'))
    form = inputs['form']
    budget = {**inputs['budget'], 'loans': inputs['loans'], 'properties': inputs['properties'],
              'work_changes': inputs['work_changes'], 'rental_regime': inputs['rental_regime'],
              'divorce': inputs['divorce']}
    income = sum(float(earner['taxable_income']) for earner in budget['earners'])
    results = run_projection(
        build_profile_config({**form, 'annual_income': income, 'holdings': inputs['holdings']}),
        num_scenarios=NUM_SCENARIOS, catalog_id=CATALOG_ID, risk_aversion=RISK_AVERSION,
        couple=form['couple'], projects=build_projects(inputs['projects']),
        available_savings=inputs['available_savings'], budget=budget,
    )
    divorce, statistics = results['divorce'], results['plan']['todays_euros']['statistics']
    if divorce['home_settlement'] is None:
        raise ValueError("Exemple sans logement à partager : la page promet ce chiffre, "
                         "revoyez saisie-separation.json.")
    free = results['budget']['table']['free_savings'].to_numpy(dtype=float)
    yearly = free / (1 + divorce['inflation']) ** np.arange(len(free))
    year = int(divorce['year'])
    return {
        'num_scenarios': NUM_SCENARIOS, 'age': form['age'],
        'retirement_age': form['retirement_age'], 'divorce_year': year, 'income': income,
        # Le calcul suit le premier adulte de la saisie.
        'own_income': float(budget['earners'][0]['taxable_income']),
        'savings': sum(float(h['value']) for h in inputs['holdings'])
        + float(inputs['available_savings']),
        # Épargne que le budget dégage chaque année, en euros d'aujourd'hui.
        'yearly_savings': yearly.round(2).tolist(),
        'before': float(yearly[year - 1]), 'after': float(yearly[year + 1]),
        'home_share': float(np.median(divorce['home_settlement'])),
        # Patrimoine net à la retraite, après impôt de sortie, en euros d'aujourd'hui.
        'low': statistics['percentiles']['5'], 'median': statistics['median_terminal_wealth'],
        'high': statistics['percentiles']['95'],
    }


if __name__ == "__main__":
    SEPARATION_FIGURES.write_text(
        json.dumps(compute_separation_figures(), indent=2) + "\n", encoding='utf-8')
    print(f"Chiffres écrits dans {SEPARATION_FIGURES}")
