"""
Budget du foyer : comparaison à la traduction fidèle du R
(``tests/reference_r/chrono_flux.py``), calcul à la main, et limites.
"""

from __future__ import annotations

import logging

import numpy as np
import pytest

from investment_calculator.modules.consumption_units import (
    household_units,
    load_consumption_scale,
)
from investment_calculator.modules.household_budget import (
    Earner,
    FutureChild,
    WorkChange,
    earner_income,
    household_budget,
)
from investment_calculator.modules.household_loans import Loan
from investment_calculator.tax_regime import load_regime
from tests.reference_r.chrono_flux import r_expenses, r_free_savings, r_salary
from tests.reference_r.imp_ir import r_household_ir

FR = load_regime("FR", 2026)
TAB_IR = [(float(b["lower"]), float(b["rate"])) for b in FR.document["income_tax"]["brackets"]]
HORIZON = 19  # le R couvre 20 années


def _couple() -> list[Earner]:
    return [Earner(42_000.0, 0.015, 12, 0.55), Earner(30_000.0, 0.01, 15, 0.6)]


@pytest.mark.parametrize("follow", [False, True])
def test_same_budget_as_r_for_a_couple_without_children(follow: bool) -> None:
    loan = Loan("résidence", 11_000.0, 0.02, 14)
    ours = household_budget(FR, _couple(), horizon=HORIZON, current_savings=9_000.0, rent=0.0,
                            loans=[loan], expenses_follow_income=follow)
    sal = r_salary(42_000.0, 0.015, 20, 12, 0.55) + r_salary(30_000.0, 0.01, 20, 15, 0.6)
    tax, _ = r_household_ir(sal, np.full(20, 2.0), TAB_IR)
    annuites = (ours["loan_payments"]).to_numpy()  # crédit vérifié en 7a
    expenses = r_expenses(sal, tax, 0.0, annuites, 9_000.0, np.full(20, 1.5), 0 if follow else 1)
    np.testing.assert_allclose(ours["salaries"] + ours["pensions"], sal)
    np.testing.assert_allclose(ours["income_tax"], tax)
    np.testing.assert_allclose(ours["expenses"], expenses)
    np.testing.assert_allclose(
        ours["free_savings"], r_free_savings(sal, tax, 0.0, annuites, expenses)
    )
    # L'épargne de l'année 0 est celle déclarée.
    assert ours["free_savings"].iloc[0] == pytest.approx(9_000.0)


@pytest.mark.parametrize("follow", [False, True])
def test_l_epargne_decoule_des_depenses_saisies(follow: bool) -> None:
    # Saisir les dépenses ou l'épargne qui leur correspond donne le même budget :
    # l'épargne n'est que la conséquence des revenus et des dépenses.
    loan = Loan("résidence", 11_000.0, 0.02, 14)
    kwargs = dict(horizon=HORIZON, rent=0.0, loans=[loan], expenses_follow_income=follow)
    from_savings = household_budget(FR, _couple(), current_savings=9_000.0, **kwargs)
    expenses_0 = float(from_savings["expenses"].iloc[0])
    from_expenses = household_budget(FR, _couple(), current_expenses=expenses_0, **kwargs)
    np.testing.assert_allclose(from_expenses.to_numpy(), from_savings.to_numpy())
    # À la main : revenus moins impôt, annuité et dépenses de l'année 0.
    row = from_expenses.iloc[0]
    assert row["free_savings"] == pytest.approx(
        row["salaries"] + row["pensions"] - row["income_tax"] - 11_000.0 - expenses_0
    )


def test_des_depenses_superieures_aux_revenus_donnent_une_epargne_negative() -> None:
    table = household_budget(FR, _couple(), horizon=3, current_expenses=80_000.0, rent=0.0,
                             expenses_follow_income=False)
    assert (table["free_savings"] < 0).all()


@pytest.mark.parametrize("kwargs", [{}, {"current_savings": 1.0, "current_expenses": 1.0},
                                    {"current_expenses": -1.0}])
def test_depenses_ou_epargne_actuelles_une_et_une_seule(kwargs: dict) -> None:
    with pytest.raises(ValueError, match="dépenses courantes|Dépenses courantes"):
        household_budget(FR, _couple(), horizon=3, rent=0.0, expenses_follow_income=False,
                         **kwargs)


def test_retirement_by_hand() -> None:
    salary, pension = earner_income(Earner(40_000.0, 0.02, 2, 0.5), 3)
    np.testing.assert_allclose(salary, [40_000.0, 40_800.0, 0.0, 0.0])
    np.testing.assert_allclose(pension, [0.0, 0.0, 20_808.0, 20_808.0])


