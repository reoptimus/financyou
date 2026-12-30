"""
Chiffres de la page d'accueil du site Indépendance financière, calculés par le moteur.

Ils viennent de l'exemple du site (``web_ui/data/saisie-independance.json``), avec
les réglages par défaut de l'application. ``independence_figures.json`` les garde ;
``tests/test_landing.py`` échoue si le moteur ne les redonne plus.

Mise à jour : ``python -m landing.independence_figures``.
"""

from __future__ import annotations

import json
from typing import Any

from investment_calculator.modules.longevity import prudence_age
from landing.figures import CATALOG_ID, NUM_SCENARIOS, RISK_AVERSION, ROOT
from web_ui.independence import (
    DEFAULT_LEVEL,
    conditions,
    draw_multiple,
    earliest_age,
    prepare_independence,
    success_by_year,
)
from web_ui.independence_page import EXAMPLE_YEARS_WORKED
from web_ui.saved_inputs import load_inputs

INDEPENDENCE_FIGURES = ROOT / "independence_figures.json"
INPUTS = ROOT.parent / "web_ui" / "data" / "saisie-independance.json"

# L'écran compare d'abord la réponse à un arrêt cinq ans plus tôt.
YEARS_EARLIER = 5


def compute_independence_figures() -> dict[str, Any]:
    """Calculer l'exemple du site et en extraire ce que la page affiche, sans arrondi."""
    inputs = load_inputs(INPUTS.read_text(encoding='utf-8'))
    form = inputs['form']
    budget = {**inputs['budget'], 'loans': [], 'properties': [], 'work_changes': [],
              'rental_regime': inputs['rental_regime']}
    end_age = prudence_age(form['age'], couple=form['couple'])
    if end_age is None:
        raise ValueError("Exemple sans âge de fin : changez l'âge de saisie-independance.json.")
    plan = prepare_independence(
        form, budget, holdings=inputs['holdings'], projects=[],
        available_savings=inputs['available_savings'], end_age=end_age,
        years_worked=[EXAMPLE_YEARS_WORKED] * len(budget['earners']),
        num_scenarios=NUM_SCENARIOS, catalog_id=CATALOG_ID, risk_aversion=RISK_AVERSION)
    success = success_by_year(plan)
    reached = earliest_age(plan, success, DEFAULT_LEVEL)
    if reached is None:
        raise ValueError("L'exemple n'atteint plus l'indépendance : la page n'a plus de réponse "
                         "à montrer, revoyez saisie-independance.json.")
    earlier = reached - YEARS_EARLIER
    found = conditions(plan, earlier - plan.age, DEFAULT_LEVEL)
    if found.required_capital is None:
        raise ValueError(f"Aucun capital ne suffit à {earlier} ans dans l'exemple : la page "
                         "promet ce chiffre, revoyez saisie-independance.json.")
    multiple = draw_multiple(found.required_capital, found.yearly_draw)
    return {
        'num_scenarios': NUM_SCENARIOS, 'age': plan.age, 'end_age': end_age,
        'retirement_age': form['retirement_age'], 'level': DEFAULT_LEVEL,
        'income': sum(float(e['taxable_income']) for e in budget['earners']),
        'savings': sum(float(h['value']) for h in inputs['holdings'])
        + float(inputs['available_savings']),
        'spending': float(budget['rent']) + float(budget['current_expenses']),
        'success': [float(share) for share in success],
        'reached': reached, 'earlier': earlier, 'earlier_success': found.success,
        'required_capital': found.required_capital, 'median_capital': found.median_capital,
        'multiple': multiple, 'less_always': found.less_always,
    }


if __name__ == "__main__":
    INDEPENDENCE_FIGURES.write_text(
        json.dumps(compute_independence_figures(), indent=2) + "\n", encoding='utf-8')
    print(f"Chiffres écrits dans {INDEPENDENCE_FIGURES}")
