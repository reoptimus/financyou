"""
Expériences de politique fiscale : un régime contrefactuel, et la réponse d'un
agent FinancYou à ce régime.

Une réforme n'est pas un millésime : elle ne passe pas par un fichier de
``tax_regimes/`` (qu'on ne modifie jamais) ni par le chargeur, qui refuse un
régime non validé. Elle se construit en mémoire à partir d'un régime validé,
par :func:`counterfactual_catalog`, et son identifiant le dit
(``fr-2026+reforme:<label>``). Les valeurs de la réforme sont des choix
d'expérience de l'appelant, pas des valeurs réglementaires.

La réponse d'un agent (:func:`reform_effect`) est l'écart d'équivalent certain
entre l'optimum sous le régime de référence et l'optimum sous la réforme, à
mêmes scénarios, mêmes versements et même aversion au risque. Le coût pour
les finances publiques (:attr:`ReformEffect.fiscal_cost`) est l'écart d'impôt
espéré payé sur ces placements entre les deux optima.
"""

from __future__ import annotations

import copy
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
import pandas as pd

from investment_calculator.modules.bequest_value import BequestValuation
from investment_calculator.modules.heir_returns import build_heir_returns
from investment_calculator.modules.net_returns import NetReturns, TaxProfile, build_net_returns
from investment_calculator.modules.placement_optimizer import (
    optimize_horizon,
    placement_constraints,
)
from investment_calculator.modules.placements import UcLinkedBonus
from investment_calculator.modules.transmission import LIFE_INSURANCE_WRAPPER
from investment_calculator.placement_catalog import PlacementCatalog
from investment_calculator.tax_regime import TaxRegime

logger = logging.getLogger(__name__)

__all__ = [
    "KNOWN_GAPS", "ReformEffect", "aggregate_by_scenario", "aggregate_fiscal_cost",
    "bootstrap_fiscal_cost", "counterfactual_catalog", "draw_existing_pea",
    "load_pea_contributions", "optimal_allocation", "optimal_allocation_uc_bonus",
    "reform_effect",
    "scale_dependent_wrappers", "within_base_limits", "wrapper_weights",
]

LITERATURE_DIR = Path(__file__).resolve().parents[2] / "market_data" / "literature"
PEA_CONTRIBUTIONS_FILE = "bdf_2024_pea_versements.csv"

KNOWN_GAPS = [
    "Versements PEA existants (draw_existing_pea) : détenir un PEA est assimilé à détenir "
    "des valeurs mobilières (Insee 2021, qui ne distingue pas PEA et compte-titres) ; le "
    "montant suit la répartition nationale des plans par versements cumulés (Banque de "
    "France 2024), la même pour toutes les CSP et sans lien avec le patrimoine, uniforme "
    "dans chaque tranche ; un plan par foyer, alors qu'un couple peut en avoir deux ; "
    "montant borné par le patrimoine net du foyer.",
    "Coût budgétaire : impôt et prélèvements sociaux sur les placements de l'épargne du "
    "budget seulement (ni l'épargne existante, ni l'impôt sur le revenu d'activité) ; "
    "sommés en euros courants sur l'horizon, sans actualisation ; agrégés en supposant que "
    "chaque année ressemble à la cohorte tirée (état stationnaire, foyers MEN1 2023), sans "
    "effet de second tour sur les prix ni sur l'épargne.",
    "Décomposition du coût : l'effet mécanique est évalué sur l'allocation réformée "
    "(convention de la perte de recette initiale) ; il est nul pour un plafond abaissé.",
    "Comportement : l'agent réoptimise son allocation, pas son montant d'épargne, qui reste "
    "celui de son budget.",
    "Assurance-vie : avec at_wrapper_scale, sa part est cherchée sur une grille de 1 % ; "
    "le nombre de rachats annuels (TaxProfile.withdrawal_years) est un choix de "
    "comportement : pour les agents, la durée de retraite du foyer "
    "(agent_household.retirement_duration, choix de seb du 2026-12-14) ; pendant les "
    "rachats la valeur n'est pas revalorisée ni le seuil de primes réduit par le capital "
    "remboursé (impôt surestimé).",
]


