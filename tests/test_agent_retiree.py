"""Foyers retraités simulés comme anciens actifs de leur CSP."""

import numpy as np
import pytest

from investment_calculator.modules import agent_retiree as ar
from investment_calculator.modules.consumption_units import load_consumption_scale
from investment_calculator.modules.household_budget import household_budget
from investment_calculator.modules.household_tax import household_shares, income_tax_by_year
from investment_calculator.modules.retirement import load_retirement_rules
from investment_calculator.tax_regime import load_regime

FR = load_regime("FR", 2026)
SCALE = load_consumption_scale()
RULES = load_retirement_rules()


def _draw(csp: str, seed: int, growth: float = 0.0) -> ar.RetireeDraw:
    return ar.draw_retiree_detailed(csp, np.random.default_rng(seed), FR, SCALE,
                                    retirement=RULES, reference_year=2024,
                                    income_growth=growth)


@pytest.mark.parametrize("csp", sorted(ar.FORMER_CSP))
def test_retraite_coherent(csp: str) -> None:
    for seed in range(20):
        d = _draw(csp, seed)
        h = d.household
        assert d.former_csp in ar.FORMER_CSP[csp]
        assert 65 <= h.age <= 104
        assert h.household_type in ("seul", "couple")
        assert len(h.earners) == h.adults and not h.child_ages
        assert all(e.retirement_year == 0 and e.annual_growth == 0.0 for e in h.earners)
        assert all(0.4 < (e.replacement_rate or 0) < 1.0 for e in h.earners)
        assert d.years_retired >= 1
        assert 0 < h.disposable_income < d.last_active_disposable
        assert h.net_wealth > 0


def test_revenu_disponible_pensions_moins_impot() -> None:
    h = _draw("retraite_cadre", 3).household
    pensions = sum(e.taxable_income * (e.replacement_rate or 0) for e in h.earners)
    shares = household_shares(FR, adults=h.adults, dependents=0)
    tax = float(income_tax_by_year(FR, [pensions], [shares])[0])
    assert h.disposable_income == pytest.approx(pensions - tax)


def test_epargne_taux_retraites_if338() -> None:
    h = _draw("retraite_autre_salarie", 5).household
    assert h.current_savings / h.disposable_income == pytest.approx(0.06)


def test_croissance_abaisse_le_dernier_salaire() -> None:
    """Même graine : un revenu qui croît de 1 %/an était plus bas au départ."""
    flat, growing = _draw("retraite_cadre", 7), _draw("retraite_cadre", 7, growth=0.01)
    assert growing.years_retired == flat.years_retired
    ratio = growing.household.earners[0].taxable_income / flat.household.earners[0].taxable_income
    assert ratio == pytest.approx(1.01 ** -flat.years_retired)


def test_budget_du_retraite() -> None:
    h = _draw("retraite_autre_salarie", 11).household
    budget = household_budget(FR, h.earners, horizon=5, current_savings=h.current_savings,
                              rent=0.0, dependent_years=[], expenses_follow_income=False)
    assert budget["salaries"].sum() == 0.0
    assert budget["free_savings"].iloc[0] == pytest.approx(h.current_savings, abs=1.0)


def test_csp_inconnue() -> None:
    with pytest.raises(KeyError, match="retraite_cadre"):
        _draw("cadre", 0)


def test_niveau_de_vie_par_ancienne_csp_ordonne() -> None:
    rng = np.random.default_rng(42)

    def mean_level(csp: str) -> float:
        hs = [ar.draw_retiree(csp, rng, FR, SCALE, retirement=RULES, reference_year=2024,
                              income_growth=0.0) for _ in range(400)]
        return float(np.mean([h.disposable_income / h.consumption_units for h in hs]))

    assert mean_level("retraite_cadre") > mean_level("retraite_autre_salarie")


def test_rendement_courant_cor_2021() -> None:
    assert ar.capital_income_yield() == pytest.approx(4707 / 267_300)


def test_niveau_de_vie_inclut_le_patrimoine() -> None:
    d = _draw("retraite_cadre", 13)
    h = d.household
    assert d.capital_income == pytest.approx(ar.capital_income_yield() * h.net_wealth)
    assert d.living_standard == pytest.approx(
        (h.disposable_income + d.capital_income) / h.consumption_units)
