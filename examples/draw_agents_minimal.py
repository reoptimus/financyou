"""
Exemple minimal du modèle d'agents : tirer N foyers d'une catégorie
socioprofessionnelle (CSP) et projeter leur budget.

C'est l'exemple de référence du protocole ODD (``docs/odd-modele-agents.md``,
section 5 « Initialisation »). Il n'utilise que les données publiques
versionnées (Insee, DREES : Licence ouverte Etalab 2.0) et les fichiers
validés du dépôt (régime fiscal fr-2026, règles de retraite fr-2026, échelle
d'équivalence OCDE modifiée).

Pour chaque foyer tiré (:func:`agent_household.draw_household`) :

1. âge, type de foyer, enfants, revenu disponible, épargne de l'année 0,
   patrimoine net et détention d'actifs, départ à la retraite de chaque adulte ;
2. budget annuel jusqu'à 100 ans de la personne de référence
   (:func:`household_budget.household_budget`) : salaires, pensions, impôt sur
   le revenu, dépenses (proportionnelles aux revenus, pension comprise) et
   épargne libre.

Tous les montants sont en euros 2024 constants (``inflation = 0``). La
croissance réelle du revenu est une hypothèse de l'utilisateur : par défaut
0, c'est-à-dire un revenu constant en euros 2024 ; ce n'est pas une estimation.

Usage :
    python examples/draw_agents_minimal.py --csp employe --n 100
    python examples/draw_agents_minimal.py --csp cadre --n 500 --sortie agents.csv

La graine est fixée (42 par défaut) : deux exécutions donnent les mêmes chiffres.
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

import numpy as np
import pandas as pd

from investment_calculator.modules import agent_household as ah
from investment_calculator.modules.consumption_units import load_consumption_scale
from investment_calculator.modules.household_budget import household_budget
from investment_calculator.modules.retirement import load_retirement_rules
from investment_calculator.tax_regime import load_regime

REFERENCE_YEAR = 2026
END_AGE = 100


def draw_and_project(csp: str, n: int, *, seed: int, income_growth: float) -> pd.DataFrame:
    """Une ligne par foyer : état initial tiré et résumé de son budget projeté."""
    regime = load_regime("FR", REFERENCE_YEAR)
    scale = load_consumption_scale()
    rules = load_retirement_rules("FR", REFERENCE_YEAR)
    rng = np.random.default_rng(seed)
    rows = []
    for i in range(n):
        h = ah.draw_household(csp, rng, regime, scale, income_growth=income_growth,
                              retirement=rules, reference_year=REFERENCE_YEAR)
        horizon = END_AGE - h.age
        budget = household_budget(
            regime, h.earners, horizon=horizon, current_savings=h.current_savings, rent=0.0,
            dependent_years=[18 - a for a in h.child_ages], child_ages=list(h.child_ages),
            child_end_age=18, expenses_follow_income=True)
        retire = min(e.retirement_year if e.retirement_year is not None else horizon
                     for e in h.earners)
        savings = budget["free_savings"].to_numpy()
        rows.append({
            "agent": i,
            "csp": csp,
            "age": h.age,
            "household_type": h.household_type,
            "adults": h.adults,
            "children": len(h.child_ages),
            "consumption_units": round(h.consumption_units, 2),
            "disposable_income": round(h.disposable_income),
            "savings_year0": round(h.current_savings),
            "net_wealth": round(h.net_wealth),
            "owns_main_residence": h.holdings["main_residence"],
            "years_to_retirement": retire,
            "income_tax_year0": round(float(budget["income_tax"].iloc[0])),
            "pension_first_year": round(float(budget["pensions"].iloc[min(retire, horizon)])),
            # Épargne libre cumulée, sans rendement : le placement relève de l'optimiseur.
            "cumulative_savings_to_retirement": round(float(savings[:retire].sum())),
            # Années où le budget puise dans le capital (épargne libre négative).
            "years_negative_savings": int((savings < 0).sum()),
        })
    return pd.DataFrame(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--csp", default="employe", choices=sorted(ah.SAVINGS_GROUP),
                        help="CSP de la personne de référence (actifs seulement)")
    parser.add_argument("--n", type=int, default=100, help="nombre de foyers tirés")
    parser.add_argument("--graine", type=int, default=42, help="graine du générateur")
    parser.add_argument("--croissance", type=float, default=0.0,
                        help="croissance réelle annuelle du revenu (0,01 pour 1 %%) ; "
                             "hypothèse de l'utilisateur")
    parser.add_argument("--sortie", type=Path, help="écrit les foyers dans ce CSV")
    args = parser.parse_args()
    # household_budget signale chaque foyer qui puise dans son capital ; l'exemple
    # le résume dans la colonne years_negative_savings plutôt que foyer par foyer.
    logging.getLogger("investment_calculator.modules.household_budget").setLevel(logging.ERROR)

    df = draw_and_project(args.csp, args.n, seed=args.graine, income_growth=args.croissance)
    pd.set_option("display.width", 160)
    print(f"{args.n} foyers « {args.csp} », graine {args.graine}, euros 2024 constants.\n")
    print("Premiers foyers :")
    print(df.head(5).drop(columns=["csp"]).to_string(index=False))
    print("\nQuantiles sur les foyers tirés :")
    cols = ["age", "disposable_income", "savings_year0", "net_wealth",
            "years_to_retirement", "pension_first_year", "cumulative_savings_to_retirement"]
    print(df[cols].quantile([0.1, 0.5, 0.9]).round(0).to_string())
    print(f"\nFoyers dont le budget puise dans le capital au moins une année : "
          f"{(df['years_negative_savings'] > 0).mean():.0%}")
    print(f"Propriétaires de leur résidence principale : {df['owns_main_residence'].mean():.0%}")
    if args.sortie:
        df.to_csv(args.sortie, index=False)
        print(f"Foyers écrits dans {args.sortie}")


if __name__ == "__main__":
    main()
