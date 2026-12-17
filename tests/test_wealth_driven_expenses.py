"""
Dépenses qui suivent revenus et patrimoine : la règle C = a·Y + b·W du papier
FinancYou branchée dans le budget du foyer.

Les attendus sont recalculés à la main, ou comparés à
:func:`benchmark_consumption.simulate_rule`, la règle telle que le papier
l'utilise.
"""

from __future__ import annotations

import numpy as np
import pytest

from investment_calculator.modules.benchmark_consumption import simulate_rule
from investment_calculator.modules.household_budget import (
    Earner,
    WealthDrivenExpenses,
    household_budget,
)
from investment_calculator.tax_regime import load_regime

FR = load_regime("FR", 2026)
HORIZON = 25


def _couple() -> list[Earner]:
    return [Earner(48_000.0, 0.01, 15, 0.55), Earner(32_000.0, 0.005, 18, 0.6)]


def _budget(**kwargs):
    base = dict(horizon=HORIZON, current_expenses=40_000.0, rent=9_600.0,
                expenses_follow_income=False)
    base.update(kwargs)
    return household_budget(FR, _couple(), **base)


def test_l_annee_0_reste_celle_de_la_saisie() -> None:
    constant = _budget()
    driven = _budget(wealth_driven=WealthDrivenExpenses(0.013, 60_000.0))
    assert driven["expenses"].iloc[0] == pytest.approx(40_000.0)
    assert driven["free_savings"].iloc[0] == pytest.approx(constant["free_savings"].iloc[0])
    assert driven["expense_wealth"].iloc[0] == pytest.approx(60_000.0)
    # Les colonnes communes ne changent que par les dépenses et l'épargne.
    for column in ("salaries", "pensions", "income_tax", "rent", "loan_payments"):
        np.testing.assert_allclose(driven[column], constant[column])


def test_meme_trajectoire_que_la_regle_du_papier() -> None:
    # Sans loyer, crédit ni inflation, l'épargne libre est Y − C : le budget doit
    # redonner exactement la règle simulate_rule (rendement nul).
    b, w0 = 0.01, 80_000.0
    budget = household_budget(FR, _couple(), horizon=HORIZON, current_expenses=38_000.0,
                              rent=0.0, expenses_follow_income=False,
                              wealth_driven=WealthDrivenExpenses(b, w0))
    income = (budget["salaries"] + budget["pensions"] - budget["income_tax"]).to_numpy()
    a = 1.0 - (income[0] - 38_000.0) / income[0] - b * w0 / income[0]
    rule = simulate_rule(income, w0, income_propensity=a, wealth_propensity=b, return_rate=0.0)
    np.testing.assert_allclose(budget["expenses"], rule["consumption"])
    np.testing.assert_allclose(budget["free_savings"], rule["savings"])
    np.testing.assert_allclose(budget["expense_wealth"], rule["wealth"])


def test_calcul_a_la_main_avec_inflation_projets_et_loyer() -> None:
    b, w0, i = 0.037, 20_000.0, 0.02
    outflows = np.zeros(HORIZON + 1)
    outflows[3] = 15_000.0
    budget = _budget(inflation=i, wealth_driven=WealthDrivenExpenses(b, w0, tuple(outflows)))
    y = (budget["salaries"] + budget["pensions"] - budget["income_tax"]).to_numpy()
    before = y - budget["rent"].to_numpy()
    a = (40_000.0 - b * w0) / y[0]
    w, expected = w0, []
    for t in range(HORIZON + 1):
        assert budget["expense_wealth"].iloc[t] == pytest.approx(w)
        c = a * y[t] + b * max(w, 0.0)
        expected.append(c)
        w = w * (1 + i) + before[t] - c - outflows[t]
    np.testing.assert_allclose(budget["expenses"], expected)
    np.testing.assert_allclose(budget["free_savings"], before - np.array(expected))


def test_un_projet_paye_fait_baisser_les_depenses_qui_suivent() -> None:
    # Même a (même année 0) : seul le patrimoine diffère après le projet de l'année 4.
    outflows = np.zeros(HORIZON + 1)
    outflows[4] = 50_000.0
    without = _budget(wealth_driven=WealthDrivenExpenses(0.01, 100_000.0))
    paid = _budget(wealth_driven=WealthDrivenExpenses(0.01, 100_000.0, tuple(outflows)))
    np.testing.assert_allclose(paid["expenses"].iloc[:5], without["expenses"].iloc[:5])
    assert (paid["expenses"].iloc[5:] < without["expenses"].iloc[5:]).all()
    assert paid["expenses"].iloc[5] == pytest.approx(without["expenses"].iloc[5] - 500.0)


def test_b_nul_redonne_des_depenses_qui_suivent_le_revenu_disponible() -> None:
    budget = _budget(wealth_driven=WealthDrivenExpenses(0.0, 50_000.0))
    y = (budget["salaries"] + budget["pensions"] - budget["income_tax"]).to_numpy()
    np.testing.assert_allclose(budget["expenses"], 40_000.0 * y / y[0])


def test_les_unites_de_consommation_jouent_toujours() -> None:
    units = np.full(HORIZON + 1, 2.0)
    units[5:] = 2.3
    plain = _budget(wealth_driven=WealthDrivenExpenses(0.0, 0.0))
    with_child = _budget(wealth_driven=WealthDrivenExpenses(0.0, 0.0),
                         consumption_units=units.tolist())
    np.testing.assert_allclose(with_child["expenses"].iloc[:5], plain["expenses"].iloc[:5])
    np.testing.assert_allclose(with_child["expenses"].iloc[5],
                               plain["expenses"].iloc[5] * 2.3 / 2.0)


@pytest.mark.parametrize("other", [dict(expenses_follow_income=True),
                                   dict(retirement_expenses_ratio=0.8)])
def test_un_seul_choix_de_depenses(other) -> None:
    with pytest.raises(ValueError, match="un seul choix"):
        _budget(**other, wealth_driven=WealthDrivenExpenses(0.01, 0.0))


def test_patrimoine_qui_depasse_les_depenses_refuse() -> None:
    # b·W = 37 000 € > 30 000 € de dépenses : a serait négatif.
    with pytest.raises(ValueError, match="impossibles à caler.*constantes"):
        _budget(current_expenses=30_000.0,
                wealth_driven=WealthDrivenExpenses(0.037, 1_000_000.0))


def test_sorties_de_mauvaise_longueur_refusees() -> None:
    with pytest.raises(ValueError, match="une valeur par année"):
        _budget(wealth_driven=WealthDrivenExpenses(0.01, 0.0, (1.0, 2.0)))


@pytest.mark.parametrize("b", [-0.01, 1.5, float("nan")])
def test_propension_hors_domaine_refusee(b: float) -> None:
    with pytest.raises(ValueError, match="entre 0 et 1"):
        WealthDrivenExpenses(b, 0.0)
