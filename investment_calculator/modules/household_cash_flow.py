"""
Projets du foyer et courbe de capital disponible.

Un projet est une dépense datée : un versement initial l'année de début, des
versements annuels pendant une durée, puis un montant de sortie (une revente
s'écrit en négatif). Avec l'épargne de départ et l'épargne de chaque année, les
projets donnent le capital disponible année par année : c'est la courbe que
l'étape suivante découpe en tranches, chacune placée à son propre horizon.

Convention de temps : l'année 0 est aujourd'hui, l'année ``t`` la fin de la
``t``-ième année. Les flux de projets sont des sorties d'argent, comptées en
positif.

Équivalent R :

- ``legacy/R_Financyou/ShinyR/BetaV1/Financyou/Data_Log/FCT_Global/Exp_proj_hist.R``
  pour les flux d'un projet ;
- ``legacy/R_Financyou/MOCA/FCT/Exp_finance_hist.R`` pour la somme cumulée.

La traduction fidèle est dans ``tests/reference_r/exp_finance.py``. Le portage
s'en écarte sur trois points, où le R donne un chiffre faux :

1. **Projet qui dépasse l'horizon.** Le R tronque la durée à l'horizon et
   place la sortie à l'horizon. Une revente qui a lieu après l'horizon y est
   donc comptée comme du capital disponible. Ici, les flux postérieurs à
   l'horizon sont hors de la courbe, sortie comprise.
2. **Projet déjà commencé.** Le R ramène le début à l'année 0, recompte le
   versement initial, déjà payé, et garde la durée entière. Ici, seuls les
   flux encore à venir sont comptés, aux années où ils tombent.
3. **Sortie sans durée.** Le R ignore la sortie d'un projet de durée nulle.
   Ici, c'est une erreur : la date de la sortie est indéterminée.

Le R de MOCA (``Exp_finance_hist.R``) avait deux autres défauts, que
l'application avait déjà corrigés : un projet commençant à l'année 0 était
ignoré, et la sortie remplaçait le dernier versement au lieu de s'y ajouter.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

logger = logging.getLogger(__name__)

__all__ = ["Project", "capital_curve", "project_flows"]


@dataclass(frozen=True)
class Project:
    """
    Un projet du foyer, au format de l'origine (``Debut, Versement, Mensualite,
    Duree, Revente``).

    Attributes:
        name: libellé du projet.
        start_year: année du versement initial, comptée depuis aujourd'hui.
            Négative pour un projet déjà commencé.
        initial_payment: versement de l'année de début, en euros.
        annual_payment: versement de chacune des ``duration_years`` années
            suivantes, en euros.
        duration_years: nombre de versements annuels, entier positif ou nul.
        exit_amount: montant de la dernière année, ajouté au dernier versement.
            Négatif pour une revente.
        inflation: inflation annuelle à laquelle les montants, saisis en euros
            d'aujourd'hui, suivent les prix (ADR 0005) ; 0 : montants fixes en
            euros.
        fixed_annual_payment: versements annuels fixes en euros à partir du
            début (annuités d'un crédit, fixées à l'emprunt) au lieu de suivre
            les prix chaque année.
        funding_probability: part des scénarios dans lesquels l'argent retiré
            pour ce projet doit suffire à le payer (ADR 0006, enjeu) ; ``None`` :
            aucune exigence, l'aversion de la durée s'applique.
        care_home: frais de dépendance et d'hébergement d'une personne du
            foyer en établissement (modèle « Maison de retraite ») : ils
            ouvrent la réduction d'impôt du régime, comptée au budget.
        share_until, early_share: avant l'année ``share_until``, seule la part
            ``early_share`` de chaque flux est comptée (projets payés par le
            couple avant un divorce, ADR 0013) ; ``None`` : tout est compté.
    """

    name: str
    start_year: int
    initial_payment: float
    annual_payment: float
    duration_years: int
    exit_amount: float = 0.0
    inflation: float = 0.0
    fixed_annual_payment: bool = False
    funding_probability: float | None = None
    care_home: bool = False
    share_until: int | None = None
    early_share: float = 1.0

    def __post_init__(self) -> None:
        if self.funding_probability is not None and not 0 < self.funding_probability < 1:
            raise ValueError(
                f"Projet « {self.name} » : probabilité de financement de "
                f"{self.funding_probability}. Donnez une part strictement comprise entre "
                "0 et 1, 0,95 pour 95 % des scénarios, ou aucune."
            )
        if not math.isfinite(self.inflation) or self.inflation <= -1:
            raise ValueError(
                f"Projet « {self.name} » : inflation de {self.inflation}. Donnez un taux "
                "annuel supérieur à −100 %, 0,025 pour 2,5 %."
            )
        years = (("start_year", self.start_year), ("duration_years", self.duration_years))
        for label, count in years:
            if not isinstance(count, int | np.integer):
                raise ValueError(
                    f"Projet « {self.name} » : {label} = {count!r}. Les années se comptent "
                    "en nombres entiers : arrondissez à l'année."
                )
        for label, value in (
            ("initial_payment", self.initial_payment),
            ("annual_payment", self.annual_payment),
            ("exit_amount", self.exit_amount),
        ):
            if not math.isfinite(value):
                raise ValueError(
                    f"Projet « {self.name} » : {label} = {value} n'est pas un montant. "
                    "Saisissez un nombre d'euros."
                )
        if self.duration_years < 0:
            raise ValueError(
                f"Projet « {self.name} » : durée de {self.duration_years} ans. "
                "La durée compte les versements annuels : saisissez 0 ou plus."
            )
        if self.duration_years == 0 and self.exit_amount != 0:
            raise ValueError(
                f"Projet « {self.name} » : montant de sortie sans durée. La sortie a lieu "
                "à la fin de la durée : donnez une durée d'au moins un an, ou ajoutez "
                "la sortie au versement initial."
            )


def project_flows(project: Project, horizon: int) -> np.ndarray:
    """
    Sorties d'argent d'un projet, années 0 à ``horizon`` incluses.

    Le versement initial tombe à ``start_year``, les versements annuels aux
    années ``start_year + 1`` à ``start_year + duration_years``, et la sortie
    s'ajoute au dernier versement. Les flux passés (année négative) ou
    postérieurs à l'horizon ne figurent pas dans le tableau.

    Avec une ``inflation``, chaque montant de l'année ``t`` est multiplié par
    ``(1 + inflation) ** t`` ; des versements annuels fixes le sont par
    l'indice de l'année de début (au plus tôt aujourd'hui).
    """
    if horizon < 1:
        raise ValueError(f"Horizon de {horizon} an(s) : il faut au moins un an.")
    flows = np.zeros(horizon + 1)
    start = project.start_year

    def prices(year: int) -> float:
        return float((1 + project.inflation) ** year)

    payments = {start: project.initial_payment * prices(start)}
    annual_level = prices(max(start, 0)) if project.fixed_annual_payment else None
    for year in range(start + 1, start + project.duration_years + 1):
        level = annual_level if annual_level is not None else prices(year)
        payments[year] = payments.get(year, 0.0) + project.annual_payment * level
    if project.duration_years > 0:
        end = start + project.duration_years
        payments[end] = payments[end] + project.exit_amount * prices(end)
    for year, amount in payments.items():
        if 0 <= year <= horizon:
            flows[year] += amount
    if project.share_until is not None:
        flows[:max(project.share_until, 0)] *= project.early_share
    past = [y for y in payments if y < 0]
    beyond = [y for y in payments if y > horizon]
    if past:
        logger.info(
            "Projet « %s » : %d flux antérieurs à aujourd'hui, déjà payés, non comptés.",
            project.name, len(past),
        )
    if beyond:
        logger.info(
            "Projet « %s » : %d flux au-delà de l'horizon de %d ans, hors de la courbe.",
            project.name, len(beyond), horizon,
        )
    return flows


def capital_curve(
    projects: Sequence[Project],
    horizon: int,
    initial_savings: float,
    annual_savings: float | Sequence[float],
    *,
    todays_euros_inflation: float | None = None,
) -> np.ndarray:
    """
    Capital disponible à chaque année, de 0 à ``horizon`` inclus.

    Avec ``todays_euros_inflation``, chaque flux (épargne, projet) est d'abord
    divisé par (1 + i)^année : la courbe est en euros d'aujourd'hui, comme si
    l'épargne suivait tout juste l'inflation (ADR 0007).

    ``capital[t] = initial_savings + somme des épargnes des années 1 à t
    − somme des flux de projets des années 0 à t``.

    Args:
        projects: projets du foyer, éventuellement aucun.
        horizon: dernière année de la courbe.
        initial_savings: épargne disponible aujourd'hui, en euros.
        annual_savings: épargne de chaque année 1 à ``horizon``, en euros : un
            montant unique, ou une suite de ``horizon`` montants.

    Returns:
        Tableau de ``horizon + 1`` montants. Une valeur négative signale que les
        projets dépassent l'épargne à cette date : ils ne sont pas financés.
    """
    if horizon < 1:
        raise ValueError(f"Horizon de {horizon} an(s) : il faut au moins un an.")
    if not math.isfinite(initial_savings):
        raise ValueError(f"Épargne de départ invalide ({initial_savings}) : saisissez un montant.")
    savings = np.zeros(horizon + 1)
    savings[0] = initial_savings
    if isinstance(annual_savings, int | float):
        savings[1:] = float(annual_savings)
    else:
        values = np.asarray(annual_savings, dtype=float)
        if values.shape != (horizon,):
            raise ValueError(
                f"{values.size} montants d'épargne annuelle pour un horizon de {horizon} ans. "
                f"Donnez un montant unique, ou exactement {horizon} montants (années 1 à "
                f"{horizon})."
            )
        savings[1:] = values
    if not np.isfinite(savings).all():
        raise ValueError("Épargne annuelle invalide : chaque année doit avoir un montant.")
    outflows = np.zeros(horizon + 1)
    for project in projects:
        outflows += project_flows(project, horizon)
    net = savings - outflows
    if todays_euros_inflation is not None:
        net = net / (1.0 + todays_euros_inflation) ** np.arange(horizon + 1)
    capital = np.cumsum(net)
    short = np.flatnonzero(capital < 0)
    if short.size:
        logger.warning(
            "Capital négatif aux années %s : les projets ne sont pas financés par l'épargne.",
            short.tolist(),
        )
    return np.asarray(capital, dtype=float)
