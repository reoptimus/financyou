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

import json
import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from investment_calculator.modules import agent_profiles as ap

logger = logging.getLogger(__name__)

__all__ = ["KNOWN_GAPS", "DraftPreferencesError", "LifecyclePreferences",
           "calibrate_income_propensity", "lifecycle_consumption", "lifecycle_preferences",
           "simulate_rule", "wealth_propensity_by_rank"]

LITERATURE_DIR = Path(__file__).resolve().parents[2] / "market_data" / "literature"
PREFERENCES_FILE = "preferences_csp_cagetti2003.json"
WEALTH_PROPENSITY_FILE = "arrondel_2015_wealth_propensity.csv"

KNOWN_GAPS = [
    "Cycle de vie : revenus connus d'avance (pas d'épargne de précaution), aucun legs ; "
    "la survie n'entre que dans l'impatience, sans rente viagère : le patrimoine est "
    "épuisé à la fin de l'horizon donné.",
    "Cycle de vie : la contrainte d'emprunt (no_borrowing=True) interdit tout patrimoine "
    "négatif ; il n'existe ni crédit à la consommation ni crédit immobilier dans ce "
    "benchmark, et sans cette option l'emprunt est illimité au taux r.",
    "Règle fixe : b est lu une fois, au rang du patrimoine initial de l'agent dans la "
    "distribution de l'ensemble des ménages (Patrimoine 2021), puis gardé constant ; "
    "l'estimation d'Arrondel et al. (2015) porte sur l'enquête 2010, la consommation "
    "non durable et un revenu hors revenus du patrimoine.",
]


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


def lifecycle_consumption(income: Sequence[float], initial_wealth: float, *, risk_aversion: float,
                          discount_factor: float, return_rate: float,
                          survival: Sequence[float] | None = None,
                          no_borrowing: bool = False) -> pd.DataFrame:
    """
    Consommation d'un ménage de cycle de vie à aversion relative au risque
    constante (CRRA), revenus connus d'avance.

    Avec ``no_borrowing=True``, le patrimoine ne peut pas devenir négatif :
    W_t + y_t − c_t ≥ 0 chaque année (contrainte de liquidité). En avenir
    certain, la solution se découpe en segments : sur chacun la condition
    d'Euler tient avec égalité, et le patrimoine s'annule à la fin du
    segment. Depuis l'année k (patrimoine W_k), le niveau retenu est le plus
    grand qui respecte toutes les contraintes :
    c_k = min_j (W_k + Σ_{t=k..j} y_t·d_t) / Σ_{t=k..j} p_t·d_t, où d_t est
    l'actualisation depuis k et p_t le profil d'Euler relatif à k ; le
    segment s'arrête à l'année j qui atteint ce minimum.

    Le ménage maximise Σ β^t · s_t · c_t^(1−γ)/(1−γ) sous la contrainte
    Σ c_t/(1+r)^t = W_0 + Σ y_t/(1+r)^t, où s_t est la probabilité d'être en
    vie l'année t. La condition d'Euler donne
    c_t = c_0 · (β^t · s_t · (1+r)^t)^(1/γ).

    Args:
        income: revenu disponible de chaque année, années 0 à T.
        initial_wealth: patrimoine en début d'année 0.
        risk_aversion: γ > 0, hypothèse de l'appelant (valeur sourcée).
        discount_factor: β dans ]0, 1], hypothèse de l'appelant (valeur sourcée).
        return_rate: rendement annuel r, hypothèse de l'appelant.
        survival: s_t, probabilité d'être en vie chaque année (1 l'année 0) ;
            toutes à 1 si omis.
        no_borrowing: interdit le patrimoine négatif (contrainte d'emprunt).

    Returns:
        Colonnes ``income``, ``consumption``, ``savings``, ``wealth`` (début
        d'année) ; revenu et consommation tombent en début d'année, le reste
        est capitalisé, et le patrimoine est épuisé à la fin de l'année T.

    Raises:
        ValueError: paramètre hors domaine, ressources nulles, ou patrimoine
            initial négatif avec ``no_borrowing``.
    """
    if risk_aversion <= 0 or not math.isfinite(risk_aversion):
        raise ValueError(f"Aversion au risque {risk_aversion} : donnez γ > 0.")
    if not 0 < discount_factor <= 1:
        raise ValueError(f"Facteur d'actualisation {discount_factor} : donnez β dans ]0, 1].")
    if not math.isfinite(return_rate) or return_rate <= -1:
        raise ValueError(f"Rendement {return_rate} : donnez un taux supérieur à −100 %.")
    y = np.asarray(income, dtype=float)
    t = np.arange(len(y))
    s = np.ones(len(y)) if survival is None else np.asarray(survival, dtype=float)
    if len(s) != len(y) or (s <= 0).any() or (s > 1).any():
        raise ValueError("Survie : une probabilité dans ]0, 1] par année de revenu.")
    disc = (1 + return_rate) ** -t
    profile = (discount_factor ** t * s * (1 + return_rate) ** t) ** (1 / risk_aversion)
    resources = initial_wealth + float((y * disc).sum())
    if resources <= 0:
        raise ValueError(f"Ressources actualisées de {resources:,.0f} € : rien à consommer.")
    if no_borrowing:
        if initial_wealth < 0:
            raise ValueError(
                f"Patrimoine initial de {initial_wealth:,.0f} € : incompatible avec la "
                "contrainte d'emprunt. Donnez un patrimoine positif ou no_borrowing=False.")
        consumption = _constrained_path(y, float(initial_wealth), profile, disc)
    else:
        consumption = resources / float((profile * disc).sum()) * profile
    wealth = np.empty(len(y))
    w = float(initial_wealth)
    for k in range(len(y)):
        wealth[k] = w
        # Flux en début d'année puis capitalisation : cohérent avec la
        # contrainte budgétaire actualisée en (1+r)^-t ci-dessus.
        w = (w + y[k] - consumption[k]) * (1 + return_rate)
    return pd.DataFrame({"income": y, "consumption": consumption, "savings": y - consumption,
                         "wealth": wealth})


