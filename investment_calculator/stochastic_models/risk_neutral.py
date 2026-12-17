"""
Dérive risque-neutre générique (papier « risque neutre immobilier », RN-IMO ;
chantier GSE, PR A3).

Tous les modèles du GSE sont linéaires dans des chocs gaussiens corrélés :
log I(t) d'un indice et log D(t) du déflateur Hull-White sont gaussiens, de
sensibilités connues aux chocs de chaque période. La condition de martingale
E[D(t) · I(t) · e^{y t}] = 1, avec E[D(t)] = P(0, t), fixe alors exactement la
moyenne du log de l'indice :

    E[log I(t)] = -log P(0, t) - y t - Var(log I(t)) / 2 - Cov(log I(t), log D(t))

Variance et covariance se calculent à partir des sensibilités et de la matrice
de covariance des chocs, sans estimation sur les scénarios. La formule est
écrite une fois ici ; chaque modèle n'a plus qu'à fournir ses sensibilités.
"""

from __future__ import annotations

import numpy as np

__all__ = ["risk_neutral_log_mean"]


def risk_neutral_log_mean(
    index_loadings: np.ndarray,
    rate_loadings: np.ndarray,
    shock_covariances: np.ndarray,
    P0t: np.ndarray,
    *,
    dt: float,
    market_yield: float = 0.0,
) -> np.ndarray:
    """
    Moyenne de log I(t) qui rend D(t) · I(t) · e^{y t} martingale, à chaque date.

    Args:
        index_loadings: (n_dates × n_périodes × n_chocs), sensibilité de
            log I(t) au choc de chaque période.
        rate_loadings: même forme, sensibilité de log D(t) (le déflateur).
        shock_covariances: (n_périodes × n_chocs × n_chocs), covariance des
            chocs de chaque période, dans l'ordre des sensibilités.
        P0t: prix zéro-coupon, ``P0t[i] = P(0, i·dt)``, au moins n_dates points.
        dt: pas de temps, en années.
        market_yield: rendement y versé par l'actif et non capitalisé dans
            l'indice (taux annuel continu), 0 pour un indice de rendement total.

    Returns:
        E[log I(t)], (n_dates,).

    Raises:
        ValueError: formes incompatibles, courbe trop courte ou y invalide.
    """
    index_loadings = np.asarray(index_loadings, dtype=float)
    rate_loadings = np.asarray(rate_loadings, dtype=float)
    if index_loadings.shape != rate_loadings.shape or index_loadings.ndim != 3:
        raise ValueError(
            f"Sensibilités de l'indice {index_loadings.shape} et du déflateur "
            f"{rate_loadings.shape} : il faut deux tableaux (dates × périodes × chocs) "
            "de même forme, chocs dans l'ordre de shock_covariances."
        )
    if not np.isfinite(market_yield) or market_yield < 0:
        raise ValueError(
            f"Le rendement locatif de marché doit être un taux positif ou nul, "
            f"reçu {market_yield} : le passer en taux annuel continu (0,03 pour 3 %)."
        )
    n_dates = index_loadings.shape[0]
    if len(P0t) < n_dates:
        raise ValueError(
            f"La courbe zéro-coupon couvre {len(P0t)} pas, il en faut {n_dates} : "
            "allonger la courbe ou réduire l'horizon."
        )
    variance = np.einsum('tjk,jkl,tjl->t', index_loadings, shock_covariances, index_loadings)
    covariance = np.einsum('tjk,jkl,tjl->t', index_loadings, shock_covariances, rate_loadings)
    target_mean = -np.log(np.asarray(P0t[:n_dates], dtype=float)) - variance / 2 - covariance
    if market_yield:
        target_mean = target_mean - market_yield * dt * np.arange(n_dates)
    return target_mean
