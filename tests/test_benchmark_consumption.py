"""Règle de consommation de comparaison, calée sur les agents FinancYou."""

import json
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from investment_calculator.modules import agent_household as ah
from investment_calculator.modules import benchmark_consumption as bc
from investment_calculator.modules.consumption_units import load_consumption_scale
from investment_calculator.modules.household_budget import household_budget
from investment_calculator.modules.retirement import load_retirement_rules
from investment_calculator.tax_regime import load_regime

FR = load_regime("FR", 2026)
SCALE = load_consumption_scale()
RULES = load_retirement_rules("FR", 2026)
# Valeurs d'essai pour les tests seulement, pas des hypothèses du modèle.
B_TEST, R_TEST = 0.02, 0.0


def test_calage_redonne_l_epargne() -> None:
    a = bc.calibrate_income_propensity(40_000, 4_000, 100_000, B_TEST)
    assert 40_000 - (a * 40_000 + B_TEST * 100_000) == pytest.approx(4_000)


def test_calage_impossible() -> None:
    with pytest.raises(ValueError, match="hors de"):
        bc.calibrate_income_propensity(30_000, 3_000, 2_000_000, 0.05)


def test_trajectoire_comptable() -> None:
    df = bc.simulate_rule([30_000.0] * 5, 50_000, income_propensity=0.9,
                          wealth_propensity=0.04, return_rate=0.02)
    for t in range(4):
        assert df["wealth"][t + 1] == pytest.approx(df["wealth"][t] * 1.02 + df["savings"][t])
    assert df["consumption"][0] == pytest.approx(0.9 * 30_000 + 0.04 * 50_000)


@pytest.mark.parametrize("seed", range(5))
def test_meme_point_de_depart_que_financyou(seed: int) -> None:
    """L'année 0, la règle et le budget FinancYou épargnent le même montant."""
    h = ah.draw_household("profession_intermediaire", np.random.default_rng(seed), FR, SCALE,
                          income_growth=0.0, retirement=RULES, reference_year=2026)
    budget = household_budget(
        FR, h.earners, horizon=40, current_savings=h.current_savings, rent=0.0,
        dependent_years=[18 - a for a in h.child_ages], child_ages=list(h.child_ages),
        child_end_age=18, expenses_follow_income=False,
    )
    income = (budget["salaries"] + budget["pensions"] - budget["income_tax"]).to_numpy()
    a = bc.calibrate_income_propensity(income[0], h.current_savings, h.net_wealth, B_TEST)
    rule = bc.simulate_rule(income, h.net_wealth, income_propensity=a,
                            wealth_propensity=B_TEST, return_rate=R_TEST)
    assert rule["savings"][0] == pytest.approx(budget["free_savings"].iloc[0], abs=1.0)


# Valeurs d'essai pour les tests seulement, pas des hypothèses du modèle.
GAMMA_TEST, BETA_TEST = 2.0, 0.97


def test_cycle_de_vie_epuise_le_patrimoine() -> None:
    y = [30_000.0] * 30 + [18_000.0] * 20
    df = bc.lifecycle_consumption(y, 50_000, risk_aversion=GAMMA_TEST,
                                  discount_factor=BETA_TEST, return_rate=0.02)
    final = df["wealth"].iloc[-1] + df["savings"].iloc[-1]
    assert final == pytest.approx(0.0, abs=1e-4)


def test_cycle_de_vie_euler() -> None:
    df = bc.lifecycle_consumption([30_000.0] * 10, 0.0, risk_aversion=GAMMA_TEST,
                                  discount_factor=BETA_TEST, return_rate=0.02)
    ratio = df["consumption"][1] / df["consumption"][0]
    assert ratio == pytest.approx((BETA_TEST * 1.02) ** (1 / GAMMA_TEST))


def test_cycle_de_vie_lisse_la_retraite() -> None:
    """Revenu en baisse à la retraite : le ménage épargne avant, désépargne après."""
    y = [30_000.0] * 30 + [15_000.0] * 20
    df = bc.lifecycle_consumption(y, 0.0, risk_aversion=GAMMA_TEST, discount_factor=1 / 1.02,
                                  return_rate=0.02)
    assert df["consumption"].std() < 1e-6 * df["consumption"].mean()
    assert (df["savings"][:30] > 0).all() and (df["savings"][30:] < 0).all()


