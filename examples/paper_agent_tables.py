"""
Tables de la section « population d'agents » du manuscrit (cadrage JEDC).

Pour chaque CSP active, ``--n`` foyers sont tirés (agent_household, graine
fixée) et leurs marges sont comparées à celles des tableaux publics qui ont
servi au tirage :

- patrimoine net : D1, médiane, D9 et moyenne (enquête Patrimoine 2020-2021) ;
- niveau de vie : médiane et moyenne (ERFS 2024), revenu disponible tiré
  divisé par les unités de consommation du foyer ;
- détention d'assurance-vie et de valeurs mobilières (Patrimoine 2021) ;
- taille moyenne du foyer (recensement 2023, MEN1, somme des PCS détaillées de
  la CSP), « 6 personnes ou plus » compté 6 des deux côtés.

Ce sont des contrôles de calage (les cibles sont celles du tirage), pas des
validations : les validations sur des cibles indépendantes sont dans
``check_retirees.py``.

Usage : python examples/paper_agent_tables.py [--n 5000] [--seed 42] [--out DIR]
Écrit ``tab_calage_fr.tex``, ``tab_preferences_fr.tex``,
``numbers_calage_fr.tex`` (macros des chiffres cités dans le texte) et
``calage.json`` dans ``--out`` (défaut : ``outputs/paper_agents``).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from investment_calculator.modules import agent_household as ah
from investment_calculator.modules import agent_profiles as ap
from investment_calculator.modules import benchmark_consumption as bc
from investment_calculator.modules.consumption_units import load_consumption_scale
from investment_calculator.tax_regime import load_regime

LABELS = {
    "agriculteur": "Agriculteurs", "artisan_commercant": "Artisans, commerçants",
    "profession_liberale": "Prof. libérales", "cadre": "Cadres",
    "profession_intermediaire": "Prof. intermédiaires", "employe": "Employés",
    "ouvrier": "Ouvriers",
}
SIZE_VALUES = dict(zip(ah.SIZE_COLUMNS, (1, 2, 3, 4, 5, 6), strict=True))


def published(csp: str, data: ap.AgentData, sizes: pd.DataFrame) -> dict[str, float]:
    """Cibles publiées de la CSP, dans la nomenclature du tirage."""
    w = data.wealth.loc[csp]
    ls = data.living_standard.loc[ap.CSP_GROUPS[csp]["income"]]
    groups = list(ap.CSP_GROUPS[csp]["holdings"])
    h = data.holdings.loc[groups]
    weights = h["share_households"] / h["share_households"].sum()
    size_row = sizes.loc[[csp], list(ah.SIZE_COLUMNS)].astype(float).sum()
    return {
        "wealth_d1": float(w["net_d1"]), "wealth_median": float(w["net_median"]),
        "wealth_d9": float(w["net_d9"]), "wealth_mean": float(w["net_mean"]),
        "ls_median": float(ls["median"]), "ls_mean": float(ls["mean"]),
        "life_insurance": float((h["life_insurance"] * weights).sum()) / 100,
        "securities": float((h["securities"] * weights).sum()) / 100,
        "size_mean": float(sum(SIZE_VALUES[c] * v for c, v in size_row.items()) / size_row.sum()),
    }


def drawn(households: list[ah.AgentHousehold]) -> dict[str, float]:
    """Mêmes marges sur les foyers tirés."""
    wealth = np.array([h.net_wealth for h in households])
    ls = np.array([h.disposable_income / h.consumption_units for h in households])
    size = np.array([min(h.adults + len(h.child_ages), 6) for h in households])
    return {
        "wealth_d1": float(np.quantile(wealth, 0.1)),
        "wealth_median": float(np.median(wealth)),
        "wealth_d9": float(np.quantile(wealth, 0.9)), "wealth_mean": float(wealth.mean()),
        "ls_median": float(np.median(ls)), "ls_mean": float(ls.mean()),
        "life_insurance": float(np.mean([h.holdings["life_insurance"] for h in households])),
        "securities": float(np.mean([h.holdings["securities"] for h in households])),
        "size_mean": float(size.mean()),
    }


def _k(x: float) -> str:
    """Montant en milliers d'euros, séparateur décimal français."""
    return f"{x / 1000:.1f}".replace(".", "{,}")


