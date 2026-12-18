"""
Module GSE+ : les placements accessibles à un foyer, avant impôt.

Chaque placement du catalogue (:mod:`investment_calculator.placement_catalog`)
est construit à partir des scénarios du GSE (module ``scenario_generator``) :
un rendement annuel par scénario et par année, **net des frais annuels du
placement et avant tout impôt**. L'impôt, qui dépend de l'utilisateur et de la
durée de détention, est l'affaire de GSE++.

Les frais d'entrée ne sont pas dans ces rendements : ils portent sur chaque
versement, pas sur une année de détention. Ils sont exposés à part
(:func:`entry_fee_rates`).

Équivalent R : ``legacy/R_scripts/Produits_placements.R``. Voir
``docs/adr/0002-le-placement-est-l-unite-d-optimisation.md``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from investment_calculator.placement_catalog import PlacementCatalog

logger = logging.getLogger(__name__)

__all__ = [
    "UcLinkedBonus", "UnsourcedValueError", "asset_exposures", "build_gross_placements",
    "entry_fee_rates", "load_uc_linked_bonus",
]

INDEX_COLUMNS = ("scenario_id", "time_period")

# Classe d'exposition de chaque série du GSE, pour les contraintes du profil
# (actions au plus, obligations au moins). Une série absente n'est ni l'une ni
# l'autre : immobilier, monétaire, inflation.
EXPOSURE_CLASSES = ("equity", "bond")
_SERIES_EXPOSURE = {"stock_return": "equity", "bond_return": "bond"}


class UnsourcedValueError(ValueError):
    """Un paramètre nécessaire au calcul vaut ``null`` dans le catalogue."""


@dataclass(frozen=True)
class UcLinkedBonus:
    """
    Bonification du fonds en euros réservée aux contrats qui détiennent assez
    d'unités de compte (``support.uc_linked_bonus`` du catalogue).

    Attributes:
        fund_id: le fonds en euros concerné.
        uc_ids: les unités de compte de la même enveloppe, qui comptent pour la
            condition.
        base_rate_offset: écart (négatif) entre le taux servi sans bonification
            et le taux moyen sur lequel le fonds est calé.
        bonus_rate: bonification ajoutée quand la condition est remplie.
        min_uc_share: part minimale des UC dans les versements du contrat,
            UC / (UC + fonds en euros).
        bonus_years: années de projection pendant lesquelles la bonification
            est servie (de la première à la ``bonus_years``-ième).
    """

    fund_id: str
    uc_ids: tuple[str, ...]
    base_rate_offset: float
    bonus_rate: float
    min_uc_share: float
    bonus_years: int


def load_uc_linked_bonus(catalog: PlacementCatalog, *,
                         allow_unvalidated: bool = False) -> UcLinkedBonus:
    """
    La bonification liée aux UC du fonds en euros du catalogue.

    Raises:
        ValueError: aucun fonds n'en décrit, plusieurs en décrivent, ou ses
            valeurs ne sont pas validées et ``allow_unvalidated`` est faux.
    """
    funds = [p for p in catalog.document["placements"]
             if "uc_linked_bonus" in p["support"]]
    if len(funds) != 1:
        raise ValueError(
            f"Le catalogue {catalog.id} décrit {len(funds)} bonification(s) liée(s) aux UC "
            "(support.uc_linked_bonus) : il en faut exactement une pour cette variante."
        )
    fund = funds[0]
    rule = fund["support"]["uc_linked_bonus"]
    if not rule["validation"]["validated_by"] and not allow_unvalidated:
        raise ValueError(
            f"La bonification liée aux UC de {fund['id']} (catalogue {catalog.id}) n'est pas "
            "validée : une valeur non validée ne doit pas atteindre un utilisateur. Faites "
            "relire ses valeurs et ses sources, puis renseignez "
            "uc_linked_bonus.validation.validated_by, ou passez allow_unvalidated=True "
            "pour une étude qui le déclare."
        )
    uc_ids = tuple(str(p["id"]) for p in catalog.document["placements"]
                   if p["wrapper"] == fund["wrapper"] and p["id"] != fund["id"])
    if not uc_ids:
        raise ValueError(
            f"Aucune unité de compte dans l'enveloppe {fund['wrapper']!r} du catalogue "
            f"{catalog.id} : la condition de la bonification ne peut pas être remplie."
        )
    return UcLinkedBonus(fund_id=str(fund["id"]), uc_ids=uc_ids,
                         base_rate_offset=float(rule["base_rate_offset"]),
                         bonus_rate=float(rule["bonus_rate"]),
                         min_uc_share=float(rule["min_uc_share"]),
                         bonus_years=int(rule["bonus_years"]))


def _required(value: Any, placement_id: str, name: str) -> float:
    """Refuse une valeur non sourcée plutôt que de la remplacer par un défaut."""
    if value is None:
        raise UnsourcedValueError(
            f"Le placement {placement_id!r} n'a pas de valeur pour {name} dans le "
            f"catalogue : elle n'est pas encore sourcée. Renseignez-la dans "
            f"placement_catalogs/<catalogue>.json, ou retirez ce placement du calcul."
        )
    return float(value)


def _after_fee(returns: np.ndarray, annual_fee: float) -> np.ndarray:
    """Rendement après des frais prélevés sur l'encours de fin d'année : (1 + r)(1 - f) - 1."""
    # Écrit r - f(1 + r) pour que des frais nuls rendent r à l'identique.
    result: np.ndarray = returns - annual_fee * (1.0 + returns)
    return result


def _time_order(scenarios: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """
    Ordre des lignes qui parcourt chaque scénario dans l'ordre du temps, et
    marqueur des lignes qui ouvrent un nouveau scénario dans cet ordre.

    Les modèles à mémoire (portefeuille renouvelé, provision) suivent cet ordre,
    quel que soit l'ordre des lignes reçues ; leur résultat est rendu dans
    l'ordre d'origine par ``result[order] = ...``.
    """
    order = np.lexsort((
        scenarios["time_period"].to_numpy(dtype=float),
        pd.factorize(scenarios["scenario_id"])[0],
    ))
    ids = scenarios["scenario_id"].to_numpy()[order]
    starts = np.ones(len(ids), dtype=bool)
    starts[1:] = ids[1:] != ids[:-1]
    return order, starts


def _book_yield(
    reference: np.ndarray,
    starts: np.ndarray,
    initial_yield: float,
    renewal_years: float,
    placement_id: str,
) -> np.ndarray:
    """
    Rendement comptable d'un portefeuille obligataire dont une fraction
    ``1 / renewal_years`` est réinvestie chaque année au taux de référence :
    ``y(t) = y(t-1) + (r(t) - y(t-1)) / renewal_years``, avec ``y(-1) = initial_yield``.
    Les tableaux sont dans l'ordre de :func:`_time_order`.
    """
    if renewal_years < 1.0:
        raise ValueError(
            f"Le placement {placement_id!r} a renewal_years = {renewal_years} : il faut "
            f"au moins 1 an (1 = tout le portefeuille est renouvelé chaque année, sans "
            f"lissage)."
        )
    portfolio_yield = np.empty_like(reference)
    previous = initial_yield
    for i, rate in enumerate(reference):
        if starts[i]:
            previous = initial_yield
        previous = previous + (rate - previous) / renewal_years
        portfolio_yield[i] = previous
    return portfolio_yield


def _smoothed_euro_fund(
    placement: dict[str, Any], scenarios: pd.DataFrame, annual_fee: float
) -> np.ndarray:
    """
    Fonds en euros lissé : le rendement servi suit le rendement comptable d'un
    portefeuille obligataire dont une fraction ``1 / renewal_years`` est
    renouvelée chaque année au taux de référence du GSE.

    Rendement du portefeuille : ``y(t) = y(t-1) + (r(t) - y(t-1)) / renewal_years``,
    avec ``y(-1) = initial_yield``. Rendement servi :
    ``max(pass_through × y(t), floor_rate)``, puis frais de gestion. Les lignes
    sont supposées annuelles, comme partout dans GSE+.
    """
    support = placement["support"]
    pid = placement["id"]
    pass_through = _required(support["pass_through"], pid, "support.pass_through")
    floor = _required(support["floor_rate"], pid, "support.floor_rate")
    initial_yield = _required(support["initial_yield"], pid, "support.initial_yield")
    renewal_years = _required(support["renewal_years"], pid, "support.renewal_years")

    order, starts = _time_order(scenarios)
    reference = scenarios[support["reference_series"]].to_numpy(dtype=float)[order]
    portfolio_yield = _book_yield(reference, starts, initial_yield, renewal_years, pid)

    served = np.maximum(pass_through * portfolio_yield, floor)
    result: np.ndarray = np.empty_like(served)
    result[order] = _after_fee(served, annual_fee)
    return result


def _general_account_euro_fund(
    placement: dict[str, Any], scenarios: pd.DataFrame, annual_fee: float,
    uc_bonus: tuple[UcLinkedBonus, bool] | None = None,
) -> np.ndarray:
    """
    Fonds en euros adossé à l'actif général de l'assureur, lissé par la
    provision pour participation aux bénéfices (PPB).

    Chaque année :

    1. rendement de l'actif ``a(t)`` = somme pondérée des actifs du support :
       une série du GSE (valeur de marché) ou un portefeuille obligataire en
       valeur comptable (:func:`_book_yield`) ;
    2. réserve disponible ``B(t) = P(t-1) + pass_through × a(t)``, avec
       ``P(-1) = initial_rate`` (stock de PPB en fraction de l'encours) ;
    3. taux servi ``s(t) = max(B(t) / release_divisor, floor_rate)`` ;
    4. provision restante ``P(t) = max(B(t) - s(t), 0)`` : la provision n'est
       jamais négative, l'assureur absorbe ce qu'elle ne couvre pas (capital
       garanti) ;
    5. frais de gestion puis marge de l'assureur, prélevés comme des frais sur
       l'encours.

    La provision est exprimée en fraction de l'encours, sans tenir compte de la
    croissance de l'encours d'une année sur l'autre.

    Avec ``uc_bonus = (règle, active)``, le taux servi de l'étape 3 devient
    ``max(s(t) + base_rate_offset, floor_rate)``, plus ``bonus_rate`` les
    ``bonus_years`` premières années si ``active`` : la bonification redistribue
    la participation entre assurés, la provision n'en est pas changée.
    """
    support = placement["support"]
    pid = placement["id"]
    pass_through = _required(support["pass_through"], pid, "support.pass_through")
    floor = _required(support["floor_rate"], pid, "support.floor_rate")
    margin = _required(support["insurer_margin"], pid, "support.insurer_margin")
    reserve = support["profit_sharing_reserve"]
    initial_reserve = _required(
        reserve["initial_rate"], pid, "support.profit_sharing_reserve.initial_rate"
    )
    divisor = _required(
        reserve["release_divisor"], pid, "support.profit_sharing_reserve.release_divisor"
    )
    if divisor < 1.0:
        raise ValueError(
            f"Le placement {pid!r} a release_divisor = {divisor} : il faut au moins 1 "
            f"(1 = toute la provision est servie chaque année, sans lissage)."
        )

    order, starts = _time_order(scenarios)
    asset_return = np.zeros(len(order))
    total_weight = 0.0
    for k, asset in enumerate(support["assets"]):
        name = f"support.assets[{k}]"
        weight = _required(asset["weight"], pid, f"{name}.weight")
        total_weight += weight
        if asset["kind"] == "gse_series":
            returns = scenarios[asset["series"]].to_numpy(dtype=float)[order]
        else:  # book_bonds, seule autre valeur admise par le schéma
            reference = scenarios[asset["reference_series"]].to_numpy(dtype=float)[order]
            returns = _book_yield(
                reference,
                starts,
                _required(asset["initial_yield"], pid, f"{name}.initial_yield"),
                _required(asset["renewal_years"], pid, f"{name}.renewal_years"),
                pid,
            )
        asset_return += weight * returns
    if abs(total_weight - 1.0) > 1e-9:
        raise ValueError(
            f"Les poids de l'actif général du placement {pid!r} font {total_weight:.6g} "
            f"au lieu de 1. Corrigez support.assets[].weight dans le catalogue."
        )

    served = np.empty_like(asset_return)
    provision = initial_reserve
    for i, a in enumerate(asset_return):
        if starts[i]:
            provision = initial_reserve
        available = provision + pass_through * a
        served[i] = max(available / divisor, floor)
        provision = max(available - served[i], 0.0)

    if uc_bonus is not None:
        rule, active = uc_bonus
        served = np.maximum(served + rule.base_rate_offset, floor)
        if active:
            years = scenarios["time_period"].to_numpy(dtype=float)[order]
            served = served + np.where(years <= rule.bonus_years, rule.bonus_rate, 0.0)

    result: np.ndarray = np.empty_like(served)
    result[order] = _after_fee(served, annual_fee + margin)
    return result


def _support_returns(
    placement: dict[str, Any], scenarios: pd.DataFrame, annual_fee: float,
    uc_bonus: tuple[UcLinkedBonus, bool] | None = None,
) -> np.ndarray:
    """Rendement annuel du support, net des frais annuels, pour chaque ligne des scénarios."""
    support = placement["support"]
    pid = placement["id"]
    model = support["model"]

    if model == "gse_series":
        gross = scenarios[support["series"]].to_numpy(dtype=float)
        result: np.ndarray = _after_fee(gross, annual_fee)
        return result

    if model == "euro_fund":
        # Rendement servi = part du rendement de référence, jamais sous le
        # plancher, puis frais de gestion : le capital est garanti hors frais.
        pass_through = _required(support["pass_through"], pid, "support.pass_through")
        floor = _required(support["floor_rate"], pid, "support.floor_rate")
        reference = scenarios[support["reference_series"]].to_numpy(dtype=float)
        served = np.maximum(pass_through * reference, floor)
        result = _after_fee(served, annual_fee)
        return result

    if model == "euro_fund_smoothed":
        return _smoothed_euro_fund(placement, scenarios, annual_fee)

    if model == "euro_fund_general_account":
        return _general_account_euro_fund(placement, scenarios, annual_fee, uc_bonus)

    if model == "regulated_rate":
        # Arrêté du 27 janvier 2021 : moyenne pondérée du taux court et de
        # l'inflation, arrondie au pas le plus proche (vers le haut à égalité),
        # jamais sous le plancher. Taux net de frais : les frais annuels s'appliquent.
        step = float(support["rounding_step"])
        raw = (
            float(support["short_rate_weight"]) * scenarios["interest_rate"].to_numpy(dtype=float)
            + float(support["inflation_weight"]) * scenarios["inflation"].to_numpy(dtype=float)
        )
        rounded = np.floor(raw / step + 0.5 + 1e-9) * step
        rate = np.maximum(rounded, float(support["floor_rate"]))
        in_force = support.get("rate_in_force")
        if in_force is not None:
            # Taux connu à la date de la projection : la formule ne vaut qu'après.
            known = scenarios["time_period"].to_numpy(dtype=float) <= float(in_force["years"])
            rate = np.where(known, float(in_force["rate"]), rate)
        result = _after_fee(rate, annual_fee)
        return result

    raise NotImplementedError(
        f"Modèle de support {model!r} (placement {pid!r}) non pris en charge par GSE+. "
        f"Modèles pris en charge : gse_series, euro_fund, euro_fund_smoothed, "
        f"euro_fund_general_account, regulated_rate."
    )


def build_gross_placements(
    scenarios: pd.DataFrame,
    catalog: PlacementCatalog,
    placement_ids: list[str] | None = None,
    with_fees: bool = True,
    uc_bonus: UcLinkedBonus | None = None,
    bonus_active: bool = False,
) -> pd.DataFrame:
    """
    Construire GSE+ : le rendement annuel de chaque placement, avant impôt.

    Args:
        scenarios: scénarios du GSE, une ligne par (scénario, année), avec les
            colonnes ``scenario_id`` et ``time_period`` et les séries citées par
            le catalogue.
        catalog: catalogue des placements.
        placement_ids: placements à construire ; tous ceux du catalogue par défaut.
        with_fees: ``False`` retire les frais annuels du catalogue
            (``fees.annual_rate``). Sert uniquement à mesurer ce que coûtent les
            frais (:func:`~investment_calculator.modules.wealth_simulation.wealth_waterfall`) ;
            la marge de l'assureur sur le fonds en euros reste comptée.
        uc_bonus: variante de la bonification liée aux UC
            (:func:`load_uc_linked_bonus`) : le fonds en euros sert le taux sans
            bonification, plus la bonification si ``bonus_active``. ``None`` (par
            défaut) : taux moyen du marché, bonifications comprises.
        bonus_active: bonification servie (le contrat remplit la condition d'UC).

    Returns:
        Un tableau indexé par (``scenario_id``, ``time_period``), une colonne par
        placement : rendement annuel net des frais annuels, avant impôt.

    Raises:
        UnsourcedValueError: un paramètre nécessaire vaut ``null`` dans le catalogue.
        ValueError: une colonne nécessaire manque dans les scénarios.
    """
    ids = placement_ids if placement_ids is not None else catalog.placement_ids
    missing_index = [c for c in INDEX_COLUMNS if c not in scenarios.columns]
    if missing_index:
        raise ValueError(
            f"Les scénarios n'ont pas les colonnes {missing_index}. Utilisez la sortie "
            f"'scenarios' de scenario_generator.ScenarioGenerator.generate."
        )

    columns: dict[str, np.ndarray] = {}
    for pid in ids:
        placement = catalog.placement(pid)
        needed = _series_needed(placement)
        absent = [c for c in needed if c not in scenarios.columns]
        if absent:
            raise ValueError(
                f"Le placement {pid!r} a besoin des séries {absent}, absentes des "
                f"scénarios (colonnes : {list(scenarios.columns)})."
            )
        annual_fee = _required(placement["fees"]["annual_rate"], pid, "fees.annual_rate")
        if not with_fees:
            annual_fee = 0.0
        fund_bonus = (uc_bonus, bonus_active) if uc_bonus and pid == uc_bonus.fund_id else None
        if fund_bonus and placement["support"]["model"] != "euro_fund_general_account":
            raise NotImplementedError(
                f"La bonification liée aux UC n'est prise en charge que pour le modèle "
                f"euro_fund_general_account, pas pour {placement['support']['model']!r} "
                f"({pid})."
            )
        columns[pid] = _support_returns(placement, scenarios, annual_fee, fund_bonus)

    index = pd.MultiIndex.from_frame(scenarios[list(INDEX_COLUMNS)])
    result = pd.DataFrame(columns, index=index)
    logger.info(
        "GSE+ construit : %d placement(s) sur %d lignes de scénarios (catalogue %s)",
        len(ids), len(result), catalog.id,
    )
    return result


def entry_fee_rates(
    catalog: PlacementCatalog, placement_ids: list[str] | None = None
) -> dict[str, float]:
    """Frais d'entrée de chaque placement, en fraction du versement."""
    ids = placement_ids if placement_ids is not None else catalog.placement_ids
    return {
        pid: _required(catalog.placement(pid)["fees"]["entry_rate"], pid, "fees.entry_rate")
        for pid in ids
    }


def _series_needed(placement: dict[str, Any]) -> list[str]:
    support = placement["support"]
    if support["model"] == "gse_series":
        return [str(support["series"])]
    if support["model"] in ("euro_fund", "euro_fund_smoothed"):
        return [str(support["reference_series"])]
    if support["model"] == "euro_fund_general_account":
        return sorted({
            str(asset["series"] if asset["kind"] == "gse_series" else asset["reference_series"])
            for asset in support["assets"]
        })
    if support["model"] == "regulated_rate":
        return ["interest_rate", "inflation"]
    return []


def asset_exposures(catalog: PlacementCatalog, placement_ids: list[str]) -> pd.DataFrame:
    """
    Part de chaque placement exposée aux actions et aux obligations.

    L'exposition se déduit du support décrit dans le catalogue :

    - une série du GSE compte pour sa classe (``stock_return`` en actions,
      ``bond_return`` en obligations) ;
    - un fonds en euros adossé à l'actif général compte au prorata de ses
      actifs, les obligations en valeur comptable en obligations ;
    - un fonds en euros purement obligataire (``euro_fund``,
      ``euro_fund_smoothed``) compte entièrement en obligations ;
    - un taux réglementé (Livret A) n'est ni l'un ni l'autre.

    Returns:
        Un tableau indexé par placement, colonnes ``equity`` et ``bond``, en
        fraction du placement.
    """
    rows: dict[str, dict[str, float]] = {}
    for pid in placement_ids:
        support = catalog.placement(pid)["support"]
        exposure = dict.fromkeys(EXPOSURE_CLASSES, 0.0)
        model = support["model"]
        if model == "gse_series":
            asset_class = _SERIES_EXPOSURE.get(str(support["series"]))
            if asset_class is not None:
                exposure[asset_class] = 1.0
        elif model in ("euro_fund", "euro_fund_smoothed"):
            exposure["bond"] = 1.0
        elif model == "euro_fund_general_account":
            for k, asset in enumerate(support["assets"]):
                weight = _required(asset["weight"], pid, f"support.assets[{k}].weight")
                if asset["kind"] == "book_bonds":
                    exposure["bond"] += weight
                else:
                    asset_class = _SERIES_EXPOSURE.get(str(asset["series"]))
                    if asset_class is not None:
                        exposure[asset_class] += weight
        elif model != "regulated_rate":
            raise NotImplementedError(
                f"Exposition du modèle de support {model!r} (placement {pid!r}) non "
                f"définie : complétez asset_exposures avant de l'utiliser."
            )
        rows[pid] = exposure
    return pd.DataFrame.from_dict(rows, orient="index", columns=list(EXPOSURE_CLASSES))