def test_cycle_de_vie_survie_rend_impatient() -> None:
    y = [30_000.0] * 40
    full = bc.lifecycle_consumption(y, 0.0, risk_aversion=GAMMA_TEST, discount_factor=BETA_TEST,
                                    return_rate=0.02)
    s = np.cumprod([1.0] + [0.99] * 39)
    mortal = bc.lifecycle_consumption(y, 0.0, risk_aversion=GAMMA_TEST,
                                      discount_factor=BETA_TEST, return_rate=0.02, survival=s)
    assert mortal["consumption"][0] > full["consumption"][0]


@pytest.mark.parametrize("kwargs", [{"risk_aversion": 0.0}, {"discount_factor": 1.2},
                                    {"return_rate": -1.0}])
def test_cycle_de_vie_parametres_invalides(kwargs: dict[str, float]) -> None:
    args = {"risk_aversion": GAMMA_TEST, "discount_factor": BETA_TEST, "return_rate": 0.02}
    args.update(kwargs)
    with pytest.raises(ValueError):
        bc.lifecycle_consumption([30_000.0] * 5, 0.0, **args)


def test_preferences_brouillon_refusees(tmp_path: Path) -> None:
    src = bc.LITERATURE_DIR
    doc = json.loads((src / bc.PREFERENCES_FILE).read_text(encoding="utf-8"))
    doc["status"] = "draft"
    (tmp_path / bc.PREFERENCES_FILE).write_text(json.dumps(doc), encoding="utf-8")
    shutil.copy(src / doc["source_table"], tmp_path / doc["source_table"])
    with pytest.raises(bc.DraftPreferencesError):
        bc.lifecycle_preferences("cadre", literature_dir=tmp_path)
    assert bc.lifecycle_preferences("cadre", literature_dir=tmp_path,
                                    allow_draft=True).risk_aversion == 4.26


def test_preferences_validees_chargees_sans_drapeau() -> None:
    assert bc.lifecycle_preferences("employe").source_group == "high_school"


def test_preferences_cagetti_tableau_2() -> None:
    p = bc.lifecycle_preferences("cadre")
    assert (p.discount_factor, p.risk_aversion, p.return_rate) == (0.989, 4.26, 0.03)
    q = bc.lifecycle_preferences("ouvrier")
    assert (q.discount_factor, q.risk_aversion) == (0.948, 2.74)


def test_preferences_inactif_sans_groupe() -> None:
    with pytest.raises(KeyError, match="known_gaps"):
        bc.lifecycle_preferences("inactif")


def test_preferences_couvrent_les_csp_actives() -> None:
    for csp in ("agriculteur", "artisan_commercant", "profession_liberale", "cadre",
                "profession_intermediaire", "employe", "ouvrier"):
        p = bc.lifecycle_preferences(csp)
        df = bc.lifecycle_consumption([30_000.0] * 40, 10_000.0,
                                      risk_aversion=p.risk_aversion,
                                      discount_factor=p.discount_factor,
                                      return_rate=p.return_rate)
        assert (df["consumption"] > 0).all()


@pytest.mark.parametrize("wealth,b", [(0.0, 0.037), (100_000.0, 0.037), (200_000.0, 0.013),
                                      (400_000.0, 0.010), (5_000_000.0, 0.006)])
def test_b_selon_le_rang_de_patrimoine(wealth: float, b: float) -> None:
    """Arrondel et al. (2015), tableau 4 A ; médiane 124 800 €, D9 633 200 € (2021)."""
    assert bc.wealth_propensity_by_rank(wealth) == b


def test_bornes_de_centile_lues_dans_la_loi_de_patrimoine() -> None:
    from investment_calculator.modules import agent_profiles as ap

    assert ap.wealth_quantile("ensemble", 0.5) == pytest.approx(124_800)
    assert ap.wealth_quantile("ensemble", 0.9) == pytest.approx(633_200)
    assert 124_800 < ap.wealth_quantile("ensemble", 0.7) < 633_200
    assert bc.wealth_propensity_by_rank(ap.wealth_quantile("ensemble", 0.7) - 1) == 0.013
    assert bc.wealth_propensity_by_rank(ap.wealth_quantile("ensemble", 0.7) + 1) == 0.010


# --- Contrainte d'emprunt (W ≥ 0) ---

