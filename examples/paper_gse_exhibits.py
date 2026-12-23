"""
Pièces du manuscrit qui décrivent le générateur de scénarios (§ 4 du cadrage JEDC).

Reprend, sur le code courant, la partie « GSE » du paquet de réplication v2
(``soumission-ejor-v2/code/run_exhibits.py``, figé sur le commit b325153) :

- distribution des séries simulées aux années 1, 10 et 30 (``tab_gse_fr.tex``) ;
- données d'entrée et leur source (``tab_inputs_fr.tex``), lues dans les
  hypothèses de marché, le régime et le catalogue versionnés ;
- test de martingale du déflateur sur ``--scenarios`` scénarios (graine) et sur
  ``--martingale-scenarios`` scénarios (graine + 1), figure et macros
  ``\\MartErrThirty`` et ``\\MartSeThirty`` (``numbers_gse_fr.tex``) ;
- éventails du taux court et de l'indice actions (``fig_gse_fans_fr.pdf``).

Les libellés de source du tableau des entrées sont ceux du manuscrit v2 : le
fichier d'hypothèses ne range pas encore une source par paramètre.

Usage : python examples/paper_gse_exhibits.py [--scenarios 1000]
        [--martingale-scenarios 10000] [--seed 42] [--out DIR]
"""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from investment_calculator.market_assumptions import load_market_assumptions  # noqa: E402
from investment_calculator.modules.scenario_generator import ScenarioGenerator  # noqa: E402
from investment_calculator.placement_catalog import load_placement_catalog  # noqa: E402
from investment_calculator.yield_curve import load_yield_curve  # noqa: E402

CURVE = "eiopa-fr-2026-09"
CATALOG = "fr-2026"
HORIZON = 30
SERIES = (("interest_rate", "Taux court"), ("stock_return", "Rendement actions"),
          ("real_estate_return", "Rendement immobilier"), ("bond_return", "Fonds obligataire"))


def git_commit() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return "inconnu"


def num(x: float, d: int = 2) -> str:
    s = f"{abs(x):,.{d}f}".replace(",", "\\,").replace(".", "{,}")
    return ("$-$" + s) if round(x, d) < 0 else s


def pct(x: float, d: int = 2) -> str:
    return num(100 * x, d) + "\\,\\%"


def table(caption: str, label: str, cols: str, header: str, rows: list[str], note: str) -> str:
    return (f"\\begin{{table}}[!htbp]\n\\centering\\small\n\\caption{{{caption}}}\\label{{{label}}}\n"
            f"\\begin{{tabular}}{{{cols}}}\n\\toprule\n{header}\\\\\n\\midrule\n"
            + "\n".join(rows) + f"\n\\bottomrule\n\\end{{tabular}}\n\\par\\footnotesize {note}\n\\end{{table}}\n")


def generate(n: int, seed: int) -> dict:
    return ScenarioGenerator(random_seed=seed).generate({
        "num_scenarios": n, "time_horizon": HORIZON, "timestep": 1.0, "use_stochastic": True,
        "currency": "EUR", "filter_explosive_rates": False, "yield_curve_id": CURVE})


def martingale(gen: dict, p0: np.ndarray) -> list[dict[str, float]]:
    """Écart relatif E[D(t)]/P(0,t) − 1 et son erreur-type de Monte-Carlo, par année."""
    d = gen["deflators"].drop(columns=["scenario_id"]).to_numpy(float)
    return [{"t": t, "rel_err": float(d[:, t - 1].mean() / p0[t] - 1),
             "mc_se_rel": float(d[:, t - 1].std(ddof=1) / np.sqrt(len(d)) / p0[t])}
            for t in range(1, d.shape[1] + 1)]


def series_stats(scen) -> tuple[dict, dict[str, np.ndarray]]:
    s = scen.sort_values(["scenario_id", "time_period"])
    n = s["scenario_id"].nunique()
    mats = {c: s[c].to_numpy(float).reshape(n, -1) for c, _ in SERIES}
    stats = {c: {str(t): {"mean": float(m[:, t - 1].mean()), "sd": float(m[:, t - 1].std(ddof=1)),
                          "p5": float(np.percentile(m[:, t - 1], 5)),
                          "p95": float(np.percentile(m[:, t - 1], 95))} for t in (1, 10, 30)}
             for c, m in mats.items()}
    r = mats["interest_rate"]
    stats["share_rate_paths_outside_m5_p10"] = float(((r < -0.05) | (r > 0.10)).any(axis=1).mean())
    stats["n_scenarios"] = int(n)
    return stats, mats


