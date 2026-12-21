"""
Volatilité et rendement du dividende des actions françaises (CAC 40 et CAC 40 GR).

- Volatilité : écart-type (ddof = 1) des log-rendements annuels du CAC 40,
  1988-2025 (38 années depuis la création de l'indice). Le générateur tire un
  rendement par an : c'est le moment à reproduire.
- Dividende : écart annuel moyen entre le CAC 40 GR (dividendes bruts
  réinvestis) et le CAC 40, (1 + R_GR) / (1 + R_CAC) − 1, sur 1988-2015 ; la
  série GR fournie s'arrête en 2015.

Usage :
    python examples/estimate_equity_parameters.py
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

DATA = Path(__file__).resolve().parents[1] / "market_data" / "euronext" / "cac40_cloture_fin_annee.csv"


def load_closes() -> pd.DataFrame:
    """Clôtures de fin d'année, indexées par année."""
    return pd.read_csv(DATA, index_col="year")


def equity_volatility(closes: pd.DataFrame, start: int = 1988, end: int = 2025) -> float:
    """Écart-type des log-rendements annuels du CAC 40."""
    returns = np.log(closes["cac40_close"]).diff().loc[start:end]
    return float(returns.std(ddof=1))


def dividend_yields(closes: pd.DataFrame, start: int = 1988, end: int = 2015) -> pd.Series:
    """Rendement annuel du dividende : écart entre CAC 40 GR et CAC 40."""
    returns = closes[["cac40_close", "cac40_gr_close"]].pct_change().loc[start:end]
    yields: pd.Series = (1.0 + returns["cac40_gr_close"]) / (1.0 + returns["cac40_close"]) - 1.0
    return yields


def main() -> None:
    closes = load_closes()
    print(f"Volatilité annuelle du CAC 40, 1988-2025 : {equity_volatility(closes):.2%}")
    print(f"  dont 2000-2025 : {equity_volatility(closes, 2000):.2%}")
    yields = dividend_yields(closes)
    print(f"Rendement du dividende (CAC 40 GR − CAC 40), 1988-2015 : moyenne {yields.mean():.2%}, "
          f"médiane {yields.median():.2%}, de {yields.min():.2%} à {yields.max():.2%}")
    for start, end in ((1988, 1999), (2000, 2015)):
        print(f"  {start}-{end} : {yields.loc[start:end].mean():.2%}")


if __name__ == "__main__":
    main()