def _constrained_path(y: np.ndarray, initial_wealth: float, profile: np.ndarray,
                      disc: np.ndarray) -> np.ndarray:
    """Consommation sous W ≥ 0 : segments d'Euler qui finissent à patrimoine nul."""
    consumption = np.empty(len(y))
    k, w = 0, initial_wealth
    while k < len(y):
        # Quantités actualisées en k ; le profil est relatif à k.
        cum_res = w + np.cumsum(y[k:] * disc[k:]) / disc[k]
        cum_prof = np.cumsum(profile[k:] * disc[k:]) / (profile[k] * disc[k])
        levels = cum_res / cum_prof
        # Le dernier minimum : en cas d'égalité, le segment le plus long.
        j = len(levels) - 1 - int(np.argmin(levels[::-1]))
        if levels[j] <= 0:
            raise ValueError(
                f"Année {k + j} : revenus cumulés négatifs ({levels[j]:,.0f} €), aucune "
                "consommation positive ne respecte la contrainte d'emprunt. Vérifiez les revenus.")
        consumption[k:k + j + 1] = levels[j] * profile[k:k + j + 1] / profile[k]
        k, w = k + j + 1, 0.0
    return consumption


class DraftPreferencesError(RuntimeError):
    """La correspondance CSP → préférences est au statut ``draft``."""


@dataclass(frozen=True)
class LifecyclePreferences:
    """β, γ et r d'un agent, avec le groupe source."""

    discount_factor: float
    risk_aversion: float
    return_rate: float
    source_group: str


def lifecycle_preferences(csp: str, *, allow_draft: bool = False,
                          literature_dir: Path = LITERATURE_DIR) -> LifecyclePreferences:
    """
    β, γ et r du benchmark de cycle de vie pour une CSP.

    Lit la correspondance CSP → diplôme (``preferences_csp_cagetti2003.json``)
    puis les estimations de Cagetti (2003, tableau 2, médianes PSID).

    Raises:
        DraftPreferencesError: correspondance non validée, sans ``allow_draft``.
        KeyError: CSP sans groupe (inactifs, ou CSP inconnue).
    """
    doc = json.loads((literature_dir / PREFERENCES_FILE).read_text(encoding="utf-8"))
    if doc["status"] == "draft" and not allow_draft:
        raise DraftPreferencesError(
            f"La correspondance {doc['id']} est au statut draft : faites-la valider par une "
            "personne, ou passez allow_draft=True pour une étude qui le déclare."
        )
    mapping = doc["csp_to_education"]
    if csp not in mapping:
        raise KeyError(f"CSP {csp!r} sans groupe de préférences : CSP couvertes "
                       f"{sorted(mapping)} (voir known_gaps de {PREFERENCES_FILE}).")
    table = pd.read_csv(literature_dir / doc["source_table"]).set_index("education")
    row = table.loc[mapping[csp]]
    return LifecyclePreferences(discount_factor=float(row["beta"]),
                                risk_aversion=float(row["gamma"]),
                                return_rate=float(doc["return_rate"]),
                                source_group=str(mapping[csp]))


def wealth_propensity_by_rank(net_wealth: float, *,
                              literature_dir: Path = LITERATURE_DIR) -> float:
    """
    b de la règle fixe selon le rang du patrimoine net parmi l'ensemble des
    ménages : Arrondel, Lamarche et Savignac (2015), BdF DT 552, tableau 4 (A).

    Les bornes de centile sont lues dans la loi de patrimoine de l'ensemble
    des ménages (:func:`agent_profiles.wealth_quantile`, Patrimoine 2021).
    """
    table = pd.read_csv(literature_dir / WEALTH_PROPENSITY_FILE)
    for _, row in table.iterrows():
        upper = float(row["net_wealth_percentile_to"])
        if upper >= 100 or net_wealth < ap.wealth_quantile("ensemble", upper / 100):
            return float(row["wealth_propensity"])
    raise ValueError(f"{WEALTH_PROPENSITY_FILE} : le dernier groupe doit aller jusqu'à 100.")
