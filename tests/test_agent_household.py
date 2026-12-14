"""Foyers représentatifs par CSP, branchés sur le budget du foyer."""

import numpy as np
import pytest

from investment_calculator.modules import agent_household as ah
from investment_calculator.modules.consumption_units import load_consumption_scale
from investment_calculator.modules.household_budget import household_budget
from investment_calculator.modules.household_tax import household_shares, income_tax_by_year
from investment_calculator.tax_regime import load_regime

FR = load_regime("FR", 2026)
SCALE = load_consumption_scale()


def _draw(csp: str, seed: int) -> ah.AgentHousehold:
    return ah.draw_household(csp, np.random.default_rng(seed), FR, SCALE, income_growth=0.0)


@pytest.mark.parametrize("disposable", [0.0, 15_000.0, 45_000.0, 250_000.0])
@pytest.mark.parametrize("adults,dependents", [(1, 0), (2, 2)])
def test_inversion_impot(disposable: float, adults: int, dependents: int) -> None:
    taxable = ah.taxable_from_disposable(FR, disposable, adults=adults, dependents=dependents)
    shares = household_shares(FR, adults=adults, dependents=dependents)
    tax = float(income_tax_by_year(FR, [taxable], [shares])[0])
    assert taxable - tax == pytest.approx(disposable, abs=0.01)


@pytest.mark.parametrize("csp", sorted(ah.SAVINGS_GROUP))
def test_foyer_coherent(csp: str) -> None:
    for seed in range(20):
        h = _draw(csp, seed)
        assert 25 <= h.age <= 64
        assert h.adults in (1, 2)
        assert len(h.earners) <= h.adults
        assert all(0 <= a <= min(17, h.age - 18) for a in h.child_ages)
        if h.household_type == "seul":
            assert not h.child_ages and h.adults == 1
        if h.household_type == "monoparental":
            assert h.child_ages
        assert h.current_savings < h.disposable_income
        assert h.net_wealth > 0


def test_taux_epargne_par_csp() -> None:
    """Épargne / revenu disponible = taux IF338 de la CSP (22 % cadres, 2 % employés)."""
    cadre, employe = _draw("cadre", 1), _draw("employe", 1)
    assert cadre.current_savings / cadre.disposable_income == pytest.approx(0.22)
    assert employe.current_savings / employe.disposable_income == pytest.approx(0.02)


def test_niveau_de_vie_median_retrouve() -> None:
    """Revenu disponible / UC : médiane des cadres ≈ 41 030 € (ERFS 2024)."""
    rng = np.random.default_rng(42)
    levels = [h.disposable_income / h.consumption_units
              for h in (ah.draw_household("cadre", rng, FR, SCALE, income_growth=0.0)
                        for _ in range(1000))]
    assert np.median(levels) == pytest.approx(41_030, rel=0.06)


def test_couples_et_enfants_presents() -> None:
    draws = [_draw("ouvrier", s) for s in range(400)]
    kinds = {h.household_type for h in draws}
    assert kinds == {"seul", "monoparental", "couple"}
    assert any(len(h.child_ages) >= 2 for h in draws)


@pytest.mark.parametrize("seed", range(10))
def test_branche_sur_le_budget(seed: int) -> None:
    """L'épargne libre de l'année 0 du budget égale l'épargne tirée."""
    h = _draw("profession_intermediaire", seed)
    budget = household_budget(
        FR, h.earners, horizon=5, current_savings=h.current_savings, rent=0.0,
        dependent_years=[18 - a for a in h.child_ages], child_ages=list(h.child_ages),
        child_end_age=18, expenses_follow_income=False,
    )
    assert budget["free_savings"].iloc[0] == pytest.approx(h.current_savings, abs=1.0)


def test_retraites_pas_encore_tires() -> None:
    with pytest.raises(NotImplementedError, match="retraités"):
        _draw("retraite_cadre", 0)


