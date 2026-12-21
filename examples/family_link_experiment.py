"""
Mesure : associer la projection d'un enfant à celle de ses parents change-t-il
ses placements ?

Deux saisies fictives : des parents de 66 ans, en couple, deux enfants adultes,
âge de décès tiré dans chaque scénario (mode expert), entrée en maison de
retraite à 88 ans (2 000 € par mois de reste à charge) ; leur fils de 34 ans,
seul, qui achète sa résidence dans 5 ans et projette jusqu'à sa retraite. Les
deux projections sont générées sur la même durée, graine 42 : le scénario k de
l'une est le scénario k de l'autre.

L'héritage attendu est compté de trois façons :

- A : affiché seulement, le calcul de l'enfant ne change pas ;
- B : un montant prudent, reçu dans 9 scénarios sur 10, à l'année médiane du
  décès, entre dans la courbe de capital comme un apport ;
- C : scénario par scénario. C1 ajoute l'héritage au patrimoine de l'enfant
  là où il arrive avant sa retraite (sans rendement réel après réception :
  hypothèse neutre, ni placé ni dépensé). C2 réoptimise la tranche de long terme
  de l'enfant en tenant compte de l'héritage comme richesse de fond corrélée aux
  marchés (:func:`optimize_horizon_with_background`), contre la même
  optimisation sans héritage.

Aversion au risque 5, catalogue fr-2026, comme les autres mesures du dépôt. Les
montants des saisies sont fictifs ; ils ne sont pas des valeurs par défaut de
l'application.

Usage : python examples/family_link_experiment.py [--scenarios 1000]
"""

from __future__ import annotations

import argparse
import copy
import logging
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from investment_calculator.modules.family_view import FamilyView, prudent_inflow
from investment_calculator.modules.household_cash_flow import Project
from investment_calculator.modules.longevity import prudence_age
from investment_calculator.modules.placement_optimizer import (
    optimize_horizon,
    optimize_horizon_with_background,
)
from investment_calculator.modules.placements import asset_exposures
from investment_calculator.placement_catalog import load_placement_catalog
from web_ui.pipeline import build_profile_config, build_projects, run_projection

CATALOG = 'fr-2026'
RISK_AVERSION = 5.0
PRUDENT_SHARE = 0.9
SENSITIVITY = (1.0, 2.0, 5.0, 10.0)
TODAY = date(2026, 12, 21)
OUT = Path(__file__).resolve().parents[1] / "outputs" / "family_link_experiment.md"

PARENTS: dict[str, Any] = {
    'form': {'age': 66, 'retirement_age': 67, 'couple': True, 'max_equity': None,
             'min_bond': None, 'death_age_random': True},
    'holdings': [
        {'placement': 'av_fonds_euros', 'value': 180_000.0, 'contributions': 150_000.0,
         'years_held': 15.0},
        {'placement': 'pea_actions', 'value': 90_000.0, 'contributions': 60_000.0,
         'years_held': 12.0},
    ],
    'projects': [
        {'name': "Maison de retraite", 'start_year': 22, 'initial_payment': 24_000.0,
         'annual_payment': 24_000.0, 'duration_years': 3, 'resale': 0.0,
         'template': 'care_home', 'funding_priority': 'essential'},
    ],
    'available_savings': 20_000.0,
    'budget': {
        'earners': [
            {'taxable_income': 38_000.0, 'annual_growth': 0.0, 'retirement_year': 1,
             'replacement_rate': 0.7},
            {'taxable_income': 30_000.0, 'annual_growth': 0.0, 'retirement_year': 1,
             'replacement_rate': 0.7},
        ],
        'rent': 0.0, 'home': {'owner': True, 'value': 380_000.0, 'loan': None},
        'dependent_years': [0, 0], 'children_ages': [34, 31], 'children_end_age': 25,
        'future_children': [], 'childcare_cost': None, 'expenses_follow_income': False,
        'current_expenses': 36_000.0, 'retirement_expenses_ratio': None,
        'loans': [], 'properties': [], 'work_changes': [], 'rental_regime': 'micro_foncier',
    },
}

CHILD: dict[str, Any] = {
    'form': {'age': 34, 'retirement_age': 64, 'couple': False, 'max_equity': None,
             'min_bond': None},
    'holdings': [
        {'placement': 'pea_actions', 'value': 15_000.0, 'contributions': 12_000.0,
         'years_held': 4.0},
    ],
    'projects': [
        {'name': "Apport pour la résidence", 'start_year': 5, 'initial_payment': 30_000.0,
         'annual_payment': 0.0, 'duration_years': 0, 'resale': 0.0},
    ],
    'available_savings': 10_000.0,
    'budget': {
        'earners': [{'taxable_income': 42_000.0, 'annual_growth': 0.01,
                     'retirement_year': None, 'replacement_rate': None}],
        'rent': 9_600.0, 'home': None, 'dependent_years': [], 'children_ages': [],
        'children_end_age': None, 'future_children': [], 'childcare_cost': None,
        'expenses_follow_income': False, 'current_expenses': 20_000.0,
        'loans': [], 'properties': [], 'work_changes': [], 'rental_regime': 'micro_foncier',
    },
}


