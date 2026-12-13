"""
Comparaison, CSP par CSP, de l'épargne FinancYou et de celle du ménage de
cycle de vie CRRA (Cagetti 2003, β et γ par diplôme, r = 3 %).

Pour chaque foyer actif tiré (agent_household, départ fr-2026) :

- FinancYou : budget du foyer (household_budget), épargne libre de chaque
  année jusqu'à 100 ans, dépenses proportionnelles aux revenus (pension comprise) ;
- FinancYou, variante R : dépenses constantes, puis réduites à la retraite d'un
  ratio calé pour que l'épargne de la première année de retraite soit le taux
  IF338 des 65 ans ou plus (8 %) ;
- règle fixe C = a·Y + b·W : b selon le rang du patrimoine net de l'agent
  (Arrondel et al. 2015, tableau 4 A), a calé pour redonner l'épargne
  FinancYou de l'année 0 ;
- cycle de vie : même revenu disponible (salaires + pensions − impôt), même
  horizon, consommation c_t = c_0·(β^t·s_t·(1+r)^t)^(1/γ), survie s_t de la
  CSP (moyenne hommes-femmes).

Les deux partent d'un patrimoine nul, pour comparer l'épargne tirée du revenu
seulement ; les deux capitalisent à r = 3 %, le taux de Cagetti.

Usage : python examples/compare_benchmark_csp.py [--n 200]
"""

from __future__ import annotations

import argparse

import numpy as np
import pandas as pd

from investment_calculator.modules import agent_household as ah
from investment_calculator.modules import agent_profiles as ap
from investment_calculator.modules import benchmark_consumption as bc
from investment_calculator.modules.consumption_units import load_consumption_scale
from investment_calculator.modules.household_budget import household_budget
from investment_calculator.modules.retirement import load_retirement_rules
from investment_calculator.tax_regime import load_regime

END_AGE = 100


def survival(csp: str, age: int, years: int) -> np.ndarray:
    q = 0.5 * (ap.csp_survival(csp, "F") + ap.csp_survival(csp, "M"))
    ages = np.minimum(np.arange(age, age + years), len(q) - 1)
    alive = np.cumprod(1 - q[ages])
    return np.concatenate([[1.0], alive[:-1]])


def wealth_path(savings: np.ndarray, rate: float) -> np.ndarray:
    """Patrimoine en début d'année : W_{t+1} = (W_t + S_t)(1 + r), W_0 = 0."""
    w = np.zeros(len(savings) + 1)
    for t, s in enumerate(savings):
        w[t + 1] = (w[t] + s) * (1 + rate)
    return w


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=200, help="foyers par CSP")
    args = parser.parse_args()
    regime, scale, rules = load_regime("FR", 2026), load_consumption_scale(), \
        load_retirement_rules()
    rng = np.random.default_rng(42)
    retired_rate = ah.saving_rate("Âge", "65 ans ou plus")
    rows = []
    for csp in ah.SAVINGS_GROUP:
        pref = bc.lifecycle_preferences(csp)
        for _ in range(args.n):
            h = ah.draw_household(csp, rng, regime, scale, income_growth=0.0,
                                  retirement=rules, reference_year=2026)
            horizon = END_AGE - h.age
            budget = household_budget(
                regime, h.earners, horizon=horizon, current_savings=h.current_savings,
                rent=0.0, dependent_years=[18 - a for a in h.child_ages],
                child_ages=list(h.child_ages), child_end_age=18, expenses_follow_income=True)
            retired = max(int(e.retirement_year or 0) for e in h.earners)
            constant = dict(regime=regime, earners=h.earners, horizon=horizon,
                            current_savings=h.current_savings, rent=0.0,
                            dependent_years=[18 - a for a in h.child_ages],
                            child_ages=list(h.child_ages), child_end_age=18,
                            expenses_follow_income=False)
            ratio = ah.retirement_expenses_ratio(household_budget(**constant), retired,
                                                 retired_rate)
            fyr = household_budget(**constant, retirement_expenses_ratio=ratio)[
                "free_savings"].to_numpy()
            income = (budget["salaries"] + budget["pensions"] - budget["income_tax"]).to_numpy()
            fy = budget["free_savings"].to_numpy()
            lc = bc.lifecycle_consumption(
                income, 0.0, risk_aversion=pref.risk_aversion,
                discount_factor=pref.discount_factor, return_rate=pref.return_rate,
                survival=survival(csp, h.age, len(income)))["savings"].to_numpy()
            b = bc.wealth_propensity_by_rank(h.net_wealth)
            a = bc.calibrate_income_propensity(income[0], fy[0], 0.0, b)
            rule = bc.simulate_rule(income, 0.0, income_propensity=a, wealth_propensity=b,
                                    return_rate=pref.return_rate)
            w_rule = np.append(rule["wealth"].to_numpy(),
                               rule["wealth"].iloc[-1] * (1 + pref.return_rate)
                               + rule["savings"].iloc[-1])
            retire = min(e.retirement_year or horizon for e in h.earners)
            w_fy, w_lc = wealth_path(fy, pref.return_rate), wealth_path(lc, pref.return_rate)
            w_fyr = wealth_path(fyr, pref.return_rate)
            at_85 = min(85 - h.age, horizon)
            rows.append({
                "csp": csp, "age": h.age,
                "rate_fy": fy[0] / income[0], "rate_lc": lc[0] / income[0],
                "wealth_retire_fy": w_fy[retire], "wealth_retire_lc": w_lc[retire],
                "wealth_85_fy": w_fy[at_85], "wealth_85_fyr": w_fyr[at_85],
                "wealth_100_fyr": w_fyr[horizon], "ratio": ratio, "wealth_85_lc": w_lc[at_85],
                "wealth_retire_rule": w_rule[retire], "wealth_85_rule": w_rule[at_85], "b": b,
                "income": income[0],
            })
    df = pd.DataFrame(rows)
    pd.set_option("display.width", 200)
    med = df.groupby("csp").median(numeric_only=True)
    print("Médianes par CSP (FY FinancYou, CV cycle de vie, RF règle fixe ; patrimoine en "
          "euros 2024 constants, accumulé depuis 0) :\n")
    out = pd.DataFrame({
        "taux_epargne_FY": med["rate_fy"], "taux_epargne_CV": med["rate_lc"],
        "patrimoine_retraite_FY": med["wealth_retire_fy"],
        "patrimoine_retraite_CV": med["wealth_retire_lc"],
        "patrimoine_retraite_RF": med["wealth_retire_rule"],
        "patrimoine_85ans_FY": med["wealth_85_fy"],
        "patrimoine_85ans_FYR": med["wealth_85_fyr"], "ratio_depenses_R": med["ratio"], "patrimoine_85ans_CV": med["wealth_85_lc"],
        "patrimoine_85ans_RF": med["wealth_85_rule"], "b_median": med["b"],
    })
    print(out.round(3).to_string())
    print("\nVariante R : part des foyers à patrimoine négatif à 85 et 100 ans :")
    print(pd.DataFrame({"85 ans": (df["wealth_85_fyr"] < 0).groupby(df["csp"]).mean(),
                        "100 ans": (df["wealth_100_fyr"] < 0).groupby(df["csp"]).mean()})
          .round(2).to_string())
    print("\nPart des foyers dont le cycle de vie épargne plus que FinancYou l'année 0 :")
    print((df["rate_lc"] > df["rate_fy"]).groupby(df["csp"]).mean().round(2).to_string())


if __name__ == "__main__":
    main()
