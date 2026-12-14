"""
Expérience de réforme : réponse des agents par CSP à une modification du
plafond du PEA ou de l'abattement de l'assurance-vie.

Pour chaque CSP active, ``--n`` foyers sont tirés (agent_household, départ à la
retraite fr-2026). Chacun place, pendant H années jusqu'à son départ (bornées
à 5 et 30 ans), l'épargne de son budget ; son aversion au risque est le γ de
Cagetti (2003) de sa CSP, validé par seb le 2026-12-10. L'optimum est calculé
sous fr-2026 puis sous chaque variante (policy_experiment), sur les mêmes
scénarios. Le coût budgétaire (impôt perdu par foyer, policy_experiment) est
agrégé par CSP avec le nombre de ménages du recensement (MEN1). Les versements
déjà faits sur un PEA sont tirés par policy_experiment.draw_existing_pea (Banque
de France 2024 et détention Insee, choix de seb du 2026-12-13), sur un
générateur aléatoire distinct pour que les foyers tirés restent les mêmes avec
``--existing-pea none``. Le coût est décomposé en effet mécanique et effet de
réallocation, avec un intervalle de confiance bootstrap (tirage des foyers) et
sa distribution sur les scénarios.

Les variantes sont des choix d'expérience, pas des propositions de loi.

Usage : python examples/run_reform_experiment.py [--n 1000] [--scenarios 1000] [--boot 1000]
        [--existing-pea {bdf2024,none}]
(environ 45 minutes avec les valeurs par défaut).
"""

from __future__ import annotations

import argparse
import time

import numpy as np
import pandas as pd

from investment_calculator.modules import agent_household as ah
from investment_calculator.modules import benchmark_consumption as bc
from investment_calculator.modules import policy_experiment as pe
from investment_calculator.modules.consumption_units import load_consumption_scale
from investment_calculator.modules.household_tax import household_shares, marginal_rate
from investment_calculator.modules.net_returns import TaxProfile
from investment_calculator.modules.placements import build_gross_placements
from investment_calculator.modules.retirement import load_retirement_rules
from investment_calculator.modules.scenario_generator import ScenarioGenerator
from investment_calculator.placement_catalog import load_placement_catalog

VARIANTS = {
    "pea_75k": {"contribution_limits": {"pea": 75_000}},
    "pea_300k": {"contribution_limits": {"pea": 300_000}},
    "pea_sans_plafond": {"contribution_limits": {"pea": None}},
    "av_abattement_0": {"allowance_factors": {"assurance_vie": 0.0}},
    "av_abattement_x0.5": {"allowance_factors": {"assurance_vie": 0.5}},
    "av_abattement_x2": {"allowance_factors": {"assurance_vie": 2.0}},
}
REFERENCE_YEAR = 2026