def test_renter_single_by_hand() -> None:
    single = Earner(30_000.0, 0.0)
    budget = household_budget(FR, [single], horizon=2, current_savings=2_000.0, rent=9_000.0,
                              expenses_follow_income=False)
    tax = FR.income_tax_due(30_000.0)
    np.testing.assert_allclose(budget["expenses"], 30_000.0 - tax - 9_000.0 - 2_000.0)
    np.testing.assert_allclose(budget["free_savings"], 2_000.0)


def test_children_lower_the_tax_and_raise_savings() -> None:
    with_children = household_budget(FR, _couple(), horizon=5, current_savings=5_000.0,
                                     rent=0.0, dependent_years=[3, 6],
                                     expenses_follow_income=False)
    tax_year_4 = FR.income_tax_due(
        with_children["salaries"].iloc[4], shares=2.5, dependent_shares=0.5
    )
    assert with_children["income_tax"].iloc[4] == pytest.approx(tax_year_4)
    # Quand un enfant part, l'impôt monte et l'épargne libre baisse (dépenses
    # inchangées, voir KNOWN_GAPS).
    assert with_children["free_savings"].iloc[3] < with_children["free_savings"].iloc[2]


def test_savings_above_income_is_refused() -> None:
    with pytest.raises(ValueError, match="dépenses seraient négatives"):
        household_budget(FR, [Earner(20_000.0, 0.0)], horizon=3, current_savings=25_000.0,
                         rent=0.0, expenses_follow_income=False)


def test_negative_free_savings_is_reported(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        budget = household_budget(FR, [Earner(40_000.0, 0.0, 1, 0.3)], horizon=3,
                                  current_savings=1_000.0, rent=0.0,
                                  expenses_follow_income=False)
    assert budget["free_savings"].iloc[1] < 0
    assert "Épargne libre négative" in caplog.text


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [({"taxable_income": -1.0}, "Revenu imposable"), ({"annual_growth": -1.0}, "Évolution"),
     ({"retirement_year": 5}, "taux de remplacement"), ({"retirement_year": -1,
                                                       "replacement_rate": 0.5}, "à venir")],
)
def test_invalid_earner_is_refused(kwargs: dict[str, object], message: str) -> None:
    fields: dict[str, object] = {"taxable_income": 1.0, "annual_growth": 0.0}
    fields.update(kwargs)
    with pytest.raises(ValueError, match=message):
        Earner(**fields)  # type: ignore[arg-type]


def test_household_size_is_checked() -> None:
    with pytest.raises(ValueError, match="1 ou 2"):
        household_budget(FR, [], horizon=3, current_savings=0.0, rent=0.0,
                         expenses_follow_income=False)


def test_part_time_by_hand() -> None:
    change = WorkChange(start_year=1, years=2, worked_share=0.8)
    salary, pension = earner_income(Earner(40_000.0, 0.0, 4, 0.5, (change,)), 4)
    np.testing.assert_allclose(salary, [40_000.0, 32_000.0, 32_000.0, 40_000.0, 0.0])
    # La pension reste calculée à temps plein (voir KNOWN_GAPS).
    np.testing.assert_allclose(pension, [0.0, 0.0, 0.0, 0.0, 20_000.0])


def test_leave_lowers_free_savings_but_not_expenses() -> None:
    leave = WorkChange(start_year=2, years=1, worked_share=0.0)
    base = household_budget(FR, _couple(), horizon=4, current_savings=5_000.0, rent=0.0,
                            expenses_follow_income=False)
    earners = [_couple()[0], Earner(30_000.0, 0.01, 15, 0.6, (leave,))]
    ours = household_budget(FR, earners, horizon=4, current_savings=5_000.0, rent=0.0,
                            expenses_follow_income=False)
    # Les dépenses viennent de la situation déclarée, inchangée.
    np.testing.assert_allclose(ours["expenses"], base["expenses"])
    lost = base["salaries"].iloc[2] - ours["salaries"].iloc[2]
    assert lost == pytest.approx(30_000.0 * 1.01**2)
    saved_tax = base["income_tax"].iloc[2] - ours["income_tax"].iloc[2]
    assert ours["free_savings"].iloc[2] == pytest.approx(
        base["free_savings"].iloc[2] - lost + saved_tax
    )
    np.testing.assert_allclose(ours["free_savings"].drop(2), base["free_savings"].drop(2))