def counterfactual_catalog(
    catalog: PlacementCatalog,
    label: str,
    *,
    contribution_limits: Mapping[str, float | None] | None = None,
    allowance_factors: Mapping[str, float] | None = None,
) -> PlacementCatalog:
    """
    Le catalogue ``catalog`` sous un régime fiscal réformé, en mémoire.

    Args:
        label: nom court de la réforme, repris dans l'identifiant du régime.
        contribution_limits: nouveau plafond de versement par enveloppe
            (``{"pea": 300000}``) ; ``None`` supprime le plafond.
        allowance_factors: facteur appliqué aux abattements de retrait d'une
            enveloppe (``{"assurance_vie": 0.5}``), seul et couple.

    Raises:
        KeyError: enveloppe absente du régime, ou sans abattement à modifier.
        ValueError: facteur négatif ou plafond non positif.
    """
    document = copy.deepcopy(catalog.regime.document)
    wrappers = {w["id"]: w for w in document["wrappers"]}
    for wrapper_id, limit in (contribution_limits or {}).items():
        if wrapper_id not in wrappers:
            raise KeyError(f"Enveloppe {wrapper_id!r} absente du régime {catalog.regime.id} : "
                           f"choisissez parmi {sorted(wrappers)}.")
        if limit is not None and limit <= 0:
            raise ValueError(f"Plafond {limit} pour {wrapper_id} : donnez un montant positif, "
                             "ou None pour le supprimer.")
        wrappers[wrapper_id]["contribution_limit"] = limit
    for wrapper_id, factor in (allowance_factors or {}).items():
        if wrapper_id not in wrappers:
            raise KeyError(f"Enveloppe {wrapper_id!r} absente du régime {catalog.regime.id}.")
        if factor < 0:
            raise ValueError(f"Facteur {factor} sur l'abattement de {wrapper_id} : donnez un "
                             "facteur positif ou nul.")
        rules = [r for r in wrappers[wrapper_id].get("withdrawal_rules", []) if "allowance" in r]
        if not rules:
            raise KeyError(f"L'enveloppe {wrapper_id!r} n'a pas d'abattement de retrait.")
        for rule in rules:
            for key in ("amount_single", "amount_couple"):
                rule["allowance"][key] = rule["allowance"][key] * factor
    document["id"] = f"{catalog.regime.id}+reforme:{label}"
    regime = TaxRegime(document=document, source=catalog.regime.source)
    logger.info("Régime contrefactuel %s construit", document["id"])
    return replace(catalog, regime=regime)


def load_pea_contributions(path: Path | None = None) -> pd.DataFrame:
    """Répartition des PEA par tranche de versements cumulés (Banque de France, fin 2024)."""
    table = pd.read_csv(path or LITERATURE_DIR / PEA_CONTRIBUTIONS_FILE)
    if abs(table["share_plans"].sum() - 100.0) > 0.5:
        raise ValueError(f"Les parts de plans de {path or PEA_CONTRIBUTIONS_FILE} somment à "
                         f"{table['share_plans'].sum():.1f} % : vérifiez la recopie du "
                         "graphique source.")
    return table


def draw_existing_pea(holds_securities: bool, net_wealth: float, regime: TaxRegime,
                      rng: np.random.Generator, table: pd.DataFrame | None = None) -> float:
    """
    Versements cumulés déjà faits sur le PEA d'un foyer, en euros.

    Nuls si le foyer ne détient pas de valeurs mobilières (``holds_securities``,
    tiré par :func:`agent_profiles.sample_holdings` aux taux Insee de sa CSP).
    Sinon, une tranche est tirée selon la part des plans de la Banque de France,
    puis un montant uniforme dans la tranche ; la dernière tranche, ouverte, est
    fermée au plafond de versement du PEA dans ``regime``. Le montant est borné
    par ``max(net_wealth, 0)``.

    Raises:
        ValueError: le régime n'a pas de plafond PEA pour fermer la dernière tranche.
    """
    if not holds_securities:
        return 0.0
    table = load_pea_contributions() if table is None else table
    limit = regime.wrapper("pea").get("contribution_limit")
    if limit is None:
        raise ValueError(f"Le régime {regime.id} n'a pas de plafond PEA : la dernière tranche "
                         "des versements (« > 142 500 € ») ne peut pas être fermée. Passez "
                         "le régime de référence, pas une réforme sans plafond.")
    p = table["share_plans"].to_numpy(dtype=float)
    k = int(rng.choice(len(table), p=p / p.sum()))
    low = float(table["cumulative_contributions_from"].iloc[k])
    high = table["cumulative_contributions_to"].iloc[k]
    high = float(limit) if pd.isna(high) else min(float(high), float(limit))
    return float(min(rng.uniform(low, high), max(net_wealth, 0.0)))