def horizon_of(inputs: dict[str, Any]) -> int:
    form = inputs['form']
    end = int(form.get('death_age') or form['retirement_age'])
    return end - int(form['age'])


def run(inputs: dict[str, Any], scenarios: int, years: int,
        extra: list[Project] | None = None) -> dict[str, Any]:
    budget = inputs['budget']
    income = sum(float(e['taxable_income']) for e in budget['earners'])
    config = build_profile_config({**inputs['form'], 'annual_income': income,
                                   'holdings': inputs['holdings']})
    return run_projection(
        config, num_scenarios=scenarios, catalog_id=CATALOG, risk_aversion=RISK_AVERSION,
        couple=inputs['form']['couple'],
        projects=[*build_projects(inputs['projects']), *(extra or [])],
        available_savings=inputs['available_savings'], budget=budget,
        scenario_years=years,
    )


def parents_view(results: dict[str, Any], inputs: dict[str, Any], years: int) -> FamilyView:
    draw = results['death_draw']
    form = inputs['form']
    return FamilyView.from_transmission(
        transmission=draw.transmission, scenario_ids=results['plan']['scenario_ids'],
        death_years=draw.death_years, outlived=draw.outlived,
        metadata=results['scenarios']['metadata'],
        created_on=TODAY, author_age=int(form['age']), end_age=int(form['death_age']),
        scenario_years=years, tax_regime_id=CATALOG,
    )


def equity_share(weights: pd.Series, catalog: Any) -> float:
    exposures = asset_exposures(catalog, list(weights.index))
    return float((weights * exposures['equity']).sum())


def today_allocation(results: dict[str, Any]) -> pd.Series:
    amounts = results['plan']['amounts']
    first = amounts.iloc[0] if isinstance(amounts, pd.DataFrame) else pd.Series(amounts)
    total = float(first.sum())
    return first / total if total else first


def euros(value: float) -> str:
    return f"{value:,.0f}".replace(',', '\u202f')