def _withdrawal_years(option: str, household: ah.AgentHousehold) -> int:
    """Nombre de rachats annuels : entier donné, ou durée de retraite du foyer."""
    return ah.retirement_duration(household) if option == "retraite" else int(option)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=1000, help="foyers par CSP")
    parser.add_argument("--boot", type=int, default=1000, help="tirages bootstrap")
    parser.add_argument("--scenarios", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--existing-pea", choices=("bdf2024", "none"), default="bdf2024",
                        help="versements PEA déjà faits : tirés (BdF 2024) ou nuls")
    parser.add_argument("--variants", nargs="+", choices=sorted(VARIANTS),
                        default=sorted(VARIANTS), help="variantes à chiffrer")
    parser.add_argument("--at-wrapper-scale", action="store_true",
                        help="AV évaluée au montant qu'elle reçoit (policy_experiment)")
    parser.add_argument("--withdrawal-years", default="1",
                        help="rachats annuels étalés à la sortie : un entier (1 = en une "
                             "fois) ou « retraite » (durée de retraite du foyer, par CSP)")
    args = parser.parse_args()
    t0 = time.time()
    gen = ScenarioGenerator(random_seed=args.seed).generate({
        "num_scenarios": args.scenarios, "time_horizon": 30, "timestep": 1.0,
        "use_stochastic": True, "currency": "EUR", "filter_explosive_rates": False,
        "yield_curve_id": "eiopa-fr-2026-09"})
    catalog = load_placement_catalog("fr-2026")
    regime = catalog.regime
    gross = build_gross_placements(gen["scenarios"], catalog)
    reforms = {k: pe.counterfactual_catalog(catalog, k, **v) for k, v in VARIANTS.items()
               if k in args.variants}
    chosen = list(reforms)
    scale, rules = load_consumption_scale(), load_retirement_rules()
    rng = np.random.default_rng(args.seed)
    rng_pea = np.random.default_rng([args.seed, 1])
    pea_table = pe.load_pea_contributions()
    rows, costs = [], []
    n_scen = gross.index.get_level_values(0).nunique()
    scenario_sums = {}
    for csp in ah.SAVINGS_GROUP:
        sums = {name: np.zeros(n_scen) for name in chosen}
        gamma = bc.lifecycle_preferences(csp).risk_aversion
        for i in range(args.n):
            h = ah.draw_household(csp, rng, regime, scale, income_growth=0.0,
                                  retirement=rules, reference_year=REFERENCE_YEAR)
            years = min(e.retirement_year or 30 for e in h.earners)
            horizon = int(min(max(years, 5), 30))
            total = h.current_savings * horizon
            existing = (pe.draw_existing_pea(h.holdings["securities"], h.net_wealth, regime,
                                             rng_pea, pea_table)
                        if args.existing_pea == "bdf2024" else 0.0)
            cost = {"csp": csp, "agent": i, "horizon": horizon}
            costs.append(cost)
            if total <= 0:
                for name in chosen:
                    cost.update({name: 0.0, f"{name}|meca": 0.0, f"{name}|compo": 0.0})
                continue
            taxable = sum(e.taxable_income for e in h.earners)
            shares = household_shares(regime, adults=h.adults, dependents=len(h.child_ages))
            profile = TaxProfile(invested_amount=total, couple=h.adults == 2,
                                 marginal_income_tax_rate=marginal_rate(regime, taxable, shares),
                                 withdrawal_years=_withdrawal_years(args.withdrawal_years, h))
            row = {"csp": csp, "agent": i, "horizon": horizon, "contributions": total,
                   "gamma": gamma, "existing_pea": existing}
            for name, reform in reforms.items():
                e = pe.reform_effect(gross, catalog, reform, profile, horizon=horizon,
                                     total_contributions=total, risk_aversion=gamma,
                                     existing_contributions={"pea": existing},
                                     at_wrapper_scale=args.at_wrapper_scale)
                row[name] = e.gain * 1e4
                cost[name] = e.fiscal_cost
                cost[f"{name}|meca"] = e.mechanical_cost
                cost[f"{name}|compo"] = e.behavioral_cost
                sums[name] += e.fiscal_cost_by_scenario / horizon
                row["pea_share_base"] = float(e.weights_base.filter(like="pea").sum())
                row["av_share_base"] = float(e.weights_base.filter(like="av_").sum())
            rows.append(row)
        scenario_sums[csp] = pd.DataFrame(sums) / args.n
        print(f"{csp} : fait ({time.time() - t0:.0f} s)", flush=True)
    df = pd.DataFrame(rows)
    pd.set_option("display.width", 200)
    print("\nGain moyen d'équivalent certain, points de base par an :")
    print(df.groupby("csp")[chosen].mean().round(2).to_string())
    print("\nPart des foyers touchés (|gain| > 0,1 pb) :")
    print((df.groupby("csp")[chosen].agg(lambda s: (s.abs() > 0.1).mean()))
          .round(2).to_string())
    cost_df = pd.DataFrame(costs)
    households = ah.household_counts()
    per_year = cost_df[chosen].div(cost_df["horizon"], axis=0)
    print("\nCoût budgétaire moyen par foyer et par an (€, négatif = recette) :")
    print(per_year.assign(csp=cost_df["csp"]).groupby("csp").mean().round(1).to_string())
    print("\nCoût annuel agrégé (M€, foyers MEN1 2023), total = mécanique + réallocation, "
          f"IC {args.boot} bootstraps à 95 % :")
    boot = pe.bootstrap_fiscal_cost(cost_df, households, n_boot=args.boot,
                                    rng=np.random.default_rng(args.seed))
    table = pd.DataFrame(index=chosen)
    for part, suffix in (("total", ""), ("mécanique", "|meca"), ("réallocation", "|compo")):
        b = boot.loc[[f"{v}{suffix}" for v in chosen]]
        b.index = chosen
        table[part] = (b["estimate"] / 1e6).round(1)
        table[f"{part} IC"] = [f"[{lo / 1e6:.1f} ; {hi / 1e6:.1f}]" + ("" if sig else " ns")
                               for lo, hi, sig in zip(b["low"], b["high"], b["significant"], strict=True)]
    print(table.to_string())
    print("\nPar CSP (M€/an, total) :")
    print((pe.aggregate_fiscal_cost(cost_df[["csp", "agent", "horizon", *chosen]],
                                    households) / 1e6).round(1).to_string())
    by_scen = pe.aggregate_by_scenario(
        pd.concat(scenario_sums, names=["csp", "scenario"]), households)
    print("\nCoût annuel agrégé selon le scénario économique (M€) :")
    print((by_scen.describe(percentiles=[0.05, 0.5, 0.95])
           .loc[["mean", "5%", "50%", "95%"]] / 1e6).round(1).to_string())
    print("\nVersements cumulés médians (€), horizon médian ; parts PEA et AV moyennes de "
          "référence :")
    print(df.groupby("csp")[["contributions", "horizon"]].median()
          .join(df.groupby("csp")[["pea_share_base", "av_share_base"]].mean())
          .round(3).to_string())

    print("\nVersements PEA existants (€) : part de détenteurs, moyenne des détenteurs :")
    held = df[df["existing_pea"] > 0]
    print(pd.DataFrame({"part_detenteurs": df.groupby("csp")["existing_pea"]
                        .agg(lambda s: (s > 0).mean()).round(2),
                        "moyenne_detenteurs": held.groupby("csp")["existing_pea"].mean()
                        .round(0)}).to_string())


if __name__ == "__main__":
    main()