@dataclass(frozen=True)
class ReformEffect:
    """
    Optimum d'un agent sous le régime de référence et sous la réforme.

    Les impôts sont la somme, en euros courants sur l'horizon, de l'impôt et
    des prélèvements sociaux payés sur les placements, par scénario
    (``tax_by_scenario_*``) et en espérance (``expected_tax_*``).
    ``expected_tax_static`` est l'impôt de la référence appliqué à l'allocation
    réformée ramenée dans les plafonds de la référence (:func:`within_base_limits`).
    """

    horizon: int
    total_contributions: float
    weights_base: pd.Series
    weights_reform: pd.Series
    certainty_equivalent_base: float
    certainty_equivalent_reform: float
    tax_by_scenario_base: np.ndarray = field(repr=False)
    tax_by_scenario_reform: np.ndarray = field(repr=False)
    expected_tax_static: float

    @property
    def gain(self) -> float:
        """Gain d'équivalent certain annualisé dû à la réforme (0,001 = 10 pb)."""
        return self.certainty_equivalent_reform - self.certainty_equivalent_base

    @property
    def expected_tax_base(self) -> float:
        return float(self.tax_by_scenario_base.mean())

    @property
    def expected_tax_reform(self) -> float:
        return float(self.tax_by_scenario_reform.mean())

    @property
    def fiscal_cost_by_scenario(self) -> np.ndarray:
        """Recette perdue par scénario (mêmes scénarios sous les deux régimes)."""
        return np.asarray(self.tax_by_scenario_base - self.tax_by_scenario_reform, dtype=float)

    @property
    def fiscal_cost(self) -> float:
        """
        Recette publique perdue par la réforme sur l'horizon, en euros courants
        (négatif : recette gagnée). Impôt espéré sous la référence moins impôt
        espéré sous la réforme ; somme de :attr:`mechanical_cost` et de
        :attr:`behavioral_cost`.
        """
        return self.expected_tax_base - self.expected_tax_reform

    @property
    def mechanical_cost(self) -> float:
        """
        Effet mécanique (convention de la perte de recette initiale, évaluée
        sur l'allocation réformée) : ce que l'allocation réformée paierait sous
        les règles de référence, l'excédent sur l'ancien plafond étant placé
        hors enveloppe, moins ce qu'elle paie sous la réforme. Pour un plafond
        abaissé, l'allocation réformée respecte déjà l'ancien plafond : l'effet
        mécanique est nul par construction et tout passe par la réallocation.
        """
        return self.expected_tax_static - self.expected_tax_reform

    @property
    def behavioral_cost(self) -> float:
        """Effet de la réallocation, à règles de référence inchangées."""
        return self.expected_tax_base - self.expected_tax_static


def _tax_by_scenario(net: NetReturns, weights: pd.Series, total: float) -> np.ndarray:
    if net.taxes_paid is None:
        raise ValueError("GSE++ sans impôts payés : construisez-le avec build_net_returns.")
    w = weights.reindex(net.placement_ids, fill_value=0.0).to_numpy(dtype=float)
    return np.asarray(total * net.taxes_paid[:, 0, :] @ w, dtype=float)


# Grille de la part de l'enveloppe dont l'impôt dépend du montant (paramètres
# numériques, pas des hypothèses) : pas de 5 % des versements, puis de 1 % autour
# du meilleur point.
_SCALE_COARSE_STEP = 0.05
_SCALE_FINE_STEP = 0.01


def _solve(net: NetReturns, catalog: PlacementCatalog, horizon: int, total: float,
           risk_aversion: float, existing: Mapping[str, float] | None,
           fixed_share: tuple[str, float] | None = None,
           uc_floor: UcLinkedBonus | None = None) -> tuple[pd.Series, float]:
    constraints = placement_constraints(catalog, net.placement_ids, total_contributions=total,
                                        n_periods=horizon, existing_contributions=existing)
    if uc_floor is not None:
        # s × fonds € − (1 − s) × UC ≤ 0 : les UC font au moins s des versements au contrat.
        s = uc_floor.min_uc_share
        row = np.array([s if pid == uc_floor.fund_id else
                        -(1.0 - s) if pid in uc_floor.uc_ids else 0.0
                        for pid in net.placement_ids])
        constraints = replace(constraints,
                              a_ub=np.vstack([constraints.a_ub.reshape(-1, len(row)), row]),
                              b_ub=np.concatenate([constraints.b_ub, [0.0]]))
    if fixed_share is not None:
        wrapper, share = fixed_share
        row = np.array([float(catalog.placement(pid)["wrapper"] == wrapper)
                        for pid in net.placement_ids])
        constraints = replace(constraints,
                              a_ub=np.vstack([constraints.a_ub.reshape(-1, len(row)),
                                              row, -row]),
                              b_ub=np.concatenate([constraints.b_ub, [share, -share]]))
    best = optimize_horizon(net, horizon, constraints, objective="mean_variance",
                            risk_aversion=risk_aversion)
    ce = best.expected_return - 0.5 * risk_aversion * horizon * best.volatility**2
    return best.weights, ce


