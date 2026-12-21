"""Formule RN-IMO générique (PR A3) : cas fermés et saisies refusées."""

from __future__ import annotations

import numpy as np
import pytest

from investment_calculator.stochastic_models.risk_neutral import risk_neutral_log_mean


def _cumulative(loading_per_period: np.ndarray, n_dates: int) -> np.ndarray:
    """Sensibilités (dates × périodes × chocs) d'une somme de chocs jusqu'à t."""
    out = np.zeros((n_dates, n_dates, loading_per_period.size))
    for t in range(n_dates):
        out[t, :t] = loading_per_period
    return out


def test_black_scholes_sans_correlation_redonne_la_convexite() -> None:
    """Un seul choc, sans lien avec le déflateur : E[log I(t)] = -log P(0, t) - σ² t / 2."""
    n, sigma = 11, 0.3
    P0t = np.exp(-0.02 * np.arange(n))
    index = _cumulative(np.array([sigma]), n)
    mean = risk_neutral_log_mean(index, np.zeros_like(index), np.ones((n, 1, 1)), P0t, dt=1.0)
    np.testing.assert_allclose(mean, 0.02 * np.arange(n) - sigma**2 * np.arange(n) / 2)


def test_covariance_avec_le_deflateur_et_rendement_verse() -> None:
    """Deux chocs corrélés à ρ : la covariance et y·t se retranchent, exactement."""
    n, rho, y = 6, -0.5, 0.03
    cov = np.tile(np.array([[1.0, rho], [rho, 1.0]]), (n, 1, 1))
    index = _cumulative(np.array([0.0, 0.1]), n)
    rate = _cumulative(np.array([-0.01, 0.0]), n)
    P0t = np.ones(n)
    t = np.arange(n)
    expected = -0.1**2 * t / 2 - (0.1 * -0.01 * rho) * t - y * t
    mean = risk_neutral_log_mean(index, rate, cov, P0t, dt=1.0, market_yield=y)
    np.testing.assert_allclose(mean, expected)


def test_saisies_refusees() -> None:
    index = np.zeros((3, 3, 1))
    with pytest.raises(ValueError, match="même forme"):
        risk_neutral_log_mean(index, np.zeros((3, 3, 2)), np.ones((3, 1, 1)), np.ones(3), dt=1.0)
    with pytest.raises(ValueError, match="positif ou nul"):
        risk_neutral_log_mean(index, index, np.ones((3, 1, 1)), np.ones(3), dt=1.0,
                              market_yield=-0.01)
    with pytest.raises(ValueError, match="courbe"):
        risk_neutral_log_mean(index, index, np.ones((3, 1, 1)), np.ones(2), dt=1.0)