def _pct(x: float) -> str:
    return f"{100 * x:.0f}"


def _dec(x: float) -> str:
    return f"{x:.2f}".replace(".", "{,}")


def latex_table(rows: dict[str, dict[str, dict[str, float]]], n: int, seed: int) -> str:
    cols = [("wealth_median", _k), ("wealth_mean", _k), ("wealth_d9", _k), ("ls_median", _k),
            ("ls_mean", _k), ("life_insurance", _pct), ("securities", _pct), ("size_mean", _dec)]
    lines = [
        r"\begin{table}[!htbp]\centering\footnotesize",
        r"\caption{Contrôle de calage : marges des foyers tirés (T) et marges publiées (P), "
        rf"par CSP de la personne de référence ; {n} foyers par CSP, graine {seed}. "
        r"Patrimoine net en k\euro{} de 2021, niveau de vie en k\euro{} de 2024 par unité de "
        r"consommation, détention en \%.}\label{tab:calage}",
        r"\resizebox{\textwidth}{!}{%",
        r"\begin{tabular}{l" + "rr" * len(cols) + "}", r"\toprule",
        r" & \multicolumn{2}{c}{Patr. médian} & \multicolumn{2}{c}{Patr. moyen} & "
        r"\multicolumn{2}{c}{Patr. D9} & \multicolumn{2}{c}{NdV médian} & "
        r"\multicolumn{2}{c}{NdV moyen} & \multicolumn{2}{c}{Ass.-vie} & "
        r"\multicolumn{2}{c}{Val. mob.} & \multicolumn{2}{c}{Taille} \\",
        " & " + " & ".join(["T & P"] * len(cols)) + r" \\", r"\midrule",
    ]
    for csp, r in rows.items():
        cells = [f"{fmt(r['drawn'][c])} & {fmt(r['published'][c])}" for c, fmt in cols]
        lines.append(LABELS[csp] + " & " + " & ".join(cells) + r" \\")
    lines += [r"\bottomrule", r"\end{tabular}}", r"\end{table}", ""]
    return "\n".join(lines)


def latex_preferences() -> str:
    """Préférences par CSP (Cagetti 2003) et b par rang de patrimoine (Arrondel et al. 2015)."""
    lines = [
        r"\begin{table}[!htbp]\centering\footnotesize",
        r"\caption{Préférences des agents actifs : $\gamma$ (aversion au risque, aussi $\lambda$ "
        r"de l'optimisation de portefeuille) et $\beta$ (facteur d'escompte du cycle de vie), "
        r"médianes PSID de \citet[tableau 2]{cagetti2003} selon le diplôme rattaché à la CSP ; "
        r"$r$ = taux réel supposé par Cagetti.}\label{tab:prefs}",
        r"\begin{tabular}{llrrr}", r"\toprule",
        r"CSP & Diplôme rattaché & $\gamma$ & $\beta$ & $r$ \\", r"\midrule",
    ]
    names = {"college": "supérieur", "high_school": "bac", "no_high_school": "sans diplôme"}
    for csp in ah.SAVINGS_GROUP:
        p = bc.lifecycle_preferences(csp)
        beta = f"{p.discount_factor:.3f}".replace(".", "{,}")
        lines.append(f"{LABELS[csp]} & {names[p.source_group]} & {_dec(p.risk_aversion)} & "
                     f"{beta} & {_pct(p.return_rate)}\\,\\% \\\\")
    lines += [r"\midrule", r"\multicolumn{5}{p{0.75\textwidth}}{Règle fixe $C=aY+bW$ : "
              r"$b$ par rang de patrimoine net, \citet[tableau 4, A]{arrondel2015}} \\"]
    table = pd.read_csv(bc.LITERATURE_DIR / "arrondel_2015_wealth_propensity.csv")
    for _, row in table.iterrows():
        lo, hi = int(row["net_wealth_percentile_from"]), int(row["net_wealth_percentile_to"])
        b = f"{row['wealth_propensity']:.3f}".replace(".", "{,}")
        lines.append(rf"\multicolumn{{2}}{{l}}{{\quad centiles {lo} à {hi}}} & "
                     rf"\multicolumn{{3}}{{r}}{{$b = {b}$}} \\")
    lines += [r"\bottomrule", r"\end{tabular}", r"\end{table}", ""]
    return "\n".join(lines)