def inputs_rows(gen: dict, curve_status: str, n: int, seed: int) -> list[str]:
    ma = load_market_assumptions()
    catalog = load_placement_catalog(CATALOG)
    cal = gen["metadata"]["calibration_info"]
    hw = cal.get("hull_white_calibration", {})
    rows = [
        ("Courbe des taux", f"EIOPA {cal.get('yield_curve_vintage_date', '')}", f"statut : {curve_status}"),
        ("Hull-White $a$, $\\sigma$",
         f"{num(ma.hull_white_mean_reversion_speed, 5)} ; {num(1e4 * ma.hull_white_volatility)} pb",
         f"swaptions {hw.get('swaption_surface_id', '?')}, RMSE {num(hw.get('rmse_bp', float('nan')))} pb"),
        ("Prime de risque actions", pct(cal["equity_risk_premium"], 1), "Damodaran ; Vernimmen"),
        ("Prime de risque immobilière", pct(cal["real_estate_risk_premium"], 1), "Newmark (secondaire)"),
        ("Immobilier $a$, $\\sigma$",
         f"{num(ma.real_estate_mean_reversion, 3)} ; {pct(ma.real_estate_instantaneous_volatility)}",
         "INSEE 010567059, 2000--2025"),
        ("Corrélation taux--immobilier", pct(ma.real_estate_rate_correlation, 1), "Armel et Planchet (2018)"),
        ("Prime de terme 10 ans", pct(ma.term_premium_10y, 2), "Hördahl, Sobrun et Turner (2016)"),
        ("Volatilité actions", pct(ma.equity_volatility, 1), "CAC 40, 1988--2025"),
        ("Rendement du dividende", pct(ma.dividend_yield, 1), "CAC 40 GR / CAC 40, 1988--2015"),
        ("Inflation, moyenne et volatilité", f"{pct(ma.inflation_mean, 1)} ; {pct(ma.inflation_volatility, 1)}",
         "cible BCE ; IPC Insee 2000--2025"),
        ("Inflation, persistance AR(1)", num(ma.inflation_persistence, 2), "IPC Insee 2000--2025"),
        ("Maturité du fonds obligataire", f"{num(ma.bond_fund_maturity_years, 0)} ans", "hypothèse, non sourcée"),
        ("Taux de distribution SCPI", pct(ma.real_estate_fund_distribution_rate), "ASPIM/IEIF 2025"),
        ("Régime fiscal", catalog.regime.id, f"statut : {catalog.regime.status}"),
        ("Catalogue", catalog.id, f"statut : {catalog.status}"),
        ("Scénarios ; graine", f"{n} ; {seed}", ""),
    ]
    return [f"{a} & {b} & {c}\\\\" for a, b, c in rows]


