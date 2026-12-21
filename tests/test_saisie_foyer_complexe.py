"""
Saisie d'exemple d'un foyer complexe (``web_ui/data/saisie-foyer-complexe.json``) :
deux salaires, deux enfants qui feront des études jusqu'à bac+5, une année
sabbatique et une résidence secondaire achetée à crédit.

Le fichier doit se recharger dans l'application et se projeter. Le budget doit
porter chacun de ces événements à l'année prévue.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from investment_calculator.placement_catalog import load_placement_catalog
from web_ui.pipeline import build_budget, build_profile_config, build_projects, run_projection
from web_ui.saved_inputs import load_inputs

SAISIE = Path(__file__).parents[1] / "web_ui" / "data" / "saisie-foyer-complexe.json"


def _inputs() -> dict[str, Any]:
    return load_inputs(SAISIE.read_text(encoding='utf-8'))


def _budget(inputs: dict[str, Any]) -> dict[str, Any]:
    # Comme l'application (_budget_with_loans) : crédits, biens et congés rejoignent le budget.
    return {**inputs['budget'], 'loans': inputs['loans'], 'properties': inputs['properties'],
            'work_changes': inputs['work_changes'], 'rental_regime': inputs['rental_regime']}


def _project(inputs: dict[str, Any], num_scenarios: int) -> dict[str, Any]:
    budget = _budget(inputs)
    income = sum(float(e['taxable_income']) for e in budget['earners'])
    config = build_profile_config({**inputs['form'], 'annual_income': income,
                                   'holdings': inputs['holdings']})
    return run_projection(
        config, num_scenarios=num_scenarios, catalog_id='fr-2026', risk_aversion=5.0,
        couple=inputs['form']['couple'], projects=build_projects(inputs['projects']),
        available_savings=inputs['available_savings'], budget=budget,
    )


def test_le_budget_porte_chaque_evenement_a_son_annee() -> None:
    inputs = _inputs()
    horizon = inputs['form']['retirement_age'] - inputs['form']['age']
    table = build_budget(_budget(inputs), catalog=load_placement_catalog('fr-2026'),
                         horizon=horizon)
    # Année sabbatique de l'adulte 1 dans 5 ans : seul le second salaire reste.
    assert table.loc[5, 'salaries'] < 0.5 * table.loc[4, 'salaries']
    assert table.loc[6, 'salaries'] > table.loc[4, 'salaries']
    # Résidence secondaire dans 7 ans : apport cette année-là, puis annuités et charges.
    purchase = inputs['properties'][0]['purchase_year']
    assert table.loc[purchase, 'down_payments'] == inputs['properties'][0]['down_payment']
    assert table.loc[purchase, 'loan_payments'] > table.loc[purchase - 1, 'loan_payments']
    assert table.loc[purchase, 'property_charges'] > 0
    assert table.loc[purchase - 1, 'property_charges'] == 0


def test_la_saisie_se_projette() -> None:
    results = _project(_inputs(), num_scenarios=200)
    assert results['contributions_source'] == 'budget'
    median = results['plan']['statistics']['median_terminal_wealth']
    assert median > 0
    # Les deux études (5 ans à 10 000 €) et l'année sabbatique sont financées.
    funded = results['funding']
    assert funded['reason'].str.contains("Études").any()


def test_achat_trop_tot_finance_par_l_epargne_deja_placee() -> None:
    """
    Acheter dès la 3e année, avant l'année sabbatique : la courbe de capital ne
    le finance pas, l'épargne déjà placée (110 000 €) si (choix de seb du
    2026-12-21). Sans elle, l'achat est refusé avec le montant manquant.
    """
    inputs = copy.deepcopy(_inputs())
    inputs['properties'][0]['purchase_year'] = 3
    results = _project(inputs, num_scenarios=100)
    drawn = results['plan']['savings_draws']
    assert 0 < drawn.sum() <= 110_000
    inputs['holdings'] = []
    with pytest.raises(ValueError, match="capital constitué devient négatif"):
        _project(inputs, num_scenarios=100)


def test_fichier_au_format_de_l_application() -> None:
    payload = json.loads(SAISIE.read_text(encoding='utf-8'))
    assert payload['format'] == 'financyou-saisie/1'


def test_le_recit_est_lu_dans_la_saisie_et_le_calcul() -> None:
    from web_ui.example_story import example_story
    from web_ui.theme import fr_euros

    inputs = _inputs()
    results = _project(inputs, num_scenarios=100)
    sections = dict(example_story(inputs, results, lambda n: f"année {n}"))
    assert list(sections) == ["La situation", "Ce que cela pèse, année par année",
                              "Comment FinancYou y répond"]
    text = "\n".join(line for lines in sections.values() for line in lines)
    table = results['budget']['table']
    # Les montants viennent du budget calculé, pas d'un texte écrit à l'avance.
    sabbatical = inputs['work_changes'][0]['start_year']
    assert fr_euros(table.loc[sabbatical, 'free_savings']) in text
    purchase = inputs['properties'][0]['purchase_year']
    assert fr_euros(table.loc[purchase, 'free_savings']) in text
    assert f"{len(results['capital_timeline']['tranches'])} tranches" in text
    # Sans calcul, seule la situation est décrite.
    assert [title for title, _ in example_story(inputs, None, str)] == ["La situation"]