def latex_numbers(rows: dict[str, dict[str, dict[str, float]]], n: int, seed: int) -> str:
    """Macros LaTeX des chiffres cités dans le texte de la section."""
    def gap(csp: str, key: str) -> float:
        r = rows[csp]
        return r["drawn"][key] / r["published"][key] - 1

    def max_gap(key: str) -> float:
        return max(abs(gap(c, key)) for c in rows)

    def pct(x: float) -> str:
        return f"{100 * x:.1f}".replace(".", "{,}") + r"\,\%"

    max_points = max(abs(r["drawn"][k] - r["published"][k]) for r in rows.values()
                     for k in ("life_insurance", "securities"))
    macros = {
        "CalN": f"{n:,}".replace(",", r"\,"), "CalSeed": str(seed),
        "CalMaxGapWealthMedian": pct(max_gap("wealth_median")),
        "CalMaxGapLsMedian": pct(max_gap("ls_median")),
        "CalMaxGapLsMean": pct(max_gap("ls_mean")),
        "CalGapWealthMeanAgr": pct(gap("agriculteur", "wealth_mean")),
        "CalMaxGapHoldingsPts": f"{100 * max_points:.1f}".replace(".", "{,}"),
        "CalSizeAgrT": _dec(rows["agriculteur"]["drawn"]["size_mean"]),
        "CalSizeAgrP": _dec(rows["agriculteur"]["published"]["size_mean"]),
        "CalSizeArtT": _dec(rows["artisan_commercant"]["drawn"]["size_mean"]),
        "CalSizeArtP": _dec(rows["artisan_commercant"]["published"]["size_mean"]),
    }
    return "\n".join(rf"\newcommand{{\{k}}}{{{v}}}" for k, v in macros.items()) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=5000, help="foyers par CSP")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", type=Path, default=Path("outputs/paper_agents"))
    args = parser.parse_args()
    regime, scale = load_regime("FR", 2026), load_consumption_scale()
    data = ap.load_agent_data()
    sizes = pd.read_csv(ap.DATA_DIR / "menages_taille_csp_2023.csv").set_index("csp")
    rng = np.random.default_rng(args.seed)
    rows = {}
    for csp in ah.SAVINGS_GROUP:
        households = [ah.draw_household(csp, rng, regime, scale, income_growth=0.0)
                      for _ in range(args.n)]
        rows[csp] = {"drawn": drawn(households), "published": published(csp, data, sizes)}
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "tab_calage_fr.tex").write_text(latex_table(rows, args.n, args.seed),
                                                encoding="utf-8")
    (args.out / "numbers_calage_fr.tex").write_text(latex_numbers(rows, args.n, args.seed),
                                                    encoding="utf-8")
    (args.out / "tab_preferences_fr.tex").write_text(latex_preferences(), encoding="utf-8")
    (args.out / "calage.json").write_text(
        json.dumps({"n": args.n, "seed": args.seed, "rows": rows}, indent=2,
                   ensure_ascii=False), encoding="utf-8")
    table = pd.DataFrame({(csp, side): r[side] for csp, r in rows.items()
                          for side in ("drawn", "published")}).T
    pd.set_option("display.width", 220)
    print(table.round(3).to_string())
    print(f"\nÉcrit dans {args.out}/")


if __name__ == "__main__":
    main()