def wrapper_weights(catalog: PlacementCatalog, weights: pd.Series) -> pd.Series:
    """Poids de chaque enveloppe : somme des poids de ses placements."""
    wrappers = [catalog.placement(str(pid))["wrapper"] for pid in weights.index]
    return weights.groupby(wrappers).sum()


def scale_dependent_wrappers(catalog: PlacementCatalog) -> list[str]:
    """
    Enveloppes dont l'impôt par euro dépend du montant placé : un abattement en
    euros ou un seuil de primes dans leurs règles de retrait (assurance-vie).
    """
    found = []
    for wrapper in catalog.regime.document["wrappers"]:
        rules = wrapper.get("withdrawal_rules") or []
        if any("allowance" in r or "premiums_paid" in (r.get("when") or {}) for r in rules):
            found.append(str(wrapper["id"]))
    return found


def _scaled_wrapper(gross: pd.DataFrame, catalog: PlacementCatalog) -> str | None:
    held = {str(catalog.placement(str(pid))["wrapper"]) for pid in gross.columns}
    scaled = [w for w in scale_dependent_wrappers(catalog) if w in held]
    if len(scaled) > 1:
        raise NotImplementedError(
            f"Plusieurs enveloppes dont l'impôt dépend du montant placé ({scaled}) : la "
            "recherche de leur part n'est faite que pour une seule. Retirez les autres "
            "placements de GSE+ ou évaluez sans at_wrapper_scale."
        )
    return scaled[0] if scaled else None


def _at_share(profile: TaxProfile, wrapper: str, share: float, total: float) -> TaxProfile:
    """Profil dont l'enveloppe ``wrapper`` est évaluée au montant ``share × total``."""
    amount = max(share, _SCALE_FINE_STEP) * total
    return replace(profile, wrapper_amounts={**profile.wrapper_amounts, wrapper: amount})


def _bequest_builder(gross: pd.DataFrame, catalog: PlacementCatalog, profile: TaxProfile,
                     horizon: int, bequest: BequestValuation | None,
                     ) -> Callable[[TaxProfile], NetReturns]:
    """
    Constructeur de GSE++ pour un profil : rachat seul, ou, avec ``bequest``,
    moyenne pondérée du rachat et de la transmission (:mod:`bequest_value`). Les
    multiples des enfants ne dépendent pas du montant placé : ils sont calculés
    une fois.
    """
    if bequest is None:
        return lambda p: build_net_returns(gross, catalog, p, [horizon])
    heirs = build_heir_returns(gross, catalog, profile, [horizon], bequest.rates,
                               first_late_horizon=None)

    def build(p: TaxProfile) -> NetReturns:
        amount = p.wrapper_amounts.get(LIFE_INSURANCE_WRAPPER, p.invested_amount)
        return bequest.blend(build_net_returns(gross, catalog, p, [horizon]), heirs, catalog,
                             amount)
    return build