@pytest.mark.parametrize("args", [(-1, 1, 0.5), (0, 0, 0.5), (0, 1, 1.2), (0, 1, -0.1)])
def test_invalid_work_change_is_refused(args: tuple[int, int, float]) -> None:
    with pytest.raises(ValueError, match="saisissez|donnez"):
        WorkChange(*args)


def test_future_child_adds_a_share_and_its_consumption_units() -> None:
    scale = load_consumption_scale()
    units = household_units(scale, adults=2, child_ages=[-2], end_age=3, horizon=6)
    np.testing.assert_allclose(units, [1.5, 1.5, 1.8, 1.8, 1.8, 1.5, 1.5])
    child = FutureChild(arrival_year=2, dependent_years=3)
    base = household_budget(FR, _couple(), horizon=6, current_savings=5_000.0, rent=0.0,
                            expenses_follow_income=False)
    ours = household_budget(FR, _couple(), horizon=6, current_savings=5_000.0, rent=0.0,
                            future_children=[child], consumption_units=units,
                            expenses_follow_income=False)
    # Dépenses par unité de consommation : celles de l'année 0, pour 1,5 UC.
    np.testing.assert_allclose(ours["expenses"], base["expenses"] * units / 1.5)
    for year in (2, 3, 4):
        tax = FR.income_tax_due(ours["salaries"].iloc[year], shares=2.5, dependent_shares=0.5)
        assert ours["income_tax"].iloc[year] == pytest.approx(tax)
    np.testing.assert_allclose(ours["income_tax"].drop([2, 3, 4]),
                               base["income_tax"].drop([2, 3, 4]))
    assert ours["free_savings"].iloc[0] == pytest.approx(5_000.0)


def test_a_child_costs_more_from_14_and_nothing_once_independent() -> None:
    units = household_units(load_consumption_scale(), adults=1, child_ages=[12], end_age=16,
                            horizon=5)
    np.testing.assert_allclose(units, [1.3, 1.3, 1.5, 1.5, 1.0, 1.0])


@pytest.mark.parametrize("follow", [False, True])
def test_expenses_follow_consumption_units_as_in_r(follow: bool) -> None:
    # Mêmes unités de consommation passées au R et au portage : enfant de 12 ans
    # à charge jusqu'à 20 ans (le R comptait à part l'échelle d'Oxford).
    units = household_units(load_consumption_scale(), adults=2, child_ages=[12], end_age=20,
                            horizon=HORIZON)
    ours = household_budget(FR, _couple(), horizon=HORIZON, current_savings=9_000.0,
                            rent=0.0, consumption_units=units, expenses_follow_income=follow)
    sal = r_salary(42_000.0, 0.015, 20, 12, 0.55) + r_salary(30_000.0, 0.01, 20, 15, 0.6)
    tax = ours["income_tax"].to_numpy()
    expenses = r_expenses(sal, tax, 0.0, np.zeros(20), 9_000.0, units, 0 if follow else 1)
    np.testing.assert_allclose(ours["expenses"], expenses)


def test_invalid_future_child_is_refused() -> None:
    with pytest.raises(ValueError, match="au moins un an à charge"):
        FutureChild(arrival_year=1, dependent_years=0)
    with pytest.raises(ValueError, match="dans un an au moins"):
        FutureChild(arrival_year=0, dependent_years=18)


def test_units_of_the_wrong_length_are_refused() -> None:
    with pytest.raises(ValueError, match="une valeur positive par année"):
        household_budget(FR, _couple(), horizon=3, current_savings=0.0, rent=0.0,
                         consumption_units=[1.5, 1.5], expenses_follow_income=False)


def test_childcare_credit_is_refunded_and_schooling_only_cancels_tax() -> None:
    low = [Earner(14_000.0, 0.0)]
    kwargs = dict(horizon=2, current_savings=0.0, rent=0.0, expenses_follow_income=False)
    without = household_budget(FR, low, dependent_years=[10], **kwargs)
    ours = household_budget(FR, low, dependent_years=[10], child_ages=[4], child_end_age=14,
                            childcare_cost=4_000.0, **kwargs)
    # Crédit restitué même sans impôt dû : 50 % de 3 500 €.
    assert without["income_tax"].iloc[0] == pytest.approx(0.0)
    assert ours["income_tax"].iloc[0] == pytest.approx(-1_750.0)
    # L'année 0 reste celle déclarée : le crédit est déjà dans l'épargne actuelle.
    assert ours["free_savings"].iloc[0] == pytest.approx(0.0)
