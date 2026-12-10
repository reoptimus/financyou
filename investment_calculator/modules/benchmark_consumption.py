"""
Règle de consommation de comparaison : le ménage « monobloc » des modèles à
agents, opposé au budget de FinancYou.

La règle est la forme linéaire courante dans les modèles à agents :

    C_t = a · Y_t + b · W_t

où Y_t est le revenu disponible de l'année, W_t le patrimoine en début
d'année, a la propension à consommer le revenu et b celle à consommer le
patrimoine. L'épargne est S_t = Y_t − C_t et le patrimoine évolue comme
W_{t+1} = W_t · (1 + r) + S_t.

- ``b`` et ``r`` sont des hypothèses fournies par l'appelant : aucune valeur
  n'est fixée ici. Une valeur de ``b`` tirée de la littérature doit être citée
  là où elle est choisie.
- ``a`` est calé sur l'agent : il redonne, l'année 0, l'épargne du foyer
  FinancYou (:func:`calibrate_income_propensity`). Les deux ménages partent
  donc du même point ; seules leurs trajectoires diffèrent.

Ce que la règle ignore, par construction : la composition du foyer, les
projets (achat, enfant, temps partiel), la retraite anticipée dans
l'épargne. C'est l'écart que le papier mesure.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

__all__ = ["calibrate_income_propensity", "simulate_rule"]


def calibrate_income_propensity(income: float, savings: float, wealth: float,
                                wealth_propensity: float) -> float:
    """
    Propension a telle que Y − (a·Y + b·W) = S l'année 0.

    Raises:
        ValueError: revenu nul ou négatif, ou a hors de [0, 1] : la règle ne
            peut pas reproduire l'épargne donnée avec ce b.
    """
    if income <= 0:
        raise ValueError(f"Revenu de {income:,.0f} € : la règle a besoin d'un revenu positif.")
    a = 1.0 - savings / income - wealth_propensity * wealth / income
    if not 0.0 <= a <= 1.0:
        raise ValueError(
            f"Propension au revenu a = {a:.3f} hors de [0, 1] : avec b = {wealth_propensity} "
            f"et un patrimoine de {wealth:,.0f} €, la règle ne peut pas redonner une épargne de "
            f"{savings:,.0f} € pour {income:,.0f} € de revenu. Baissez b ou vérifiez l'agent."
        )
    return a


def simulate_rule(income: Sequence[float], initial_wealth: float, *, income_propensity: float,
                  wealth_propensity: float, return_rate: float) -> pd.DataFrame:
    """
    Trajectoire de la règle, une ligne par année.

    Args:
        income: revenu disponible de chaque année (par exemple salaires et
            pensions moins impôt du budget FinancYou du même agent).
        initial_wealth: patrimoine en début d'année 0.
        income_propensity, wealth_propensity: a et b.
        return_rate: rendement annuel du patrimoine, hypothèse de l'appelant.

    Returns:
        Colonnes ``income``, ``consumption``, ``savings``, ``wealth`` (début
        d'année).
    """
    if not math.isfinite(return_rate) or return_rate <= -1:
        raise ValueError(f"Rendement {return_rate} : donnez un taux supérieur à −100 %.")
    y = np.asarray(income, dtype=float)
    wealth = np.empty(len(y))
    consumption = np.empty(len(y))
    w = float(initial_wealth)
    for t, yt in enumerate(y):
        wealth[t] = w
        consumption[t] = income_propensity * yt + wealth_propensity * max(w, 0.0)
        w = w * (1 + return_rate) + yt - consumption[t]
    return pd.DataFrame({"income": y, "consumption": consumption, "savings": y - consumption,
                         "wealth": wealth})