def figures(out: Path, mart: list[dict], mart_big: list[dict], n_big: int, mats: dict, n: int) -> None:
    plt.rcParams.update({"font.family": "serif", "font.size": 9})
    blue, orange = "#2a78d6", "#eb6834"
    fig, ax = plt.subplots(figsize=(4.2, 2.6))
    for m, color, marker, label in ((mart, blue, "o", f"{n} scénarios"),
                                    (mart_big, orange, "s", f"{n_big} scénarios")):
        t = [x["t"] for x in m]
        err = np.array([x["rel_err"] for x in m]) * 100
        se = np.array([x["mc_se_rel"] for x in m]) * 100
        ax.fill_between(t, -2 * se, 2 * se, color=color, alpha=0.18, lw=0)
        ax.plot(t, err, color=color, lw=2, marker=marker, ms=3, label=label)
    ax.axhline(0, color="#52514e", lw=0.8)
    ax.set_xlabel("Années")
    ax.set_ylabel("E[D(t)] / P(0,t) − 1 (%)")
    ax.legend(frameon=False, fontsize=7, title="bandes : ±2 erreurs-types", title_fontsize=7)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(out / "fig_martingale_fr.pdf", metadata={"CreationDate": None})
    plt.close(fig)

    t = np.arange(1, HORIZON + 1)
    fig, axes = plt.subplots(1, 2, figsize=(6.6, 2.6))
    for ax, paths, color, label in ((axes[0], mats["interest_rate"] * 100, blue, "Taux court (%)"),
                                    (axes[1], np.cumprod(1 + mats["stock_return"], axis=1), orange,
                                     "Indice actions (base 1)")):
        q = np.percentile(paths, [5, 25, 50, 75, 95], axis=0)
        ax.fill_between(t, q[0], q[4], color=color, alpha=0.18, lw=0)
        ax.fill_between(t, q[1], q[3], color=color, alpha=0.35, lw=0)
        ax.plot(t, q[2], color=color, lw=2)
        ax.set_ylabel(label)
        ax.set_xlabel("Années")
        ax.spines[["top", "right"]].set_visible(False)
    axes[1].set_yscale("log")
    fig.tight_layout()
    fig.savefig(out / "fig_gse_fans_fr.pdf", metadata={"CreationDate": None})
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenarios", type=int, default=1000)
    parser.add_argument("--martingale-scenarios", type=int, default=10000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", type=Path, default=Path("outputs/paper_gse"))
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    commit = git_commit()

    curve = load_yield_curve(CURVE, dt=1.0)
    p0 = curve.get_bond_prices(HORIZON + 1)
    gen = generate(args.scenarios, args.seed)
    big = generate(args.martingale_scenarios, args.seed + 1)
    stats, mats = series_stats(gen["scenarios"])
    mart, mart_big = martingale(gen, p0), martingale(big, p0)

    rows = [f"{label} & {t} & {pct(x['mean'])} & {pct(x['sd'])} & {pct(x['p5'])} & {pct(x['p95'])}\\\\"
            for col, label in SERIES for t, x in stats[col].items()]
    (args.out / "tab_gse_fr.tex").write_text(table(
        "Distribution des séries simulées, par année de projection", "tab:gse", "lrrrrr",
        "Série & Année & Moyenne & Écart-type & P5 & P95", rows,
        f"{stats['n_scenarios']} scénarios, graine {args.seed}. Part des trajectoires de taux sortant de "
        f"$[-5\\,\\%, 10\\,\\%]$ : {pct(stats['share_rate_paths_outside_m5_p10'], 1)} (non filtrées)."),
        encoding="utf-8")
    (args.out / "tab_inputs_fr.tex").write_text(table(
        "Données d'entrée et leur source", "tab:inputs",
        r"p{0.29\textwidth}p{0.18\textwidth}p{0.41\textwidth}", "Paramètre & Valeur & Source",
        inputs_rows(gen, curve.status, args.scenarios, args.seed),
        f"Commit du dépôt : \\texttt{{{commit[:7]}}}."), encoding="utf-8")
    macros = {"MartErrThirty": pct(mart_big[-1]["rel_err"]), "MartSeThirty": pct(mart_big[-1]["mc_se_rel"]),
              "MartScenarios": f"{args.martingale_scenarios:,}".replace(",", "\\,"),
              "GseCommit": commit[:7]}
    (args.out / "numbers_gse_fr.tex").write_text(
        "% Écrit par examples/paper_gse_exhibits.py : ne pas modifier à la main.\n"
        + "".join(f"\\newcommand{{\\{k}}}{{{v}}}\n" for k, v in macros.items()), encoding="utf-8")
    figures(args.out, mart, mart_big, args.martingale_scenarios, mats, args.scenarios)
    (args.out / "gse.json").write_text(json.dumps({
        "commit": commit, "seed": args.seed, "curve": CURVE, "curve_status": curve.status,
        "series": stats, "deflator_martingale": mart,
        "deflator_martingale_big": {"n": args.martingale_scenarios, "seed": args.seed + 1, "by_year": mart_big},
    }, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"Martingale du déflateur à {HORIZON} ans ({args.martingale_scenarios} scénarios) : "
          f"{100 * mart_big[-1]['rel_err']:+.2f} % (erreur-type {100 * mart_big[-1]['mc_se_rel']:.2f} %)")
    print(f"Écrit dans {args.out}/")


if __name__ == "__main__":
    main()
