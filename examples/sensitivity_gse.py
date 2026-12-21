"""
Sensibilité du générateur de scénarios à deux hypothèses non tranchées.

- ``re_rate_correlation`` : corrélation immobilier / taux. Valeur retenue −3,9 %
  (Armel et Planchet 2018, tableau 5, modèles Hull-White et G2++) ; la matrice LMM
  du même article donne +3,9 %. Variantes : −3,9 %, 0, +3,9 %.
- ``hw_volatility`` : σ de Hull-White, calé sur des swaptions Bloomberg de 2018
  et appliqué à la courbe EIOPA 2026-09. Variantes : σ × 0,5, × 1, × 1,5.

Pour chaque variante : rendements annualisés moyens et écarts-types des actions,
du fonds obligataire et de l'immobilier à 10, 20 et 30 ans, graine 42, courbe
EIOPA 2026-09, sans filtre des taux explosifs (comme les scripts du papier), et
la part des trajectoires dont le taux court sort de [−5 %, +10 %].

Usage :
    python examples/sensitivity_gse.py [--parameter re_rate_correlation|hw_volatility]
                                       [--scenarios 1000]
"""

from __future__ import annotations

import argparse
import logging

import numpy as np

from investment_calculator.market_assumptions import load_market_assumptions
from investment_calculator.modules.scenario_generator import ScenarioGenerator

HORIZONS = (10, 20, 30)
SERIES = {"actions": "stock_return", "obligations": "bond_return",
          "immobilier": "real_estate_return"}


def variants(parameter: str) -> tuple[float, ...]:
    """Valeurs testées : la valeur retenue d'abord."""
    assumptions = load_market_assumptions()
    if parameter == "re_rate_correlation":
        rho = assumptions.real_estate_rate_correlation
        return (rho, 0.0, -rho)
    if parameter == "hw_volatility":
        sigma = assumptions.hull_white_volatility
        return (sigma, 0.5 * sigma, 1.5 * sigma)
    raise ValueError(
        f"Paramètre {parameter!r} non prévu : choisissez re_rate_correlation ou hw_volatility."
    )


def simulate(parameter: str, value: float, n_scenarios: int) -> dict[str, np.ndarray]:
    """Rendements annuels simples par série (une ligne par scénario) et taux courts."""
    result = ScenarioGenerator(random_seed=42).generate({
        "num_scenarios": n_scenarios, "time_horizon": max(HORIZONS), "timestep": 1.0,
        "use_stochastic": True, "currency": "EUR", "filter_explosive_rates": False,
        "yield_curve_id": "eiopa-fr-2026-09", "economic_params": {parameter: value},
    })
    frame = result["scenarios"].sort_values(["scenario_id", "time_period"])
    by_scenario = frame.groupby("scenario_id")
    paths = {name: np.array(by_scenario[column].apply(list).tolist())
             for name, column in SERIES.items()}
    paths["taux"] = np.array(by_scenario["interest_rate"].apply(list).tolist())
    return paths


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--parameter", default="re_rate_correlation",
                        choices=("re_rate_correlation", "hw_volatility"))
    parser.add_argument("--scenarios", type=int, default=1000)
    args = parser.parse_args()
    logging.disable(logging.WARNING)

    values = variants(args.parameter)
    print(f"{args.parameter} : valeur retenue {values[0]:+.6f} ; graine 42, "
          f"{args.scenarios} scénarios ; moyenne (écart-type) des rendements annualisés")
    print(f"{'valeur':>10} {'série':>12} " + " ".join(f"{h:>18d} ans" for h in HORIZONS)
          + f" {'taux hors bornes':>17}")
    means: dict[tuple[float, str, int], float] = {}
    for value in values:
        paths = simulate(args.parameter, value, args.scenarios)
        rates = paths.pop("taux")
        outside = float(np.mean(((rates < -0.05) | (rates > 0.10)).any(axis=1)))
        for name, returns in paths.items():
            cells = []
            for horizon in HORIZONS:
                annual = np.prod(1.0 + returns[:, :horizon], axis=1) ** (1.0 / horizon) - 1.0
                means[(value, name, horizon)] = float(annual.mean())
                cells.append(f"{annual.mean():9.3%} ({annual.std():6.3%})")
            print(f"{value:+10.6f} {name:>12} " + " ".join(cells) + f" {outside:17.1%}")
    print("Écart de moyenne à la valeur retenue, en pb/an (10, 20, 30 ans) :")
    for value in values[1:]:
        for name in SERIES:
            gaps = [(means[(value, name, h)] - means[(values[0], name, h)]) * 1e4
                    for h in HORIZONS]
            print(f"  {value:+.6f} {name:>12} : " + ", ".join(f"{g:+.1f}" for g in gaps))


if __name__ == "__main__":
    main()
