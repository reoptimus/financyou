"""
Mesure : les trois choix de dépenses de la page Budget sur les deux saisies
d'exemple de l'application (constantes, suivent les revenus, suivent revenus et
patrimoine, règle C = a·Y + b·W du papier).

Pour chaque choix : épargne libre de quelques années, patrimoine médian à
l'horizon en euros d'aujourd'hui. Pour la règle, l'écart entre le patrimoine W
qu'elle utilise (capital de la courbe revalorisé à l'inflation) et le
patrimoine médian simulé, qui mesure la lacune « rendement réel ignoré ».

Graine 42, comme l'application. Usage :
python examples/compare_expense_modes.py [--scenarios 200]
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

import numpy as np

from investment_calculator.saisie import load_inputs
from web_ui.pipeline import build_profile_config, build_projects, run_projection

DATA = Path(__file__).resolve().parents[1] / "web_ui" / "data"
MODES = {
    "constantes": {'expenses_follow_income': False, 'expenses_follow_wealth': False},
    "revenus": {'expenses_follow_income': True, 'expenses_follow_wealth': False},
    "revenus+patrimoine": {'expenses_follow_income': False, 'expenses_follow_wealth': True},
}


def run(inputs: dict, mode: dict, scenarios: int) -> dict:
    budget = {**inputs['budget'], **mode, 'loans': inputs['loans'],
              'properties': inputs['properties'], 'work_changes': inputs['work_changes'],
              'rental_regime': inputs['rental_regime']}
    if mode['expenses_follow_income'] or mode['expenses_follow_wealth']:
        budget['retirement_expenses_ratio'] = None
    income = sum(float(e['taxable_income']) for e in budget['earners'])
    config = build_profile_config({**inputs['form'], 'annual_income': income,
                                   'holdings': inputs['holdings']})
    return run_projection(config, num_scenarios=scenarios, catalog_id='fr-2026',
                          risk_aversion=5.0, couple=inputs['form']['couple'],
                          projects=build_projects(inputs['projects']),
                          available_savings=inputs['available_savings'], budget=budget)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenarios", type=int, default=200)
    args = parser.parse_args()
    logging.basicConfig(level=logging.ERROR)
    for name in ("saisie-exemple.json", "saisie-foyer-complexe.json"):
        inputs = load_inputs((DATA / name).read_text(encoding="utf-8"))
        print(f"\n=== {name} ===")
        for label, mode in MODES.items():
            try:
                res = run(inputs, mode, args.scenarios)
            except ValueError as error:
                print(f"{label:>20} : calcul refusé ({error})")
                continue
            table = res['budget']['table']
            horizon = len(table) - 1
            years = sorted({0, 5, 10, horizon // 2, horizon})
            savings = ", ".join(f"an {y} : {table['free_savings'].iloc[y]:>9,.0f}"
                                for y in years)
            median = res['todays_euros']['wealth_bands']['p50'].iloc[-1]
            b = res['budget']['wealth_propensity']
            extra = "" if b is None else f", b = {b:.3f}"
            print(f"{label:>20} : épargne libre ({savings}) ; patrimoine médian à "
                  f"l'horizon {median:,.0f} € d'aujourd'hui{extra}")
            if b is not None:
                w = table['expense_wealth'].to_numpy()
                simulated = res['wealth_bands']['p50'].to_numpy()
                for y in years[1:]:
                    gap = w[y] / simulated[y - 1] - 1 if simulated[y - 1] else np.nan
                    print(f"{'':>22}an {y} : W de la règle {w[y]:,.0f} €, patrimoine médian "
                          f"simulé fin d'année {y - 1} {simulated[y - 1]:,.0f} € ({gap:+.0%})")


if __name__ == "__main__":
    main()
