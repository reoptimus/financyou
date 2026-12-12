"""
Contrôle des retraités simulés (agent_retiree) contre les publications Insee.

1. Niveau de vie moyen : fiche 1.15 de « Revenus et patrimoine des ménages »
   2021 (ERFS 2018), 24 880 € de 2018 pour les retraités.
2. Baisse du niveau de vie au départ : Insee Première n° 1792 (partis en 2013,
   niveau de vie 2016 / 2010). La cible comparable est celle des personnes qui
   percevaient plus de 500 €/mois de revenus d'activité en 2010, 2011 et 2012
   (encadré 2, 2012 → 2016 : −12,4 % pour les femmes, −13,1 % pour les hommes),
   puisque les agents simulés travaillent à temps plein jusqu'au départ. La
   baisse par diplôme (−2,9 % à −11,5 %) mêle des personnes déjà sorties de
   l'emploi avant le départ : elle n'est pas comparable.
   Le revenu du patrimoine est le même avant et après le départ (même
   patrimoine) : on retire du niveau de vie ERFS d'actif les revenus du
   patrimoine au rendement courant des actifs (COR 2021), on ajoute ceux du
   ménage.
3. Lien revenu-patrimoine : COR, décembre 2021, graphique 7 (HVP 2017-2018),
   patrimoine moyen des retraités sous le 1er quartile de revenu disponible
   (96 500 €) et au-dessus du 3e (730 400 €).

Usage : python examples/check_retirees.py [--n 2000] [--growth 0.0]
"""

from __future__ import annotations

import argparse

import numpy as np
import pandas as pd

from investment_calculator.modules import agent_profiles as ap
from investment_calculator.modules import agent_retiree as ar
from investment_calculator.modules.consumption_units import load_consumption_scale
from investment_calculator.modules.retirement import load_retirement_rules, price_ratio
from investment_calculator.tax_regime import load_regime

ERFS_2018_RETIREE_MEAN = 24_880  # fiche 1.15, euros 2018
IP1792_WORKERS_DROP = {"F": 28_929 / 33_010 - 1, "M": 30_470 / 35_070 - 1}  # encadré 2
COR_Q1_Q3 = (20_614, 47_680)  # quartiles de revenu disponible, euros 2018
COR_WEALTH_Q1_Q4 = (96_500, 730_400)  # patrimoine brut hors reste moyen des retraités


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=2000, help="tirages par CSP de retraité")
    parser.add_argument("--growth", type=float, default=0.0,
                        help="évolution annuelle réelle du revenu d'activité")
    args = parser.parse_args()
    regime, scale, rules = load_regime("FR", 2026), load_consumption_scale(), \
        load_retirement_rules()
    cor = pd.read_csv(ar.LITERATURE_DIR / "cor_2021_patrimoine_retraites.csv").set_index("group")
    active_yield = float(cor.loc["actifs", "capital_income"]
                         / cor.loc["actifs", "net_wealth_excl_other"])
    rng = np.random.default_rng(42)
    shares = ap.load_agent_data().holdings["share_households"]
    rows = []
    for csp in ar.FORMER_CSP:
        for _ in range(args.n):
            d = ar.draw_retiree_detailed(csp, rng, regime, scale, retirement=rules,
                                         reference_year=2024, income_growth=args.growth)
            h = d.household
            before = d.last_active_disposable - active_yield * h.net_wealth + d.capital_income
            rows.append({"csp": csp, "former": d.former_csp,
                         "weight": float(shares[csp]) / args.n,
                         "level": d.living_standard,
                         "after": h.disposable_income + d.capital_income,
                         "before": before, "pensions_only_after": h.disposable_income,
                         "active": d.last_active_disposable,
                         "income": h.disposable_income + d.capital_income,
                         "wealth": h.net_wealth})
    df = pd.DataFrame(rows)
    w = df["weight"]

    print(f"Évolution du revenu d'activité : {args.growth:.1%} par an")
    print(f"Rendement courant du patrimoine : retraités {ar.capital_income_yield():.2%}, "
          f"actifs {active_yield:.2%} (COR 2021)\n")

    target = ERFS_2018_RETIREE_MEAN * price_ratio(2018, 2024)
    print(f"1. Niveau de vie moyen : {np.average(df['level'], weights=w):,.0f} € 2024 "
          f"(ERFS 2018 : {target:,.0f} € 2024)\n")

    drop = np.average(df["after"], weights=w) / np.average(df["before"], weights=w) - 1
    pensions = (np.average(df["pensions_only_after"], weights=w)
                / np.average(df["active"], weights=w) - 1)
    print(f"2. Baisse au départ, même revenu du patrimoine avant et après : {drop:.1%} "
          f"(IP 1792, actifs occupés avant le départ : femmes "
          f"{IP1792_WORKERS_DROP['F']:.1%}, hommes {IP1792_WORKERS_DROP['M']:.1%})")
    print(f"   Pensions nettes seules / revenu d'actif : {pensions:.1%}")
    g = df.groupby("former")[["after", "before", "pensions_only_after", "active"]].sum()
    table = pd.DataFrame({"baisse": g["after"] / g["before"] - 1,
                          "pensions_seules": g["pensions_only_after"] / g["active"] - 1})
    print(table.round(3).to_string(), "\n")

    to_2024 = price_ratio(2018, 2024)
    low = df["income"] < COR_Q1_Q3[0] * to_2024
    high = df["income"] > COR_Q1_Q3[1] * to_2024
    w_low = np.average(df.loc[low, "wealth"], weights=w[low])
    w_high = np.average(df.loc[high, "wealth"], weights=w[high])
    print(f"3. Patrimoine net moyen, revenu < Q1 : {w_low:,.0f} € (COR : "
          f"{COR_WEALTH_Q1_Q4[0]:,} € brut) ; revenu > Q3 : {w_high:,.0f} € "
          f"(COR : {COR_WEALTH_Q1_Q4[1]:,} € brut)")


if __name__ == "__main__":
    main()
