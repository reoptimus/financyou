"""Départ à la retraite : âge légal par naissance, taux de remplacement DREES, IPC."""

import json
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from investment_calculator.modules import agent_household as ah
from investment_calculator.modules import retirement as rt
from investment_calculator.modules.consumption_units import load_consumption_scale
from investment_calculator.modules.household_budget import household_budget
from investment_calculator.tax_regime import load_regime

RULES = rt.load_retirement_rules("FR", 2026)
FR = load_regime("FR", 2026)
SCALE = load_consumption_scale()


def test_fr_2026_valide() -> None:
    assert RULES.status == "validated"


def test_brouillon_refuse_par_defaut(tmp_path: Path) -> None:
    doc = json.loads((rt.RULES_DIR / "fr-2026.json").read_text(encoding="utf-8"))
    doc["status"] = "draft"
    (tmp_path / "fr-2026.json").write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(rt.DraftRetirementRulesError, match="draft"):
        rt.load_retirement_rules("FR", 2026, rules_dir=tmp_path)
    assert rt.load_retirement_rules("FR", 2026, rules_dir=tmp_path,
                                    allow_draft=True).status == "draft"


@pytest.mark.parametrize("birth,age", [
    (date(1960, 5, 1), 62.0),
    (date(1961, 10, 1), 62.25),
    (date(1963, 6, 1), 62.75),
    (date(1964, 6, 1), 62.75),     # LFSS 2026 : 63 ans avant suspension
    (date(1965, 6, 1), 63.0),
    (date(1968, 6, 1), 63.75),
    (date(1969, 1, 1), 64.0),
    (date(1995, 1, 1), 64.0),
])
def test_age_legal(birth: date, age: float) -> None:
    assert RULES.legal_age(birth) == pytest.approx(age)


def test_age_legal_croissant_avec_la_naissance() -> None:
    ages = [RULES.legal_age(date(y, 6, 1)) for y in range(1950, 2000)]
    assert ages == sorted(ages)


def test_indice_des_prix() -> None:
    """Moyennes annuelles IPC base 2015 : 98,605 en 2012, 119,82 en 2024."""
    assert rt.price_ratio(2012, 2024) == pytest.approx(119.8208 / 98.605, rel=1e-6)
    with pytest.raises(KeyError, match="absent"):
        rt.price_ratio(2012, 2031)


@pytest.mark.parametrize("salary,sex,rate", [
    (1_800.0, "F", 0.7291),    # tranche 1 750-2 000, femmes toutes carrières
    (1_800.0, "M", 0.7758),
    (5_000.0, "M", 0.5990),    # au-delà de 4 000
    (900.0, "F", 0.8737),      # moins de 1 000
    (900.0, "M", 0.8913),      # case non publiée : tranche publiée la plus proche
])
def test_taux_de_remplacement(salary: float, sex: str, rate: float) -> None:
    assert rt.median_replacement_rate(salary, sex) == pytest.approx(rate, abs=1e-4)


def test_le_taux_baisse_avec_le_salaire() -> None:
    rates = [rt.median_replacement_rate(s, "M") for s in range(1_100, 6_000, 250)]
    assert rates == sorted(rates, reverse=True)


def _draw(seed: int, csp: str = "cadre") -> ah.AgentHousehold:
    return ah.draw_household(csp, np.random.default_rng(seed), FR, SCALE, income_growth=0.0,
                             retirement=RULES, reference_year=2026)


def test_retraite_sans_annee_de_reference() -> None:
    with pytest.raises(ValueError, match="reference_year"):
        ah.draw_household("cadre", np.random.default_rng(0), FR, SCALE, income_growth=0.0,
                          retirement=RULES)


@pytest.mark.parametrize("seed", range(30))
def test_foyer_avec_depart(seed: int) -> None:
    h = _draw(seed, "employe" if seed % 2 else "cadre")
    for e in h.earners:
        assert e.retirement_year is not None and e.replacement_rate is not None
        legal = RULES.legal_age(date(2026 - h.age, 7, 1))
        assert h.age + e.retirement_year >= legal
        assert e.retirement_year == max(1, int(np.ceil(legal - h.age)))
        assert 0.5 < e.replacement_rate < 1.0


def test_cadre_remplace_moins_que_employe() -> None:
    cadres = [e.replacement_rate for s in range(200) for e in _draw(s, "cadre").earners]
    employes = [e.replacement_rate for s in range(200) for e in _draw(s, "employe").earners]
    assert np.median(cadres) < np.median(employes)


def test_budget_avec_pension() -> None:
    """Le budget verse la pension = taux × salaire à partir de l'année de départ."""
    h = _draw(3)
    horizon = max(e.retirement_year or 0 for e in h.earners) + 2
    budget = household_budget(
        FR, h.earners, horizon=horizon, current_savings=h.current_savings, rent=0.0,
        dependent_years=[18 - a for a in h.child_ages], child_ages=list(h.child_ages),
        child_end_age=18, expenses_follow_income=False,
    )
    expected = sum(e.taxable_income * (e.replacement_rate or 0) for e in h.earners)
    assert budget["pensions"].iloc[-1] == pytest.approx(expected, rel=1e-9)
