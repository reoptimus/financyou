"""
Coût d'une allocation optimisée avant impôt, mesuré après impôt, par horizon.

Reprise dans le dépôt du script d'étude ``paper_exhibits.py`` (dossier du
papier), cassé deux fois par des évolutions de l'API : le garder ici le fait
tourner à chaque modification du code.

Pour chaque horizon H et aversion λ, deux optima moyenne-variance sont calculés
sur les mêmes scénarios : l'un sur les rendements nets de frais mais avant impôt,
l'autre après impôt (régime fr-2026). La perte est l'écart d'équivalent certain
après impôt, μ − λ·H/2·w'Σw (même pénalité qu'optimize_horizon, ADR 0004), en
points de base par an.

Foyer d'étude (choix d'expérience, pas une donnée) : celui du manuscrit v2,
couple sans enfant, 60 000 € de revenu imposable, 6 000 € versés par an.

Usage : python examples/paper_tax_gap.py [--mode stochastic|simple]
        [--scenarios 1000] [--seed 42] [--out FICHIER.json]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from investment_calculator.modules.household_tax import household_shares, marginal_rate
from investment_calculator.modules.net_returns import NetReturns, TaxProfile, _paths, build_net_returns
from investment_calculator.modules.placement_optimizer import optimize_horizon, placement_constraints
from investment_calculator.modules.placements import build_gross_placements, entry_fee_rates
from investment_calculator.modules.scenario_generator import ScenarioGenerator
from investment_calculator.placement_catalog import load_placement_catalog

HORIZONS = [5, 10, 20]
LAMBDAS = [2.0, 5.0, 10.0]
TAXABLE_INCOME = 60000.0  # foyer d'étude du manuscrit v2
ADULTS = 2
ANNUAL = 6000.0  # versement annuel de l'exemple d'étude (paramètre, pas une donnée)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("stochastic", "simple"), default="stochastic")
    parser.add_argument("--scenarios", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", type=Path, default=Path("outputs/paper_tax_gap.json"))
    args = parser.parse_args()

    scen = ScenarioGenerator(random_seed=args.seed).generate({
        "num_scenarios": args.scenarios, "time_horizon": 30, "timestep": 1.0,
        "use_stochastic": args.mode == "stochastic", "currency": "EUR",
        "filter_explosive_rates": False, "yield_curve_id": "eiopa-fr-2026-09"})["scenarios"]
    catalog = load_placement_catalog("fr-2026")
    gross = build_gross_placements(scen, catalog)
    ids = list(gross.columns)
    ordered = gross.sort_index()
    n_s = ordered.index.get_level_values(0).nunique()
    tensor = ordered.to_numpy(float).reshape(n_s, -1, len(ids))
    fees = entry_fee_rates(catalog, ids)
    regime = catalog.regime
    tmi = marginal_rate(regime, TAXABLE_INCOME, household_shares(regime, adults=ADULTS, dependents=0))

    # Avant impôt : mêmes frais, aucun impôt annuel ni de sortie.
    pre = np.empty((n_s, len(HORIZONS), len(ids)))
    for p, pid in enumerate(ids):
        value = _paths(tensor[:, :, p], fees[pid], None, 0.0)[0]
        for h_i, h in enumerate(HORIZONS):
            pre[:, h_i, p] = value[:, h]
    net_pre = NetReturns(pre, list(dict.fromkeys(ordered.index.get_level_values(0))), HORIZONS, ids)

    results: dict = {"mode": args.mode, "seed": args.seed, "n_scenarios": n_s, "placements": ids,
                     "household": {"adults": ADULTS, "taxable_income": TAXABLE_INCOME, "marginal_rate": tmi},
                     "horizons": {}}
    for h in HORIZONS:
        total = ANNUAL * h
        net_post = build_net_returns(gross, catalog, TaxProfile(
            invested_amount=total, couple=ADULTS == 2, marginal_income_tax_rate=tmi), [h])
        cons = placement_constraints(catalog, ids, total_contributions=total, n_periods=h)
        mu_post = net_post.annualized(h).mean().to_numpy()
        cov_post = net_post.annualized(h).cov().to_numpy()
        rows: dict = {"mean_pre": dict(zip(ids, net_pre.annualized(h).mean().round(5))),
                      "mean_post": dict(zip(ids, mu_post.round(5))), "by_lambda": {}}
        for lam in LAMBDAS:
            a = optimize_horizon(net_pre, h, cons, objective="mean_variance", risk_aversion=lam).weights.to_numpy()
            b = optimize_horizon(net_post, h, cons, objective="mean_variance", risk_aversion=lam).weights.to_numpy()

            def ce(w: np.ndarray, lam: float = lam, h: int = h) -> float:
                return float(w @ mu_post - lam * h / 2 * w @ cov_post @ w)

            rows["by_lambda"][str(lam)] = {
                "w_pre": dict(zip(ids, a.round(4))), "w_post": dict(zip(ids, b.round(4))),
                "turnover": float(np.abs(a - b).sum() / 2), "ce_loss_bp": (ce(b) - ce(a)) * 1e4}
        results["horizons"][str(h)] = rows

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(results, indent=1, default=float), encoding="utf-8")
    print(f"Perte de l'optimisation avant impôt ({args.mode}, {n_s} scénarios), pb/an :")
    for h, rows in results["horizons"].items():
        print(f"  H = {h:>2} ans : " + ", ".join(
            f"λ = {lam:g} : {r['ce_loss_bp']:.1f}" for lam, r in
            ((float(k), v) for k, v in rows["by_lambda"].items())))
    print(f"Écrit dans {args.out}")


if __name__ == "__main__":
    main()