def _optimum(gross: pd.DataFrame, catalog: PlacementCatalog, profile: TaxProfile,
             horizon: int, total: float, risk_aversion: float,
             existing: Mapping[str, float] | None,
             at_wrapper_scale: bool,
             bequest: BequestValuation | None = None,
             uc_floor: UcLinkedBonus | None = None) -> tuple[pd.Series, float, NetReturns]:
    """Poids, équivalent certain et GSE++ sur lequel l'optimum a été évalué."""
    wrapper = _scaled_wrapper(gross, catalog) if at_wrapper_scale else None
    valued = _bequest_builder(gross, catalog, profile, horizon, bequest)
    if wrapper is None:
        net = valued(profile)
        return (*_solve(net, catalog, horizon, total, risk_aversion, existing,
                        uc_floor=uc_floor), net)
    results: dict[float, tuple[pd.Series, float, NetReturns]] = {}

    def at(share: float) -> None:
        share = round(min(max(share, 0.0), 1.0), 6)
        if share not in results:
            net = valued(_at_share(profile, wrapper, share, total))
            results[share] = (*_solve(net, catalog, horizon, total, risk_aversion, existing,
                                      fixed_share=(wrapper, share), uc_floor=uc_floor), net)

    def best() -> float:
        return max(results, key=lambda k: results[k][1])

    for k in range(round(1 / _SCALE_COARSE_STEP) + 1):
        at(k * _SCALE_COARSE_STEP)
    centre = best()
    for k in range(-4, 5):
        at(centre + k * _SCALE_FINE_STEP)
    return results[best()]


def optimal_allocation(gross: pd.DataFrame, catalog: PlacementCatalog, profile: TaxProfile,
                       horizon: int, total: float, risk_aversion: float, *,
                       at_wrapper_scale: bool = False,
                       existing_contributions: Mapping[str, float] | None = None,
                       bequest: BequestValuation | None = None,
                       uc_floor: UcLinkedBonus | None = None,
                       ) -> tuple[pd.Series, float, float]:
    """
    Optimum moyenne-variance d'un agent : poids, équivalent certain annualisé,
    impôt espéré sur l'horizon (euros). Voir :func:`reform_effect` pour
    ``at_wrapper_scale``, ``existing_contributions`` et ``bequest``.
    ``uc_floor`` impose la part minimale d'UC de la bonification
    (:func:`optimal_allocation_uc_bonus`).

    Raises:
        NotImplementedError: ``at_wrapper_scale`` avec plus d'une enveloppe dont
            l'impôt dépend du montant placé.
    """
    weights, ce, net = _optimum(gross, catalog, profile, horizon, total, risk_aversion,
                                existing_contributions, at_wrapper_scale, bequest, uc_floor)
    return weights, ce, float(_tax_by_scenario(net, weights, total).mean())


def optimal_allocation_uc_bonus(without_bonus: pd.DataFrame, with_bonus: pd.DataFrame,
                                catalog: PlacementCatalog, rule: UcLinkedBonus,
                                profile: TaxProfile, horizon: int, total: float,
                                risk_aversion: float, **kwargs: object,
                                ) -> tuple[pd.Series, float, float, bool]:
    """
    Optimum d'un agent quand le fonds en euros réserve une bonification aux
    contrats qui détiennent assez d'UC : le meilleur, en équivalent certain, de
    deux optima à mêmes scénarios,

    - sans bonification, sur ``without_bonus`` (GSE+ construit avec
      ``uc_bonus=rule, bonus_active=False``), sans contrainte d'UC ;
    - avec bonification, sur ``with_bonus`` (``bonus_active=True``), les UC
      faisant au moins ``rule.min_uc_share`` des versements au contrat.

    ``kwargs`` est transmis à :func:`optimal_allocation`.

    Returns:
        Poids, équivalent certain, impôt espéré, et ``True`` si l'optimum
        retenu prend la bonification.
    """
    w0, ce0, tax0 = optimal_allocation(without_bonus, catalog, profile, horizon, total,
                                       risk_aversion, **kwargs)  # type: ignore[arg-type]
    w1, ce1, tax1 = optimal_allocation(with_bonus, catalog, profile, horizon, total,
                                       risk_aversion, uc_floor=rule,
                                       **kwargs)  # type: ignore[arg-type]
    if ce1 > ce0:
        return w1, ce1, tax1, True
    return w0, ce0, tax0, False


