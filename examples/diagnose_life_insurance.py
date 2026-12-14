"""
Diagnostic : pourquoi l'assurance-vie est-elle (presque) absente des optima
moyenne-variance des agents par CSP ?

Même tirage que ``run_reform_experiment.py`` (foyers par CSP, horizon jusqu'à
la retraite borné à 5-30 ans, λ = γ de Cagetti 2003). Pour chaque foyer :

1. l'optimum sous fr-2026, ventilé par placement ;
2. le rendement net annualisé (moyenne, volatilité) de chaque placement à son
   horizon, et l'écart des placements AV à leur concurrent direct
   (UC actions contre PEA actions et CTO actions ; fonds euros contre Livret A
   et obligations CTO) ;
3. l'optimum sous des variantes **de diagnostic**, construites en mémoire et
   jamais écrites dans fr-2026 : chacune retire une cause candidate.

Les variantes ne sont ni des hypothèses du modèle ni des réformes : elles
servent à attribuer l'absence d'AV à une cause.

Usage : python examples/diagnose_life_insurance.py [--n 40] [--scenarios 1000]
"""

from __future__ import annotations

import argparse
import copy
import time
from dataclasses import replace

import numpy as np
import pandas as pd

from investment_calculator.modules import agent_household as ah
from investment_calculator.modules import benchmark_consumption as bc
from investment_calculator.modules import policy_experiment as pe
from investment_calculator.modules.consumption_units import load_consumption_scale
from investment_calculator.modules.household_tax import household_shares, marginal_rate
from investment_calculator.modules.net_returns import TaxProfile, build_net_returns
from investment_calculator.modules.placement_optimizer import (
    optimize_horizon,
    placement_constraints,
)
from investment_calculator.modules.placements import build_gross_placements
from investment_calculator.modules.retirement import load_retirement_rules
from investment_calculator.modules.scenario_generator import ScenarioGenerator
from investment_calculator.placement_catalog import PlacementCatalog, load_placement_catalog
from investment_calculator.tax_regime import TaxRegime

REFERENCE_YEAR = 2026
AV = ("av_fonds_euros", "av_uc_actions", "av_scpi")
LIVRET_A_GAP = 0.0288 - 0.0170


def _with_regime(catalog: PlacementCatalog, label: str, edit) -> PlacementCatalog:  # type: ignore[no-untyped-def]
    """Copie du catalogue dont le régime est modifié en mémoire par ``edit``."""
    document = copy.deepcopy(catalog.regime.document)
    edit({w["id"]: w for w in document["wrappers"]})
    document["id"] = f"{catalog.regime.id}+diagnostic:{label}"
    return replace(catalog, regime=TaxRegime(document=document, source=catalog.regime.source))


def _with_fees(catalog: PlacementCatalog, label: str, placement_id: str,
               fees: dict[str, float]) -> PlacementCatalog:
    """Copie du catalogue où ``placement_id`` reçoit les frais ``fees``."""
    document = copy.deepcopy(catalog.document)
    for p in document["placements"]:
        if p["id"] == placement_id:
            p["fees"] = dict(fees)
    document["id"] = f"{catalog.id}+diagnostic:{label}"
    return replace(catalog, document=document)


def _av_no_income_tax(wrappers: dict) -> None:  # type: ignore[type-arg]
    for rule in wrappers["assurance_vie"]["withdrawal_rules"]:
        rule["income_tax_rate"] = 0.0


def variants(base: PlacementCatalog) -> dict[str, PlacementCatalog]:
    pea_fees = base.placement("pea_actions")["fees"]
    uc_pea_fees = _with_fees(base, "frais_uc_pea", "av_uc_actions", pea_fees)
    return {
        "base": base,
        "frais_uc=pea": uc_pea_fees,
        "av_sans_ir": _with_regime(base, "av_sans_ir", _av_no_income_tax),
        "frais_uc=pea+av_sans_ir": _with_regime(uc_pea_fees, "av_sans_ir", _av_no_income_tax),
    }


