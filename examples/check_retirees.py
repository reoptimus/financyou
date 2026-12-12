"""
Contrôle des retraités simulés (agent_retiree) contre les publications Insee.

- Fiche 1.15 de « Revenus et patrimoine des ménages » 2021 (ERFS 2018) :
  niveau de vie moyen des retraités, 24 880 € de 2018.
- Revenus du patrimoine : rendement courant des retraités, COR décembre 2021.
- Insee Première n° 1792 : baisse du niveau de vie moyen au passage à la
  retraite, −7,9 % entre 2010 et 2016 pour les partis de 2013.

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
IP1792_DROP = -0.079  # niveau de vie 2016 / 2010 − 1, partis à la retraite en 2013


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=2000, help="tirages par CSP de retraité")
    parser.add_argument("--growth", type=float, default=0.0,
                        help="évolution annuelle réelle du revenu d'activité")
    args = parser.parse_args()
    regime, scale, rules = load_regime("FR", 2026), load_consumption_scale(), \
        load_retirement_rules()
    rng = np.random.default_rng(42)
    shares = ap.load_agent_data().holdings["share_households"]
    rows = []
    for csp in ar.FORMER_CSP:
        for _ in range(args.n):
            d = ar.draw_retiree_detailed(csp, rng, regime, scale, retirement=rules,
                                         reference_year=2024, income_growth=args.growth)
            h = d.household
            rows.append({"csp": csp, "former": d.former_csp,
                         "pensions_only": h.disposable_income / h.consumption_units,
                         "level": d.living_standard,
                         # Le niveau de vie ERFS des actifs comprend déjà leurs revenus du
                         # patrimoine : on le compare au niveau de vie retraité complet.
                         "drop": (h.disposable_income + d.capital_income)
                         / d.last_active_disposable - 1})
    df = pd.DataFrame(rows)
    by_csp = df.groupby("csp")[["pensions_only", "level", "drop"]].mean()
    by_csp["weight"] = shares.reindex(by_csp.index)
    w = by_csp["weight"] / by_csp["weight"].sum()
    print(f"Rendement courant du patrimoine : {ar.capital_income_yield():.2%}")
    target = ERFS_2018_RETIREE_MEAN * price_ratio(2018, 2024)
    print(f"Évolution du revenu d'activité : {args.growth:.1%} par an\n")
    print(by_csp.round(3).to_string())
    print(f"\nNiveau de vie moyen pondéré : {(w * by_csp['level']).sum():,.0f} € 2024 "
          f"(ERFS 2018 : {target:,.0f} € 2024, revenus du patrimoine compris)")
    print(f"Baisse au départ, pondérée : {(w * by_csp['drop']).sum():.1%} "
          f"(IP 1792 : {IP1792_DROP:.1%})")
    print("\nPar ancienne CSP :")
    print(df.groupby("former")[["pensions_only", "level", "drop"]].mean().round(3).to_string())


if __name__ == "__main__":
    main()