def within_base_limits(weights: pd.Series, base: PlacementCatalog,
                       total_contributions: float, *,
                       existing_contributions: Mapping[str, float] | None = None) -> pd.Series:
    """
    L'allocation ``weights`` ramenée dans les plafonds de versement du régime
    ``base`` : l'excédent d'une enveloppe plafonnée est placé, support pour
    support, dans le compte-titres (enveloppe ``cto``), comme le ferait un
    épargnant sans le relèvement du plafond. Les versements déjà faits
    (``existing_contributions``) réduisent la place restante sous le plafond.

    Raises:
        KeyError: aucun placement du compte-titres n'a le même support.
    """
    out = weights.astype(float).copy()
    placements = {p["id"]: p for p in base.document["placements"]}
    for wrapper in base.regime.document["wrappers"]:
        limit = wrapper.get("contribution_limit")
        held = [pid for pid in out.index
                if pid in placements and placements[pid]["wrapper"] == wrapper["id"]]
        amount = float(out[held].sum()) * total_contributions if held else 0.0
        room = None if limit is None else max(
            float(limit) - float((existing_contributions or {}).get(wrapper["id"], 0.0)), 0.0)
        if room is None or amount <= room:
            continue
        scale = room / amount
        for pid in held:
            excess = float(out[pid]) * (1.0 - scale)
            support = placements[pid]["support"].get("series")
            target = next((q for q, p in placements.items() if p["wrapper"] == "cto"
                           and p["support"].get("series") == support), None)
            if target is None:
                raise KeyError(f"Aucun placement du compte-titres sur la série {support!r} "
                               f"pour recevoir l'excédent de {pid} : ajoutez-le au catalogue.")
            out[pid] = float(out[pid]) - excess
            out[target] = float(out.get(target, 0.0)) + excess
    return out


def reform_effect(gross: pd.DataFrame, base: PlacementCatalog, reform: PlacementCatalog,
                  profile: TaxProfile, *, horizon: int, total_contributions: float,
                  risk_aversion: float,
                  existing_contributions: Mapping[str, float] | None = None,
                  at_wrapper_scale: bool = False,
                  bequest: BequestValuation | None = None) -> ReformEffect:
    """
    Optimum moyenne-variance (λ = ``risk_aversion``, ADR 0004) d'un agent sous
    les deux régimes, à mêmes scénarios (``gross``, GSE+) et mêmes versements.

    ``total_contributions`` fixe les plafonds d'enveloppe.
    ``existing_contributions`` (``{"pea": 40000}``) : versements déjà faits par
    enveloppe, imputés sur les plafonds à vie sous les deux régimes ; absent,
    ils sont nuls. Pour un agent, voir :func:`draw_existing_pea`.

    Par défaut, ``profile.invested_amount`` fixe la part des gains couverte par
    les abattements, comme si chaque placement recevait ce montant. Avec
    ``at_wrapper_scale``, l'enveloppe dont l'impôt dépend du montant placé
    (assurance-vie : abattement annuel, seuil de primes) est évaluée au montant
    qu'elle reçoit : sa part s est cherchée sur une grille (pas de 5 %, puis
    1 % autour du meilleur point), chaque point imposant ``part = s`` et
    évaluant l'impôt sur ``s × total_contributions`` ; l'optimum retenu est
    celui de meilleur équivalent certain. Un point fixe simple ne converge pas :
    l'optimum moyenne-variance saute d'une part nulle à une part pleine.
    L'impôt de l'allocation statique (:func:`within_base_limits`) est évalué à
    la part que cette allocation donne à l'enveloppe.

    Avec ``bequest`` (:class:`bequest_value.BequestValuation`), chaque placement
    vaut la moyenne, pondérée par la mortalité, de son rachat et de ce qu'il
    laisse aux enfants ; l'impôt compte alors les droits au décès. Sans lui,
    tout est racheté à l'horizon (comportement inchangé).

    Raises:
        ValueError: versement existant négatif.
    """
    for wrapper_id, paid in (existing_contributions or {}).items():
        if paid < 0:
            raise ValueError(f"Versements existants {paid} sur {wrapper_id} : donnez un montant "
                             "positif ou nul.")
    total = total_contributions
    w_base, ce_base, net_base = _optimum(gross, base, profile, horizon, total, risk_aversion,
                                         existing_contributions, at_wrapper_scale, bequest)
    w_reform, ce_reform, net_reform = _optimum(gross, reform, profile, horizon, total,
                                               risk_aversion, existing_contributions,
                                               at_wrapper_scale, bequest)
    static = within_base_limits(w_reform, base, total,
                                existing_contributions=existing_contributions)
    net_static = net_base
    wrapper = _scaled_wrapper(gross, base) if at_wrapper_scale else None
    if wrapper is not None:
        share = float(wrapper_weights(base, static).get(wrapper, 0.0))
        net_static = _bequest_builder(gross, base, profile, horizon, bequest)(
            _at_share(profile, wrapper, share, total))
    return ReformEffect(horizon=horizon, total_contributions=total,
                        weights_base=w_base, weights_reform=w_reform,
                        certainty_equivalent_base=ce_base,
                        certainty_equivalent_reform=ce_reform,
                        tax_by_scenario_base=_tax_by_scenario(net_base, w_base, total),
                        tax_by_scenario_reform=_tax_by_scenario(net_reform, w_reform, total),
                        expected_tax_static=float(
                            _tax_by_scenario(net_static, static, total).mean()))


