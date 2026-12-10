"""
Projection jusqu'au décès : retraits et versements comparés en euros
d'aujourd'hui (ADR 0007, choix de seb du 2026-12-10, option 1).
"""

from __future__ import annotations

import numpy as np
import pytest

from investment_calculator.modules.capital_tranches import (
    Tranche,
    index_tranches,
    split_into_tranches,
)
from investment_calculator.modules.household_cash_flow import capital_curve
from web_ui.pipeline import build_profile_config, capital_timeline, run_projection

INFLATION = 0.02


def test_une_tranche_revalorisee_rend_son_montant_en_euros_du_retrait() -> None:
    [tranche] = index_tranches([Tranche(100.0, 2, 5, 10)], INFLATION)
    assert tranche.amount == pytest.approx(100.0 * 1.02 ** 2)
    assert tranche.due == pytest.approx(100.0 * 1.02 ** 5)
    [kept] = index_tranches([Tranche(100.0, 2, None, 10)], INFLATION)
    assert kept.due_amount is None


def test_sans_revalorisation_le_montant_du_est_le_montant_place() -> None:
    assert Tranche(100.0, 0, 3, 5).due == 100.0


def test_la_courbe_en_euros_d_aujourd_hui_deflate_chaque_flux() -> None:
    curve = capital_curve([], 2, 100.0, [102.0, -104.04], todays_euros_inflation=INFLATION)
    assert curve.tolist() == pytest.approx([100.0, 200.0, 100.0])


def test_les_tranches_revalorisees_reproduisent_les_flux_en_euros_courants() -> None:
    """Placé chaque année = épargne de l'année, dû chaque année = retrait de l'année."""
    flows = np.array([1_000.0, 1_000.0, 1_000.0, -800.0, -900.0, -1_000.0])
    real = capital_curve([], 5, flows[0], flows[1:].tolist(), todays_euros_inflation=INFLATION)
    tranches = index_tranches(split_into_tranches(real), INFLATION)
    for year in range(6):
        placed = sum(t.amount for t in tranches if t.start_year == year)
        due = sum(t.due for t in tranches if t.withdrawal_year == year)
        assert placed - due == pytest.approx(flows[year])


def test_un_retrait_couvert_en_euros_d_aujourd_hui_mais_pas_en_courants() -> None:
    # 100 versés, puis 101 retirés un an plus tard avec 2 % d'inflation :
    # refusé en euros courants, financé en euros d'aujourd'hui (99,02).
    flows = [100.0, -101.0, 0.0]
    assert capital_timeline(flows, projects=[], available_savings=0.0)['reason'] is not None
    real = capital_timeline(flows, projects=[], available_savings=0.0,
                            todays_euros_inflation=INFLATION)
    assert real['reason'] is None and real['unit'] == 'today'


FORM = {'age': 45, 'retirement_age': 60, 'couple': True, 'annual_income': 65_000.0,
        'annual_expenses': None, 'max_equity': None, 'min_bond': None, 'holdings': []}
BUDGET = {
    'earners': [
        {'taxable_income': 40_000.0, 'annual_growth': 0.0, 'retirement_year': 15,
         'replacement_rate': 0.6},
        {'taxable_income': 25_000.0, 'annual_growth': 0.0, 'retirement_year': 15,
         'replacement_rate': 0.5},
    ],
    'rent': 0.0, 'dependent_years': [], 'loans': [], 'expenses_follow_income': False,
    'current_expenses': 42_000.0,
}


def test_jusqu_au_deces_les_retraits_sont_les_deficits_du_budget() -> None:
    results = run_projection(build_profile_config({**FORM, 'death_age': 90}),
                             num_scenarios=20, catalog_id='fr-2026', risk_aversion=5.0,
                             couple=True, budget=BUDGET)
    free = results['budget']['table']['free_savings']
    assert results['capital_timeline']['unit'] == 'today'
    withdrawals = {w['year']: w['amount'] for w in
                   results['plan']['statistics']['withdrawals']}
    deficits = {int(y): -float(v) for y, v in free.items() if v < 0}
    assert withdrawals.keys() == deficits.keys()
    for year, amount in deficits.items():
        assert withdrawals[year] == pytest.approx(amount)


def test_sans_age_de_deces_la_courbe_reste_en_euros_courants() -> None:
    results = run_projection(build_profile_config(FORM), num_scenarios=10,
                             catalog_id='fr-2026', risk_aversion=5.0, couple=True,
                             budget=BUDGET)
    assert results['capital_timeline']['unit'] == 'current'