def bands(values: np.ndarray) -> str:
    low, mid, high = np.percentile(values, [10, 50, 90])
    return f"{euros(low)} / {euros(mid)} / {euros(high)}"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenarios", type=int, default=1000)
    args = parser.parse_args()
    logging.basicConfig(level=logging.ERROR)
    catalog = load_placement_catalog(CATALOG)

    parents = copy.deepcopy(PARENTS)
    end = prudence_age(parents['form']['age'], couple=True)
    if end is None:
        raise SystemExit("Âge de prudence introuvable dans la table de l'Insee.")
    parents['form']['death_age'] = end
    years = max(horizon_of(parents), horizon_of(CHILD))
    child_horizon = horizon_of(CHILD)

    parent_results = run(parents, args.scenarios, years)
    view = parents_view(parent_results, parents, years)

    base = run(CHILD, args.scenarios, years)
    ids = base['plan']['scenario_ids']
    view = view.aligned(ids)
    view.check_compatible(
        scenario_years=years, num_scenarios=len(ids), random_seed=42,
        market_assumptions_id=view.market_assumptions_id,
        yield_curve_id=base['scenarios']['metadata']['calibration_info'].get('yield_curve_id'),
        tax_regime_id=CATALOG, today=TODAY,
    )
    received = view.received
    before = received & (view.transmission_years <= child_horizon)
    lines = [
        "# Projections associées : effet d'un héritage attendu sur les placements",
        "",
        f"{len(ids)} scénarios, graine 42, générés sur {years} ans (durée commune). "
        f"Aversion {RISK_AVERSION:g}, catalogue {CATALOG}. Montants en euros "
        "d'aujourd'hui.",
        "",
        "## Vue des parents",
        "",
        f"- Décès du dernier parent pendant leur projection : {received.mean():.0%} des "
        f"scénarios ; avant les 64 ans de l'enfant : {before.mean():.0%}.",
        "- Âge médian du décès : "
        f"{int(np.median(view.transmission_years[received])) + view.author_age} ans.",
        f"- Net reçu par enfant (10 / 50 / 90 %) : {bands(view.net_per_child)} €.",
        f"- Placements épuisés au décès : {view.exhausted.mean():.1%} des scénarios.",
        "",
    ]

    # B : montant prudent dans la courbe de capital.
    year, amount = prudent_inflow(view, PRUDENT_SHARE)
    inflow = Project(name="Héritage attendu (prudent)", start_year=year,
                     initial_payment=-amount, annual_payment=0.0, duration_years=0)
    prudent = run(CHILD, args.scenarios, years, extra=[inflow]) if year <= child_horizon else None

    # C1 : héritage ajouté au patrimoine de l'enfant, scénario par scénario.
    base_wealth = np.asarray(base['plan']['todays_euros']['net_terminal'])
    with_inheritance = base_wealth + np.where(before, view.net_per_child, 0.0)

    lines += ["## Patrimoine de l'enfant à 64 ans (10 / 50 / 90 %)", "",
              "| Façon | Patrimoine financier net | Part d'actions aujourd'hui |",
              "| --- | --- | --- |"]
    lines.append(f"| A. Affiché seulement | {bands(base_wealth)} € | "
                 f"{equity_share(today_allocation(base), catalog):.1%} |")
    if prudent is not None:
        prudent_wealth = np.asarray(prudent['plan']['todays_euros']['net_terminal'])
        lines.append(f"| B. Montant prudent ({euros(amount)} € à l'année {year}) | "
                     f"{bands(prudent_wealth)} € | "
                     f"{equity_share(today_allocation(prudent), catalog):.1%} |")
    else:
        lines.append(f"| B. Montant prudent | année médiane {year} après la retraite de "
                     "l'enfant : rien à compter | |")
    lines.append(f"| C1. Scénario par scénario | {bands(with_inheritance)} € | "
                 f"{equity_share(today_allocation(base), catalog):.1%} |")
    lines.append("")

    # C2 : tranche de long terme réoptimisée avec l'héritage comme richesse de fond.
    plan = base['plan']
    net = plan['net_returns']
    constraints = plan['weight_constraints']
    inflation = plan['todays_euros']['median_inflation']
    kept = [t for t in plan['tranches'] if t['withdrawal_year'] is None and t['duration'] > 0]
    longest = max(kept, key=lambda t: t['duration'])
    h = int(longest['duration'])
    placed = sum(t['amount'] / (1 + inflation) ** t['start_year'] for t in kept)
    order = [ids.index(s) for s in net.scenario_ids]
    alone = optimize_horizon(net, h, constraints, objective="mean_variance",
                             risk_aversion=RISK_AVERSION)
    # Richesse de fond en unités du rendement cumulé : l'héritage rapporté à la
    # valeur finale moyenne de la tranche (en euros d'aujourd'hui), car une
    # variation dV de la valeur finale V vaut dV / V en rendement cumulé.
    prices = np.asarray(plan['todays_euros']['price_index'])[order, h]
    growth = np.power(1.0 + net.annualized(h).to_numpy() @ alone.weights.to_numpy(), h)
    final_value = placed * float(np.mean(growth / prices))
    background = np.where(before, view.net_per_child, 0.0)[order] / final_value
    linked = optimize_horizon_with_background(net, h, constraints,
                                              risk_aversion=RISK_AVERSION,
                                              background=background)
    stocks = net.annualized(h)[[p for p in net.placement_ids
                                if asset_exposures(catalog, [p])['equity'].iloc[0] > 0.5]]
    corr = float(np.corrcoef(stocks.mean(axis=1), background)[0, 1]) if stocks.size else float('nan')
    lines += [
        f"## Tranche de long terme ({h} ans), réoptimisée avec l'héritage",
        "",
        f"Montant gardé jusqu'à la retraite : {euros(placed)} € d'aujourd'hui, valeur "
        f"finale moyenne {euros(final_value)} € d'aujourd'hui ; héritage médian rapporté "
        f"à cette valeur : {np.median(background):.2f}. Corrélation entre le rendement "
        f"moyen des placements en actions et l'héritage : {corr:.2f}.",
        "",
        "| Placement | Sans héritage | Avec héritage | Écart |",
        "| --- | --- | --- | --- |",
    ]
    for pid in net.placement_ids:
        a, b = float(alone.weights[pid]), float(linked.weights[pid])
        if max(a, b) >= 0.005:
            lines.append(f"| {pid} | {a:.1%} | {b:.1%} | {b - a:+.1%} |")
    lines += [
        f"| Part d'actions | {equity_share(alone.weights, catalog):.1%} | "
        f"{equity_share(linked.weights, catalog):.1%} | "
        f"{equity_share(linked.weights, catalog) - equity_share(alone.weights, catalog):+.1%} |",
        "",
        "Optimisation sans rééchantillonnage dans les deux colonnes, pour isoler l'effet "
        "de l'héritage.",
        "",
        "Sensibilité à l'aversion (même tranche, même héritage) :",
        "",
        "| Aversion | Actions sans héritage | Actions avec héritage |",
        "| --- | --- | --- |",
    ]
    for lam in SENSITIVITY:
        a_w = optimize_horizon(net, h, constraints, objective="mean_variance",
                               risk_aversion=lam).weights
        b_w = optimize_horizon_with_background(net, h, constraints, risk_aversion=lam,
                                               background=background).weights
        lines.append(f"| {lam:g} | {equity_share(a_w, catalog):.1%} | "
                     f"{equity_share(b_w, catalog):.1%} |")
    lines += [
        "",
        "## Lacunes",
        "",
        *[f"- {gap}" for gap in dict.fromkeys(view.known_gaps)],
    ]
    report = "\n".join(lines) + "\n"
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(report, encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()
