"""
Sensibilité des rendements immobiliers au signe de la corrélation immobilier / taux.

La valeur retenue (real_estate.dynamics.rate_correlation = −3,9 %) vient d'Armel
et Planchet (2018, tableau 5, modèles Hull-White et G2++) ; la matrice LMM du même
article donne +3,9 %. Ce script mesure l'effet du signe sur le rendement
immobilier annualisé du chemin stochastique, graine 42, courbe EIOPA 2026-09,
sans filtre des taux explosifs (comme les scripts du papier).

Usage :
    python examples/sensitivity_re_rate_correlation.py [--scenarios 1000]
"""

from __future__ import annotations

import argparse
import logging

import numpy as np

from investment_calculator.market_assumptions import load_market_assumptions
from investment_calculator.modules.scenario_generator import ScenarioGenerator

HORIZONS = (10, 20, 30)


def real_estate_returns(correlation: float, n_scenarios: int) -> np.ndarray:
    """Rendements immobiliers annuels simples, une ligne par scénario."""
    generator = ScenarioGenerator(random_seed=42)
    result = generator.generate({
        "num_scenarios": n_scenarios, "time_horizon": max(HORIZONS), "timestep": 1.0,
        "use_stochastic": True, "currency": "EUR", "filter_explosive_rates": False,
        "yield_curve_id": "eiopa-fr-2026-09",
        "economic_params": {"re_rate_correlation": correlation},
    })
    frame = result["scenarios"]
    returns: np.ndarray = np.array(
        frame.groupby("scenario_id")["real_estate_return"].apply(list).tolist()
    )
    return returns


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--scenarios", type=int, default=1000)
    args = parser.parse_args()
    logging.disable(logging.WARNING)

    reference = load_market_assumptions().real_estate_rate_correlation
    correlations = (reference, 0.0, -reference)
    print(f"Corrélation retenue : {reference:+.3f} ; graine 42, {args.scenarios} scénarios")
    print(f"{'ρ':>8} {'horizon':>8} {'moyenne':>9} {'écart-type':>11} {'P5':>8} {'P95':>8}")
    means: dict[tuple[float, int], float] = {}
    for rho in correlations:
        returns = real_estate_returns(rho, args.scenarios)
        for horizon in HORIZONS:
            values = np.prod(1.0 + returns[:, :horizon], axis=1) ** (1.0 / horizon) - 1.0
            means[(rho, horizon)] = float(values.mean())
            print(f"{rho:+8.3f} {horizon:8d} {values.mean():9.3%} {values.std():11.3%} "
                  f"{np.percentile(values, 5):8.2%} {np.percentile(values, 95):8.2%}")
    for horizon in HORIZONS:
        gap = (means[(-reference, horizon)] - means[(reference, horizon)]) * 1e4
        print(f"Écart de moyenne entre {-reference:+.3f} et {reference:+.3f} à {horizon} ans : "
              f"{gap:+.1f} pb/an")


if __name__ == "__main__":
    main()