def aggregate_fiscal_cost(costs: pd.DataFrame, households: pd.Series) -> pd.DataFrame:
    """
    Coût budgétaire annuel par CSP, en euros, à partir des coûts par foyer tiré.

    Args:
        costs: une ligne par foyer tiré (y compris ceux qui n'épargnent pas, à
            coût nul), colonnes ``csp``, ``horizon`` et une colonne de coût sur
            l'horizon (:attr:`ReformEffect.fiscal_cost`) par variante.
        households: nombre de foyers par CSP (personne de référence), par
            exemple :func:`agent_household.household_counts`.

    Returns:
        Par CSP et par variante : coût moyen par foyer et par an (coût sur
        l'horizon divisé par l'horizon), multiplié par le nombre de foyers de
        la CSP ; une ligne ``total``. Voir ``KNOWN_GAPS`` pour la portée.

    Raises:
        KeyError: CSP tirée absente de ``households``.
    """
    missing = sorted(set(costs["csp"]) - set(households.index))
    if missing:
        raise KeyError(f"CSP {missing} sans effectif de foyers : complétez ``households``.")
    variants = [c for c in costs.columns if c not in ("csp", "horizon", "agent")]
    per_year = costs[variants].div(costs["horizon"], axis=0).fillna(0.0)
    per_year["csp"] = costs["csp"]
    mean = per_year.groupby("csp")[variants].mean()
    total = mean.mul(households.reindex(mean.index), axis=0)
    total.loc["total"] = total.sum()
    return total



def bootstrap_fiscal_cost(costs: pd.DataFrame, households: pd.Series, *, n_boot: int,
                          rng: np.random.Generator, level: float = 0.95) -> pd.DataFrame:
    """
    Intervalle de confiance du coût annuel agrégé (:func:`aggregate_fiscal_cost`,
    ligne ``total``) dû au nombre fini de foyers tirés : foyers rééchantillonnés
    avec remise, CSP par CSP.

    Returns:
        Une ligne par variante : ``estimate``, ``low``, ``high`` (bornes de
        l'intervalle percentile au niveau ``level``) et ``significant`` (zéro
        hors de l'intervalle).
    """
    if n_boot < 1 or not 0.0 < level < 1.0:
        raise ValueError("n_boot doit être ≥ 1 et level strictement entre 0 et 1.")
    estimate = aggregate_fiscal_cost(costs, households).loc["total"]
    groups = [g.reset_index(drop=True) for _, g in costs.groupby("csp")]
    draws = []
    for _ in range(n_boot):
        sample = pd.concat([g.iloc[rng.integers(0, len(g), len(g))] for g in groups])
        draws.append(aggregate_fiscal_cost(sample, households).loc["total"])
    table = pd.DataFrame(draws)
    alpha = (1.0 - level) / 2.0
    low, high = table.quantile(alpha), table.quantile(1.0 - alpha)
    return pd.DataFrame({"estimate": estimate, "low": low, "high": high,
                         "significant": (low > 0) | (high < 0)})


def aggregate_by_scenario(mean_costs: pd.DataFrame, households: pd.Series) -> pd.DataFrame:
    """
    Coût annuel agrégé par scénario économique.

    Args:
        mean_costs: index (``csp``, scénario), une colonne par variante : coût
            par foyer et par an moyen sur les foyers tirés de la CSP, dans ce
            scénario (:attr:`ReformEffect.fiscal_cost_by_scenario` divisé par
            l'horizon, foyers sans épargne compris à zéro).
        households: nombre de foyers par CSP.

    Returns:
        Une ligne par scénario, une colonne par variante, en euros par an.

    Raises:
        KeyError: CSP absente de ``households``.
    """
    csps = mean_costs.index.get_level_values(0)
    missing = sorted(set(csps) - set(households.index))
    if missing:
        raise KeyError(f"CSP {missing} sans effectif de foyers : complétez ``households``.")
    weighted = mean_costs.mul(households.reindex(csps).to_numpy(), axis=0)
    return weighted.groupby(level=1).sum()
