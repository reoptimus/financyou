"""
Prix d'un logement détenu : résidence principale et biens loués.

Le rendement immobilier du GSE (``real_estate_return``) est un rendement total,
loyers compris : il sert aux placements immobiliers (SCPI, immobilier détenu
comme placement). Le prix d'un logement suit un indice distinct, sans loyer à
retrancher :

    prix nominal(t) = prix(0) × Π (1 + inflation) × exp(g·t + X(t))

où ``g`` est la tendance réelle médiane et ``X`` un écart réel logarithmique
d'Ornstein-Uhlenbeck, parti de 0, d'écart-type de long terme ``s`` et de vitesse
de rappel ``a`` (hypothèses de marché, clé ``house_price``). La médiane du prix
réel croît donc de ``g`` par an ; l'écart ne dérive pas.
"""

from __future__ import annotations

import numpy as np

__all__ = ["HOUSE_PRICE_SEED_OFFSET", "house_price_returns"]

# Décalage de graine : l'indice de prix tire ses chocs d'un générateur à part,
# pour ne rien changer aux tirages des autres séries du GSE.
HOUSE_PRICE_SEED_OFFSET = 7_919


def house_price_returns(
    inflation: np.ndarray,
    *,
    real_trend: float,
    deviation_volatility: float,
    mean_reversion: float,
    timestep: float = 1.0,
    rng: np.random.Generator | None = None,
    shocks: np.ndarray | None = None,
) -> np.ndarray:
    """
    Rendements nominaux simples du prix d'un logement, période par période.

    Args:
        inflation: inflation de chaque période, [scénarios, périodes], en taux
            simple sur la période (comme la colonne ``inflation`` du GSE).
        real_trend: croissance réelle médiane annuelle ``g``.
        deviation_volatility: écart-type de long terme ``s`` de l'écart réel.
        mean_reversion: vitesse de rappel annuelle ``a`` (> 0).
        timestep: durée d'une période, en années.
        rng: générateur des chocs de l'écart réel (si ``shocks`` est absent).
        shocks: chocs normés de l'écart réel, [scénarios, périodes], déjà
            tirés (chemin stochastique : choc immobilier du GSE, corrélé aux
            autres facteurs et décalé par les scénarios macro).

    Returns:
        [scénarios, périodes] : la colonne ``k`` couvre la période ``k``.
    """
    infl = np.asarray(inflation, dtype=float)
    if infl.ndim != 2:
        raise ValueError(
            "Inflation attendue en [scénarios, périodes] : passez la colonne "
            "inflation du GSE, une ligne par scénario."
        )
    if mean_reversion <= 0 or deviation_volatility < 0:
        raise ValueError(
            "Paramètres du prix du logement invalides : mean_reversion doit être "
            "strictement positif et deviation_volatility positif ou nul "
            "(clé house_price des hypothèses de marché)."
        )
    n_scenarios, n_steps = infl.shape
    decay = np.exp(-mean_reversion * timestep)
    shock_sd = deviation_volatility * np.sqrt(1.0 - decay**2)
    deviation = np.zeros((n_scenarios, n_steps + 1))
    if shocks is None:
        if rng is None:
            raise ValueError(
                "Prix du logement : passez rng (tirages propres) ou shocks (chocs du GSE)."
            )
        shocks = rng.standard_normal((n_scenarios, n_steps))
    elif shocks.shape != (n_scenarios, n_steps):
        raise ValueError(
            f"Prix du logement : chocs de forme {shocks.shape}, attendu "
            f"{(n_scenarios, n_steps)} (une colonne par période, comme l'inflation)."
        )
    for step in range(n_steps):
        deviation[:, step + 1] = deviation[:, step] * decay + shock_sd * shocks[:, step]
    real_log_growth = real_trend * timestep + np.diff(deviation, axis=1)
    return np.asarray((1.0 + infl) * np.exp(real_log_growth) - 1.0, dtype=float)
