"""
Corrélations des chocs d'inflation du GSE, estimées sur données françaises.

Armel et Planchet (2018, tableau 5) donnent les corrélations taux / actions /
immobilier, pas l'inflation. Ce script estime les trois couples manquants, en
annuel sur 2000-2025 :

- inflation : log-variation de l'IPC Insee moyen annuel (idBank 001759970) ;
- taux court : variation de la moyenne annuelle de l'Euribor 3 mois (BCE) ;
- actions : log-rendement du CAC 40 prix, clôture de fin d'année ;
- immobilier : somme des log-rendements trimestriels de l'indice Insee des
  logements anciens (idBank 010567059, CVS).

L'inflation et l'immobilier sont autocorrélés : les corrélations portent sur
les innovations AR(1), comme ``estimate_re_rate_correlation.py``. Les
intervalles de confiance à 95 % suivent la transformation de Fisher.

Usage :
    python examples/estimate_shock_correlations.py
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from estimate_re_rate_correlation import EURIBOR, housing_log_returns

ROOT = Path(__file__).resolve().parents[1]
CPI = ROOT / "market_data" / "insee" / "ipc_001759970_annuel.csv"
CAC40 = ROOT / "market_data" / "euronext" / "cac40_cloture_fin_annee.csv"
WINDOWS = ((2000, 2025), (1996, 2025), (2000, 2019))


def annual_series() -> pd.DataFrame:
    """Inflation, variation de l'Euribor, rendement du CAC 40 et de l'immobilier, par année."""
    cpi = pd.read_csv(CPI).set_index("year")["cpi_annual_mean"]
    raw = pd.read_csv(EURIBOR)
    rate = pd.Series(raw.iloc[:, 2].astype(float).to_numpy() / 100.0,
                     index=pd.to_datetime(raw.iloc[:, 0]))
    euribor = rate.groupby(rate.index.year).mean()
    cac = pd.read_csv(CAC40).set_index("year")["cac40_close"]
    housing = housing_log_returns()
    housing_annual = housing.groupby(housing.index.year).sum()
    return pd.concat({
        "inflation": np.log(cpi).diff(),
        "euribor": euribor.diff(),
        "equity": np.log(cac).diff(),
        "real_estate": housing_annual,
    }, axis=1).dropna()


def innovations(series: pd.Series) -> pd.Series:
    """Résidus r_t − φ r_{t−1}, φ étant l'autocorrélation d'ordre 1."""
    phi = float(series.autocorr(1))
    result: pd.Series = (series - phi * series.shift()).dropna()
    return result


def fisher_interval(corr: float, n: int) -> tuple[float, float]:
    """Intervalle de confiance à 95 % d'une corrélation (transformation de Fisher)."""
    half = 1.96 / np.sqrt(n - 3)
    return float(np.tanh(np.arctanh(corr) - half)), float(np.tanh(np.arctanh(corr) + half))


def main() -> None:
    data = annual_series()
    for start, end in WINDOWS:
        window = data.loc[start:end]
        inflation = innovations(window["inflation"])
        others = {
            "taux court": window["euribor"],
            "actions": window["equity"],
            "immobilier": innovations(window["real_estate"]),
        }
        print(f"{start}-{end}")
        for label, series in others.items():
            joined = pd.concat([inflation, series], axis=1).dropna()
            corr = float(joined.iloc[:, 0].corr(joined.iloc[:, 1]))
            low, high = fisher_interval(corr, len(joined))
            print(f"  inflation / {label:<10} n = {len(joined):2d}  {corr:+.3f}  "
                  f"IC 95 % [{low:+.2f} ; {high:+.2f}]")
        joined = pd.concat([window["equity"], window["euribor"]], axis=1).dropna()
        corr = float(joined.iloc[:, 0].corr(joined.iloc[:, 1]))
        low, high = fisher_interval(corr, len(joined))
        print(f"  contrôle actions / taux court   {corr:+.3f}  IC 95 % [{low:+.2f} ; {high:+.2f}]")


if __name__ == "__main__":
    main()
