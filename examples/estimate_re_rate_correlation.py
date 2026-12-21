"""
Estimation propre de la corrélation immobilier / taux court (contrôle de ρ).

Le générateur corrèle les chocs de l'immobilier et ceux du taux court
(real_estate.dynamics.rate_correlation, −3,9 % d'après Armel et Planchet 2018).
Ce script mesure la même grandeur sur données françaises :

- immobilier : log-rendements trimestriels de l'indice INSEE des prix des
  logements anciens (idBank 010567059, CVS), market_data/insee ;
- taux court : variation trimestrielle de l'Euribor 3 mois (moyenne trimestrielle
  de la série mensuelle BCE FM.M.U2.EUR.RT.MM.EURIBOR3MD_.HSTA), market_data/ecb.

Les rendements immobiliers sont très autocorrélés (≈ 0,9) : la corrélation des
chocs se mesure sur les innovations r_t − φ r_{t−1}, pas sur les rendements
bruts, qui mêlent le cycle commun. L'intervalle de confiance à 95 % suit la
transformation de Fisher.

Usage :
    python examples/estimate_re_rate_correlation.py
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
HOUSING = ROOT / "market_data" / "insee" / "ipla_010567059_cvs.csv"
EURIBOR = ROOT / "market_data" / "ecb" / "euribor3m_mensuel_FM.M.U2.EUR.RT.MM.EURIBOR3MD_.HSTA.csv"
WINDOWS = (("2000Q1", "2025Q4"), ("2000Q1", "2019Q4"), ("2008Q1", "2025Q4"))


def housing_log_returns() -> pd.Series:
    """Log-rendements trimestriels de l'indice des logements anciens."""
    raw = pd.read_csv(HOUSING, sep=";", skiprows=4, header=None, names=["period", "value", "code"])
    raw = raw[raw["period"].str.match(r"\d{4}-T\d")]
    index = pd.PeriodIndex([p.replace("-T", "Q") for p in raw["period"]], freq="Q")
    level = pd.Series(raw["value"].astype(float).to_numpy(), index=index)
    returns: pd.Series = np.log(level).diff()
    return returns


def euribor_changes() -> pd.Series:
    """Variation trimestrielle (en décimal) de la moyenne trimestrielle de l'Euribor 3 mois."""
    raw = pd.read_csv(EURIBOR)
    rate = pd.Series(raw.iloc[:, 2].astype(float).to_numpy() / 100.0,
                     index=pd.to_datetime(raw.iloc[:, 0]))
    quarterly = rate.resample("QE").mean()
    quarterly.index = quarterly.index.to_period("Q")
    changes: pd.Series = quarterly.diff()
    return changes


def main() -> None:
    data = pd.concat({"housing": housing_log_returns(), "euribor": euribor_changes()},
                     axis=1).dropna()
    print(f"{'fenêtre':>17} {'n':>4} {'φ':>6} {'corr brute':>11} {'corr innov.':>12} {'IC 95 %':>18}")
    for start, end in WINDOWS:
        window = data.loc[start:end]
        phi = float(window["housing"].autocorr(1))
        innovations = (window["housing"] - phi * window["housing"].shift()).dropna()
        rate = window["euribor"].loc[innovations.index]
        raw_corr = float(window["housing"].corr(window["euribor"]))
        corr = float(innovations.corr(rate))
        half = 1.96 / np.sqrt(len(innovations) - 3)
        low, high = np.tanh(np.arctanh(corr) - half), np.tanh(np.arctanh(corr) + half)
        print(f"{start}-{end} {len(innovations):4d} {phi:6.3f} {raw_corr:+11.3f} {corr:+12.3f} "
              f"[{low:+.3f} ; {high:+.3f}]")


if __name__ == "__main__":
    main()
