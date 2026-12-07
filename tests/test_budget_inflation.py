"""
Budget en euros de chaque année (ADR 0005) : la saisie est en euros
d'aujourd'hui, revenus, dépenses, loyer et biens suivent l'inflation, les
crédits restent fixes, barème et seuils sont revalorisés comme les prix.
"""

from __future__ import annotations

import numpy as np
import pytest

from investment_calculator.modules.household_budget import Earner, household_budget
from investment_calculator.modules.household_loans import Loan
from investment_calculator.modules.rental_property import (
    RentalProperty,
    in_current_euros,
    loan_annuity,
    property_flows,
)
from investment_calculator.tax_regime import load_regime

FR = load_regime("FR", 2026)
HORIZON = 12
INFLATION = 0.025
LEVEL = (1 + INFLATION) ** np.arange(HORIZON + 1)
FLAT = RentalProperty(
    name="Studio", price=150_000.0, down_payment=30_000.0, loan_rate=0.035, loan_years=15,
    gross_yield=0.045, collected_share=0.9, annual_charges=1_500.0, rent_growth=0.0,
    purchase_year=3, market_value=140_000.0,
)


def _budget(inflation: float, **kwargs: object) -> dict:
    earners = [Earner(55_000.0, 0.01, retirement_year=8, replacement_rate=0.6),
               Earner(30_000.0, 0.0)]
    table = household_budget(
        FR, earners, horizon=HORIZON, current_expenses=40_000.0, rent=10_800.0,
        dependent_years=[10], expenses_follow_income=False, inflation=inflation,
        **kwargs,  # type: ignore[arg-type]
    )
    return {column: table[column].to_numpy() for column in table.columns}


def test_sans_inflation_rien_ne_change() -> None:
    explicit = _budget(0.0)
    earners = [Earner(55_000.0, 0.01, retirement_year=8, replacement_rate=0.6),
               Earner(30_000.0, 0.0)]
    default = household_budget(
        FR, earners, horizon=HORIZON, current_expenses=40_000.0, rent=10_800.0,
        dependent_years=[10], expenses_follow_income=False,
    )
    for column, values in explicit.items():
        np.testing.assert_allclose(values, default[column].to_numpy())


def test_sans_credit_tout_le_budget_suit_les_prix() -> None:
    # Barème et seuils revalorisés comme les prix : en euros d'aujourd'hui, le
    # budget est celui d'une inflation nulle, impôt compris, année par année.
    real = _budget(0.0)
    nominal = _budget(INFLATION)
    for column, values in real.items():
        np.testing.assert_allclose(nominal[column], values * LEVEL, err_msg=column)


def test_la_hausse_saisie_s_ajoute_a_l_inflation() -> None:
    nominal = _budget(INFLATION)
    # Adulte 1 jusqu'à sa retraite (année 8), adulte 2 tout l'horizon.
    expected = 55_000.0 * 1.01 ** 5 * LEVEL[5] + 30_000.0 * LEVEL[5]
    assert nominal['salaries'][5] == pytest.approx(expected)
    # La pension suit ensuite l'inflation : son pouvoir d'achat reste le même.
    pension = nominal['pensions'][8:] / LEVEL[8:]
    np.testing.assert_allclose(pension, pension[0])


def test_un_credit_reste_fixe_en_euros() -> None:
    loan = Loan("Voiture", 6_000.0, 0.04, 5)
    nominal = _budget(INFLATION, loans=[loan])
    np.testing.assert_allclose(nominal['loan_payments'][:5], 6_000.0)
    # Son poids réel diminue : l'épargne libre gagne par rapport à un crédit indexé.
    real = _budget(0.0, loans=[loan])
    assert (nominal['free_savings'][1:5] > real['free_savings'][1:5] * LEVEL[1:5]).all()


def test_un_bien_s_achete_en_euros_de_son_annee() -> None:
    nominal = in_current_euros(FLAT, INFLATION)
    factor = LEVEL[3]
    assert nominal.price == pytest.approx(150_000.0 * factor)
    assert nominal.down_payment == pytest.approx(30_000.0 * factor)
    assert nominal.market_value == pytest.approx(140_000.0 * factor)
    flows = property_flows(nominal, HORIZON)
    # L'emprunt est fixé à l'achat : annuités constantes en euros.
    annuity = loan_annuity(120_000.0 * factor, 0.035, 15)
    paid = (flows['interest'] + flows['principal']).to_numpy()[3:]
    np.testing.assert_allclose(paid, annuity)
    # Le loyer suit l'inflation (hausse saisie nulle).
    rent = flows['collected_rent'].to_numpy()[3:]
    np.testing.assert_allclose(rent / LEVEL[3:], 150_000.0 * 0.045 * 0.9)
    budget = _budget(INFLATION, properties=[FLAT])
    assert budget['down_payments'][3] == pytest.approx(30_000.0 * factor)


def test_une_inflation_invalide_est_refusee() -> None:
    with pytest.raises(ValueError, match="supérieur à −100 %"):
        _budget(-1.0)
    with pytest.raises(ValueError, match="supérieur à −100 %"):
        in_current_euros(FLAT, float('nan'))