def _lc(y: list[float], w0: float = 0.0, beta: float = BETA_TEST, r: float = 0.02,
        **kw: object) -> pd.DataFrame:
    return bc.lifecycle_consumption(y, w0, risk_aversion=GAMMA_TEST, discount_factor=beta,
                                    return_rate=r, **kw)  # type: ignore[arg-type]


def test_contrainte_sans_effet_si_jamais_debiteur() -> None:
    """Revenu en baisse à la retraite, ménage patient : il n'emprunte jamais."""
    y = [30_000.0] * 30 + [15_000.0] * 20
    free, tied = _lc(y, beta=1 / 1.02), _lc(y, beta=1 / 1.02, no_borrowing=True)
    assert (free["wealth"] >= 0).all()
    np.testing.assert_allclose(tied["consumption"], free["consumption"], rtol=1e-12)


def test_contrainte_revenu_croissant() -> None:
    """Revenu croissant : libre, le ménage s'endette ; contraint, jamais."""
    y = list(np.linspace(15_000.0, 45_000.0, 30)) + [20_000.0] * 15
    free, tied = _lc(y), _lc(y, no_borrowing=True)
    assert free["wealth"].min() < -10_000
    end_wealth = tied["wealth"] + tied["savings"]
    assert (end_wealth >= -1e-6).all()
    # Épuisement à la fin de l'horizon, comme sans contrainte.
    assert end_wealth.iloc[-1] == pytest.approx(0.0, abs=1e-6)
    # Euler : égalité hors contrainte, inégalité c_{t+1} ≥ c_t·(βR)^(1/γ) quand elle mord.
    growth = (BETA_TEST * 1.02) ** (1 / GAMMA_TEST)
    ratio = tied["consumption"].to_numpy()[1:] / tied["consumption"].to_numpy()[:-1]
    binding = end_wealth.to_numpy()[:-1] < 1e-6
    np.testing.assert_allclose(ratio[~binding], growth, rtol=1e-10)
    assert (ratio[binding] >= growth - 1e-12).all()
    # Utilité : la contrainte ne peut que coûter.
    def utility(c: pd.Series) -> float:
        return float(sum(BETA_TEST ** k * ck ** (1 - GAMMA_TEST) / (1 - GAMMA_TEST)
                         for k, ck in enumerate(c)))
    assert utility(tied["consumption"]) < utility(free["consumption"])


def test_contrainte_impatient_revenu_plat_vit_au_jour_le_jour() -> None:
    """β(1+r) < 1 et revenu constant : le ménage contraint consomme son revenu."""
    tied = _lc([30_000.0] * 20, beta=0.9, no_borrowing=True)
    np.testing.assert_allclose(tied["consumption"], 30_000.0, rtol=1e-12)
    assert (tied["wealth"].abs() < 1e-6).all()


def test_contrainte_egale_optimum_numerique() -> None:
    """Petit problème : la solution par segments égale l'optimum de SLSQP."""
    from scipy.optimize import minimize

    y = np.array([10_000.0, 12_000.0, 30_000.0, 40_000.0, 5_000.0, 5_000.0])
    w0, r, beta = 2_000.0, 0.02, 0.97
    tied = _lc(list(y), w0, beta=beta, r=r, no_borrowing=True)["consumption"].to_numpy()

    def end_wealth(c: np.ndarray) -> np.ndarray:
        w, out = w0, []
        for yt, ct in zip(y, c, strict=True):
            out.append(w + yt - ct)
            w = (w + yt - ct) * (1 + r)
        return np.array(out)

    # Optimisation en milliers d'euros, pour un problème bien conditionné.
    res = minimize(lambda c: -sum(beta ** k * ck ** (1 - GAMMA_TEST) / (1 - GAMMA_TEST)
                                  for k, ck in enumerate(c)),
                   x0=y / 1e3 * 0.9, bounds=[(1e-3, None)] * len(y),
                   constraints=[{"type": "ineq", "fun": lambda c: end_wealth(c * 1e3) / 1e3}],
                   method="SLSQP", options={"ftol": 1e-15, "maxiter": 1000})
    assert res.success
    np.testing.assert_allclose(tied, res.x * 1e3, rtol=1e-5)


def test_contrainte_patrimoine_initial_negatif_refuse() -> None:
    with pytest.raises(ValueError, match="contrainte d'emprunt"):
        _lc([30_000.0] * 5, -1_000.0, no_borrowing=True)