def test_duree_de_retraite_dernier_survivant() -> None:
    from investment_calculator.modules import agent_profiles as ap
    from investment_calculator.modules.retirement import load_retirement_rules
    rng = np.random.default_rng(7)
    for _ in range(20):
        h = ah.draw_household("cadre", rng, FR, SCALE, income_growth=0.0,
                              retirement=load_retirement_rules(), reference_year=2026)
        expected = max(ap.csp_life_expectancy("cadre", sex, h.age + e.retirement_year)
                       for sex, e in zip(h.earner_sexes, h.earners, strict=True))
        assert ah.retirement_duration(h) == max(1, round(expected))


def test_duree_de_retraite_sans_regles_refusee() -> None:
    with pytest.raises(ValueError, match="retirement"):
        ah.retirement_duration(_draw("cadre", 1))


def test_inactifs_exclus_et_declares() -> None:
    """Les inactifs ne sont pas tirés, et la lacune cite les chiffres des données."""
    import pandas as pd

    with pytest.raises(NotImplementedError, match="inactifs"):
        _draw("inactif", 0)
    assert ah.INACTIVE_GAP in ah.KNOWN_GAPS
    wealth = pd.read_csv(ah.ap.DATA_DIR / "patrimoine_csp_2021.csv").set_index("csp")
    holdings = pd.read_csv(ah.ap.DATA_DIR / "detention_actifs_csp_2021.csv").set_index("csp")
    cited = {
        "3,8 % des ménages": holdings.at["inactif", "share_households"] == 3.8,
        "médian de 4 800 €": wealth.at["inactif", "net_median"] == 4800,
        "moyen 66 600 €": wealth.at["inactif", "net_mean"] == 66600,
        "3,4 % détiennent des valeurs mobilières": holdings.at["inactif", "securities"] == 3.4,
        "16,9 % une assurance-vie": holdings.at["inactif", "life_insurance"] == 16.9,
    }
    for text, matches in cited.items():
        assert text in ah.INACTIVE_GAP
        assert matches, f"« {text} » ne correspond plus aux données"


def test_taux_epargne_65_ans() -> None:
    assert ah.saving_rate("Âge", "65 ans ou plus") == pytest.approx(0.08)
    with pytest.raises(KeyError, match="Groupes connus"):
        ah.saving_rate("Âge", "70 ans")


@pytest.mark.parametrize("csp", ["cadre", "employe", "ouvrier"])
@pytest.mark.parametrize("seed", range(3))
def test_ratio_retraite_cale_l_epargne(csp: str, seed: int) -> None:
    """Avec le ratio calé, l'épargne de la 1re année de retraite vaut 8 % du revenu."""
    from investment_calculator.modules.retirement import load_retirement_rules

    h = ah.draw_household(csp, np.random.default_rng(seed), FR, SCALE, income_growth=0.0,
                          retirement=load_retirement_rules(), reference_year=2026)
    retired = max(int(e.retirement_year or 0) for e in h.earners)
    kwargs = dict(horizon=100 - h.age, current_savings=h.current_savings, rent=0.0,
                  dependent_years=[18 - a for a in h.child_ages],
                  child_ages=list(h.child_ages), child_end_age=18,
                  expenses_follow_income=False)
    base = household_budget(FR, h.earners, **kwargs)
    ratio = ah.retirement_expenses_ratio(base, retired, 0.08)
    after = household_budget(FR, h.earners, retirement_expenses_ratio=ratio, **kwargs)
    row = after.iloc[retired]
    income = row["salaries"] + row["pensions"] - row["income_tax"]
    assert row["free_savings"] == pytest.approx(0.08 * income, rel=1e-9)
    assert (after["free_savings"].iloc[:retired] == base["free_savings"].iloc[:retired]).all()


def test_ratio_retraite_hors_budget() -> None:
    h = _draw("employe", 0)
    budget = household_budget(FR, h.earners, horizon=3, current_savings=h.current_savings,
                              rent=0.0, expenses_follow_income=False)
    with pytest.raises(ValueError, match="hors du budget"):
        ah.retirement_expenses_ratio(budget, 10, 0.08)