def optimum(gross: pd.DataFrame, catalog: PlacementCatalog, profile: TaxProfile,
            horizon: int, total: float, gamma: float) -> tuple[pd.Series, pd.Series, pd.Series]:
    net = build_net_returns(gross, catalog, profile, [horizon])
    constraints = placement_constraints(catalog, net.placement_ids, total_contributions=total,
                                        n_periods=horizon)
    best = optimize_horizon(net, horizon, constraints, objective="mean_variance",
                            risk_aversion=gamma)
    annual = net.annualized(horizon)
    return best.weights, annual.mean(), annual.std()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=40, help="foyers par CSP")
    parser.add_argument("--scenarios", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", default="outputs/diagnostic_assurance_vie.csv")
    parser.add_argument("--withdrawal-years", default="retraite",
                        help="rachats annuels de la variante étalée : un entier, ou "
                             "« retraite » (durée de retraite du foyer, choix de seb)")
    args = parser.parse_args()
    t0 = time.time()
    gen = ScenarioGenerator(random_seed=args.seed).generate({
        "num_scenarios": args.scenarios, "time_horizon": 30, "timestep": 1.0,
        "use_stochastic": True, "currency": "EUR", "filter_explosive_rates": False,
        "yield_curve_id": "eiopa-fr-2026-09"})
    catalog = load_placement_catalog("fr-2026")
    regime = catalog.regime
    gross = build_gross_placements(gen["scenarios"], catalog)
    gross_no_pea = gross.drop(columns=["pea_actions"])
    # Livret A : la formule nourrie par le GSE (taux court = zéro-coupon EIOPA 1 an,
    # inflation constante à 2,5 %) sert 2,88 % la première année, contre 1,70 % en
    # vigueur au 1er août 2026 (info.gouv.fr). Variante : même série abaissée de cet
    # écart, plancher réglementaire de 0,5 % conservé.
    gross_low_la = gross.copy()
    gross_low_la["livret_a"] = (gross_low_la["livret_a"] - LIVRET_A_GAP).clip(lower=0.005)
    cats = variants(catalog)
    scale, rules = load_consumption_scale(), load_retirement_rules()
    rng = np.random.default_rng(args.seed)
    rows = []
    for csp in ah.SAVINGS_GROUP:
        gamma = bc.lifecycle_preferences(csp).risk_aversion
        for i in range(args.n):
            h = ah.draw_household(csp, rng, regime, scale, income_growth=0.0,
                                  retirement=rules, reference_year=REFERENCE_YEAR)
            years = min(e.retirement_year or 30 for e in h.earners)
            horizon = int(min(max(years, 5), 30))
            total = h.current_savings * horizon
            if total <= 0:
                continue
            taxable = sum(e.taxable_income for e in h.earners)
            shares = household_shares(regime, adults=h.adults, dependents=len(h.child_ages))
            tmi = marginal_rate(regime, taxable, shares)
            profile = TaxProfile(invested_amount=total, couple=h.adults == 2,
                                 marginal_income_tax_rate=tmi)
            row: dict[str, object] = {"csp": csp, "agent": i, "horizon": horizon,
                                      "contributions": total, "gamma": gamma, "tmi": tmi}
            for name, cat in cats.items():
                w, mu, sd = optimum(gross, cat, profile, horizon, total, gamma)
                for pid, x in w.items():
                    row[f"{name}|w|{pid}"] = float(x)
                if name == "base":
                    for pid in mu.index:
                        row[f"mu|{pid}"] = float(mu[pid])
                        row[f"sd|{pid}"] = float(sd[pid])
            # Échelle : chaque enveloppe évaluée au montant que l'optimum lui donne
            # (policy_experiment, at_wrapper_scale), avec sortie en une fois, puis en
            # rachats annuels étalés sur --withdrawal-years ans.
            spread = (ah.retirement_duration(h) if args.withdrawal_years == "retraite"
                      else int(args.withdrawal_years))
            row["withdrawal_years"] = spread
            for label, years in (("echelle_av", 1), ("echelle_av+rachats", spread)):
                w, _, _ = pe.optimal_allocation(
                    gross, catalog, replace(profile, withdrawal_years=years), horizon, total,
                    gamma, at_wrapper_scale=True)
                for pid, x in w.items():
                    row[f"{label}|w|{pid}"] = float(x)
            # Horizon porté à 8 ans au moins : franchit le seuil de l'abattement AV.
            h8 = max(horizon, 8)
            p8 = replace(profile, invested_amount=h.current_savings * h8)
            w, _, _ = optimum(gross, catalog, p8, h8, h.current_savings * h8, gamma)
            for pid, x in w.items():
                row[f"horizon>=8|w|{pid}"] = float(x)
            w, _, _ = optimum(gross_low_la, catalog, profile, horizon, total, gamma)
            for pid, x in w.items():
                row[f"livret_a_1.7|w|{pid}"] = float(x)
            # PEA indisponible (plafond atteint par l'épargne existante, par ex.).
            w, _, _ = optimum(gross_no_pea, catalog, profile, horizon, total, gamma)
            for pid, x in w.items():
                row[f"sans_pea|w|{pid}"] = float(x)
            rows.append(row)
        print(f"{csp} : fait ({time.time() - t0:.0f} s)", flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(args.out, index=False)
    report(df)


def report(df: pd.DataFrame) -> None:
    pd.set_option("display.width", 220)
    print(f"\n{len(df)} foyers. Horizon : min {df.horizon.min()}, médiane "
          f"{df.horizon.median():.0f}, part < 8 ans {(df.horizon < 8).mean():.0%}.")
    print("\nTaux marginal d'imposition (part des foyers) :")
    print(df.tmi.value_counts(normalize=True).sort_index().round(2).to_string())

    names = sorted({c.split("|")[0] for c in df.columns if "|w|" in c},
                   key=lambda n: (n != "base", n))
    print("\nPart moyenne de l'assurance-vie dans l'optimum (tous supports AV), par CSP :")
    table = {}
    for n in names:
        cols = [f"{n}|w|{p}" for p in AV if f"{n}|w|{p}" in df.columns]
        table[n] = df[cols].sum(axis=1).groupby(df.csp).mean()
    print(pd.DataFrame(table).round(3).to_string())
    bands = pd.cut(df.horizon, [4, 7, 12, 20, 30], labels=["5-7", "8-12", "13-20", "21-30"])
    print("\nPart moyenne de l'assurance-vie, par horizon :")
    by_band = {n: df[[f"{n}|w|{p}" for p in AV if f"{n}|w|{p}" in df.columns]].sum(axis=1)
               .groupby(bands, observed=True).mean() for n in names}
    print(pd.DataFrame(by_band).round(3).to_string())

    for n in ("base", "echelle_av", "echelle_av+rachats", "av_sans_ir"):
        print(f"\nOptimum « {n} », poids moyen par placement et CSP :")
        w = df[[c for c in df.columns if c.startswith(f"{n}|w|")]]
        w.columns = [c.split("|")[2] for c in w.columns]
        print(w.groupby(df.csp).mean().round(3).to_string())

    print("\nPart des foyers dont le PEA est au plafond (versements > 150 000 €) et dont le "
          "Livret A est au plafond (poids x versements >= 22 950 €), optimum de référence :")
    capped = pd.DataFrame({
        "pea_plafond": df["base|w|pea_actions"] * df.contributions >= 150_000 - 1,
        "livret_a_plafond": df["base|w|livret_a"] * df.contributions >= 22_950 - 1,
    })
    print(capped.groupby(df.csp).mean().round(2).to_string())

    print("\nRendement net annualisé moyen (%), médiane sur les foyers, par horizon :")
    df["h_band"] = pd.cut(df.horizon, [4, 7, 12, 20, 30], labels=["5-7", "8-12", "13-20",
                                                                 "21-30"])
    mus = df[[c for c in df.columns if c.startswith("mu|")]] * 100
    mus.columns = [c[3:] for c in mus.columns]
    print(mus.groupby(df.h_band, observed=True).median().round(2).to_string())
    sds = df[[c for c in df.columns if c.startswith("sd|")]] * 100
    sds.columns = [c[3:] for c in sds.columns]
    print("\nVolatilité du rendement net annualisé (%), médiane :")
    print(sds.groupby(df.h_band, observed=True).median().round(2).to_string())

    print("\nÉcarts de rendement net annualisé (pb/an), médiane par horizon :")
    gaps = pd.DataFrame({
        "uc - pea": mus["av_uc_actions"] - mus["pea_actions"],
        "uc - cto_actions": mus["av_uc_actions"] - mus["cto_actions"],
        "fonds€ - livret_a": mus["av_fonds_euros"] - mus["livret_a"],
        "fonds€ - cto_oblig": mus["av_fonds_euros"] - mus["cto_obligations"],
    }) * 100
    print(gaps.groupby(df.h_band, observed=True).median().round(0).to_string())


if __name__ == "__main__":
    main()
