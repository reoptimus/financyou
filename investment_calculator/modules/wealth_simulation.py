"""
Projection du patrimoine sur GSE+ : versements, frais, impôt annuel et impôt de sortie.

L'optimiseur (:mod:`investment_calculator.modules.placement_optimizer`) choisit
des poids entre placements. Ce module projette, scénario par scénario, ce que
deviennent les versements de l'utilisateur répartis selon ces poids :

1. chaque versement, diminué des frais d'entrée de chaque placement, suit les
   rendements de GSE+ (déjà nets des frais annuels) ;
2. dans une enveloppe imposée au fil de l'eau (le CTO), les revenus distribués
   sont imposés chaque année et leur part nette s'ajoute au prix de revient ;
   les revenus fonciers de parts de SCPI détenues en direct sont imposés à la
   tranche marginale du foyer et réinvestis en nouveaux lots, frais d'entrée
   compris (:mod:`~investment_calculator.modules.real_estate_fund`) ;
3. à l'horizon, chaque enveloppe est liquidée une fois, sur la somme de ses
   placements, avec l'ancienneté de l'enveloppe : abattement de
   l'assurance-vie et seuil de primes s'appliquent au contrat, pas à chaque
   versement. Les parts de SCPI détenues en direct sont cédées lot par lot,
   chaque lot avec son ancienneté.

Chaque euro versé suit l'allocation cible et n'est pas rééquilibré ensuite,
comme dans GSE++ : la valeur projetée est la somme exacte des trajectoires de
chaque versement (assemblage linéaire). Seul l'impôt de sortie, calculé par
enveloppe, n'est pas linéaire.

L'épargne existante (:class:`Holding`) reste dans ses placements : elle n'est
ni réallouée ni soumise à des frais d'entrée, garde son prix de revient et
l'ancienneté de son enveloppe, et rejoint l'enveloppe à la liquidation.

Les retraits avant l'horizon ne sont pas modélisés : ils sont refusés.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from investment_calculator.modules.net_returns import (
    TaxProfile,
    _distributed_yield,
    distributes_rental_income,
    fund_distribution_rate,
    rental_income_tax_rate,
)
from investment_calculator.modules.placements import entry_fee_rates
from investment_calculator.modules.real_estate_fund import project_distributing
from investment_calculator.placement_catalog import PlacementCatalog
from investment_calculator.wrapper_allocation import TOLERANCE
from investment_calculator.wrapper_tax import (
    RealEstateLot,
    liquidation_tax,
    real_estate_liquidation_tax,
)

logger = logging.getLogger(__name__)

__all__ = [
    "Holding", "WealthSimulation", "WealthWaterfall", "contribution_flows", "simulate_wealth",
    "wealth_waterfall",
]


@dataclass(frozen=True)
class Holding:
    """
    Épargne existante, laissée dans un placement du catalogue.

    Attributes:
        placement_id: placement du catalogue qui la porte.
        value: valeur actuelle, en euros.
        contributions: versements cumulés, en euros : prix de revient d'un
            compte-titres ou d'un PEA, primes versées d'une assurance-vie.
        years_held: ancienneté de l'enveloppe, en années.
    """

    placement_id: str
    value: float
    contributions: float
    years_held: float

    def __post_init__(self) -> None:
        if self.value < 0 or self.contributions < 0 or self.years_held < 0:
            raise ValueError(
                f"Épargne existante sur {self.placement_id!r} : valeur, versements et "
                f"ancienneté doivent être positifs (reçu {self.value}, "
                f"{self.contributions}, {self.years_held})."
            )


@dataclass
class _WrapperBook:
    """Cumul, par enveloppe, des placements qu'elle contient."""

    value: np.ndarray
    basis: np.ndarray
    taxed: np.ndarray
    paid: float = 0.0
    annual_income: bool = False
    lots: list[RealEstateLot] = field(default_factory=list)
    value_by_year: np.ndarray | None = None
    """Valeur de l'enveloppe à chaque date, [scénarios, années + 1] (ADR 0007)."""
    basis_by_year: np.ndarray | None = None
    """Prix de revient à chaque date, [scénarios, années + 1]."""

    def add_years(self, value: np.ndarray, basis: np.ndarray) -> None:
        """Ajouter des trajectoires de valeur et de prix de revient, [scénarios, dates]."""
        if self.value_by_year is None or self.basis_by_year is None:
            self.value_by_year = np.zeros_like(value, dtype=float)
            self.basis_by_year = np.zeros_like(basis, dtype=float)
        self.value_by_year = self.value_by_year + value
        self.basis_by_year = self.basis_by_year + basis


@dataclass(frozen=True)
class WealthSimulation:
    """Patrimoine projeté par scénario, avant et après l'impôt de sortie."""

    scenario_ids: list[str]
    value_paths: np.ndarray = field(repr=False)  # [scénarios, années + 1], avant impôt de sortie
    net_terminal: np.ndarray = field(repr=False)  # [scénarios], après impôt de sortie
    contributions: dict[str, float]  # enveloppe -> versements cumulés, en euros
    income_tax: dict[str, np.ndarray] = field(repr=False)  # enveloppe -> impôt annuel cumulé
    exit_tax: dict[str, np.ndarray] = field(repr=False)  # enveloppe -> impôt de sortie

    def statistics(self) -> dict[str, object]:
        """Statistiques du patrimoine net à l'horizon, sur les scénarios."""
        net = self.net_terminal
        tail = net[net <= np.percentile(net, 5)]
        return {
            "mean_terminal_wealth": float(net.mean()),
            "median_terminal_wealth": float(np.median(net)),
            "std_terminal_wealth": float(net.std()),
            "percentiles": {str(q): float(np.percentile(net, q)) for q in (5, 25, 50, 75, 95)},
            "var_95": float(np.percentile(net, 5)),
            "cvar_95": float(tail.mean()),
            "total_contributions": float(sum(self.contributions.values())),
            "mean_tax_by_wrapper": {
                w: float((self.income_tax[w] + self.exit_tax[w]).mean()) for w in self.exit_tax
            },
        }


def contribution_flows(time_series: pd.DataFrame, n_periods: int) -> np.ndarray:
    """
    Versements par année : ``flows[0]`` est la mise initiale, ``flows[t]`` le
    versement de fin d'année ``t``.

    Raises:
        ValueError: série vide ou sans colonne de versements.
        NotImplementedError: la série contient un retrait avant l'horizon. Un
            retrait à l'horizon même est ignoré : le patrimoine y est liquidé.
    """
    if time_series.empty:
        raise ValueError(
            "investment_time_series est vide : la projection a besoin des versements "
            "de l'utilisateur (module 3, user_profile)."
        )
    if "net_flow" in time_series.columns:
        series = time_series["net_flow"]
    elif "contribution" in time_series.columns:
        series = time_series["contribution"] - time_series.get("withdrawal", 0.0)
    else:
        raise ValueError("investment_time_series doit contenir 'net_flow' ou 'contribution'.")
    flows = np.zeros(n_periods + 1)
    values = series.to_numpy(dtype=float)[: n_periods + 1]
    flows[: len(values)] = values
    if flows[n_periods] < 0:
        # Un retrait à l'horizon même coïncide avec la liquidation : tout le
        # patrimoine est alors restitué, le retrait n'a rien à retrancher.
        logger.info(
            "Retrait de %.0f à l'horizon %d ignoré : le patrimoine y est liquidé.",
            -flows[n_periods], n_periods,
        )
        flows[n_periods] = 0.0
    if (flows < 0).any():
        years = np.flatnonzero(flows < 0).tolist()
        raise NotImplementedError(
            f"Retraits aux années {years} : la projection par placement ne modélise pas "
            "encore les retraits avant l'horizon. Retirez-les du profil ou ramenez "
            "l'horizon avant le premier retrait."
        )
    return flows


def simulate_wealth(
    gross: pd.DataFrame,
    catalog: PlacementCatalog,
    profile: TaxProfile,
    weights: pd.Series,
    flows: np.ndarray,
    horizon: int,
    holdings: tuple[Holding, ...] = (),
    *,
    entry_fees: bool = True,
    annual_income_tax: bool = True,
) -> WealthSimulation:
    """
    Projeter le patrimoine net d'une allocation entre placements.

    Args:
        gross: GSE+, indexé par (``scenario_id``, ``time_period``), une colonne par
            placement.
        catalog: catalogue des placements et, par lui, le régime fiscal.
        profile: situation fiscale ; seuls ``couple`` et ``wrapper_seniority``
            servent ici, les montants venant de ``flows``.
        weights: poids par placement (somme 1), par exemple
            ``optimize_horizon(...).weights``.
        flows: versements par année (:func:`contribution_flows`).
        horizon: année de liquidation, de 1 à la durée des scénarios.
        holdings: épargne existante, laissée dans ses placements. L'ancienneté
            d'une enveloppe est la plus grande entre ``profile.wrapper_seniority``
            et celle de ses avoirs.
        entry_fees, annual_income_tax: ``False`` retire les frais d'entrée, ou
            l'impôt annuel sur les revenus distribués. Sert uniquement à décomposer le
            patrimoine (:func:`wealth_waterfall`), jamais à une projection.

    Raises:
        ValueError: poids qui ne somment pas à 1, placement absent de GSE+,
            horizon hors des scénarios, ou aucun versement.
    """
    if not np.isclose(float(weights.sum()), 1.0) or (weights < -TOLERANCE).any():
        raise ValueError(f"Les poids doivent être positifs et sommer à 1 (somme {weights.sum()}).")
    flows = np.asarray(flows, dtype=float)[: horizon + 1]
    if flows.sum() <= 0:
        raise ValueError("Aucun versement avant l'horizon : il n'y a rien à projeter.")

    paid = {str(pid): flows * float(w) for pid, w in weights.items() if w > 0}
    projection = project_positions(
        gross, catalog, profile, paid, horizon, holdings,
        entry_fees=entry_fees, annual_income_tax=annual_income_tax,
    )
    net_terminal, contributions, income_tax, exit_tax = liquidate_books(
        projection, catalog, profile, horizon
    )
    logger.info(
        "Patrimoine projeté à %d ans sur %d scénarios : médiane nette %.0f €",
        horizon, len(projection.scenario_ids), float(np.median(net_terminal)),
    )
    return WealthSimulation(
        projection.scenario_ids, projection.paths, net_terminal,
        {w: float(np.mean(c)) for w, c in contributions.items()}, income_tax, exit_tax,
    )


@dataclass
class PositionProjection:
    """
    Positions projetées jusqu'à une date de liquidation, avant l'impôt de sortie.

    Attributes:
        scenario_ids: identifiants des scénarios, dans l'ordre des lignes.
        paths: valeur cumulée des positions, [scénarios, années + 1].
        books: cumul par enveloppe (valeur, prix de revient, impôt annuel, versements).
        seniority: ancienneté de chaque enveloppe à la date 0, en années.
    """

    scenario_ids: list[str]
    paths: np.ndarray = field(repr=False)
    books: dict[str, _WrapperBook] = field(repr=False)
    seniority: dict[str, float]


def project_positions(
    gross: pd.DataFrame,
    catalog: PlacementCatalog,
    profile: TaxProfile,
    paid: dict[str, np.ndarray],
    horizon: int,
    holdings: tuple[Holding, ...] = (),
    *,
    entry_fees: bool = True,
    annual_income_tax: bool = True,
) -> PositionProjection:
    """
    Projeter des versements placement par placement, jusqu'à ``horizon``.

    ``paid[pid][t]`` est le versement dans ``pid`` à la date ``t`` (0 à
    ``horizon``). La liquidation se fait ensuite avec :func:`liquidate_books`.
    :func:`simulate_wealth` en est le cas d'un seul jeu de poids.

    Raises:
        ValueError: placement absent de GSE+, ou horizon hors des scénarios.
    """
    missing = [p for p in [*paid, *(h.placement_id for h in holdings)]
               if p not in gross.columns]
    if missing:
        raise ValueError(
            f"Placements absents de GSE+ : {missing}. Disponibles : {list(gross.columns)}."
        )
    ordered = gross.sort_index()
    scenario_ids = list(dict.fromkeys(ordered.index.get_level_values(0)))
    n_scenarios = len(scenario_ids)
    n_periods = len(ordered) // n_scenarios
    if not 1 <= horizon <= n_periods:
        raise ValueError(
            f"Horizon {horizon} hors des scénarios : il doit être entre 1 et {n_periods}."
        )
    regime = catalog.regime
    fee_rates = entry_fee_rates(catalog, list(paid))
    if not entry_fees:
        fee_rates = dict.fromkeys(fee_rates, 0.0)
    paths = np.zeros((n_scenarios, horizon + 1))
    books: dict[str, _WrapperBook] = {}
    seniority = {w: float(y) for w, y in profile.wrapper_seniority.items()}

    def project(
        pid: str, paid: np.ndarray, fee: float, value0: float, basis0: float, years0: float = 0.0
    ) -> None:
        """Projeter une position : mise de départ, puis versements de fin d'année."""
        placement = catalog.placement(pid)
        wrapper = str(placement["wrapper"])
        spec = regime.wrapper(wrapper)
        returns = ordered[pid].to_numpy(dtype=float).reshape(n_scenarios, n_periods)[:, :horizon]
        book = books.setdefault(wrapper, _WrapperBook(
            np.zeros(n_scenarios), np.zeros(n_scenarios), np.zeros(n_scenarios)
        ))
        if distributes_rental_income(regime, wrapper):
            support = placement["support"]
            position = project_distributing(
                returns, paid, entry_fee=fee,
                distribution_yield=fund_distribution_rate(
                    str(support.get("series") or support.get("reference_series"))
                ),
                income_tax_rate=(
                    rental_income_tax_rate(regime, profile) if annual_income_tax else 0.0
                ),
                initial_value=value0, initial_cost=basis0,
                initial_years=years0,
            )
            paths[:] += position.value
            # Prix de revient d'un fonds distribuant : les versements cumulés.
            cumulative = basis0 + np.cumsum(np.asarray(paid, dtype=float))
            book.add_years(position.value,
                           np.broadcast_to(cumulative, position.value.shape).copy())
            book.value += position.value[:, horizon]
            book.taxed += position.income_tax.sum(axis=1)
            book.paid += basis0 + float(paid.sum())
            book.lots.extend(position.lots(horizon))
            return
        income_yield, income_rate = None, 0.0
        if (annual_income_tax and spec.get("tax_treatment") == "taxable"
                and not spec.get("growth_taxed_annually")):
            rule = regime.select_withdrawal_rule(wrapper, holding_years=0.0)
            income_rate = regime.resolve_income_tax_rate(
                rule, taxable_amount=1.0
            ) + regime.resolve_social_rate(rule)
            support = placement["support"]
            # Un fonds de capitalisation n'est imposé qu'à la sortie, comme
            # dans GSE++ (net_returns.build_net_returns).
            if support.get("income", "distributing") == "distributing":
                income_yield = _distributed_yield(
                    str(support.get("series") or support.get("reference_series")), returns
                )
        value = np.full(n_scenarios, value0 + paid[0] * (1.0 - fee))
        basis = np.full(n_scenarios, basis0 + paid[0])
        taxed = np.zeros(n_scenarios)
        paths[:, 0] += value
        values = np.empty((n_scenarios, horizon + 1))
        bases = np.empty((n_scenarios, horizon + 1))
        values[:, 0], bases[:, 0] = value, basis
        for t in range(horizon):
            grown = value * (1.0 + returns[:, t])
            if income_yield is not None:
                tax = value * income_yield[:, t] * income_rate
                grown -= tax
                taxed += tax
                basis += value * income_yield[:, t] - tax
            value = np.clip(grown, 0.0, None) + paid[t + 1] * (1.0 - fee)
            basis += paid[t + 1]
            paths[:, t + 1] += value
            values[:, t + 1], bases[:, t + 1] = value, basis
        book.add_years(values, bases)
        book.value += value
        book.basis += basis
        book.taxed += taxed
        book.paid += basis0 + float(paid.sum())
        book.annual_income = book.annual_income or income_yield is not None

    for pid, amounts in paid.items():
        project(pid, np.asarray(amounts, dtype=float)[: horizon + 1], fee_rates[pid], 0.0, 0.0)
    no_flow = np.zeros(horizon + 1)
    for holding in holdings:
        # Ni frais d'entrée ni réallocation : l'avoir garde sa valeur et son prix de revient.
        project(
            holding.placement_id, no_flow, 0.0, holding.value, holding.contributions,
            holding.years_held,
        )
        wrapper = str(catalog.placement(holding.placement_id)["wrapper"])
        seniority[wrapper] = max(seniority.get(wrapper, 0.0), holding.years_held)

    return PositionProjection(scenario_ids, paths, books, seniority)


def liquidate_books(
    projection: PositionProjection,
    catalog: PlacementCatalog,
    profile: TaxProfile,
    horizon: int,
) -> tuple[np.ndarray, dict[str, np.ndarray], dict[str, np.ndarray], dict[str, np.ndarray]]:
    """
    Liquider chaque enveloppe en ``horizon``, une fois, sur la somme de ses placements.

    Les versements d'une enveloppe (``_WrapperBook.paid``) peuvent varier d'un
    scénario à l'autre (réinvestissement d'un surplus, :mod:`tranche_simulation`) :
    l'impôt est alors calculé scénario par scénario, car les seuils de primes de
    l'assurance-vie dépendent des versements.

    Returns:
        Patrimoine net par scénario, puis par enveloppe : versements, impôt annuel
        cumulé et impôt de sortie.
    """
    regime = catalog.regime
    n_scenarios = len(projection.scenario_ids)
    net_terminal = np.zeros(n_scenarios)
    contributions: dict[str, np.ndarray] = {}
    income_tax: dict[str, np.ndarray] = {}
    exit_tax: dict[str, np.ndarray] = {}
    for wrapper, book in projection.books.items():
        holding_years = projection.seniority.get(wrapper, 0.0) + horizon
        if book.lots:
            net = real_estate_liquidation_tax(
                regime, wrapper, book.lots, couple=profile.couple
            ).net_value
        elif np.ndim(book.paid) == 0:
            net = liquidation_tax(
                regime, wrapper, contributions=float(book.paid), final_value=book.value,
                holding_years=holding_years, couple=profile.couple,
                cost_basis=book.basis if book.annual_income else None,
            ).net_value
        else:
            net = _liquidate_by_scenario(regime, wrapper, book, holding_years, profile.couple)
        net_terminal += net
        contributions[wrapper] = np.broadcast_to(np.asarray(book.paid, dtype=float), (n_scenarios,))
        income_tax[wrapper] = book.taxed
        exit_tax[wrapper] = book.value - net
    return net_terminal, contributions, income_tax, exit_tax


def _liquidate_by_scenario(
    regime: object, wrapper: str, book: _WrapperBook, holding_years: float, couple: bool
) -> np.ndarray:
    """
    Liquidation scénario par scénario, pour des versements qui varient entre scénarios.

    Des retraits peuvent dépasser les versements (versements nets négatifs), ou
    vider l'enveloppe (valeur nulle ou négative) : ce qui a été retiré au-delà des
    versements est du gain. L'impôt porte donc toujours sur valeur − versements
    nets (ou prix de revient), le gain total de l'enveloppe, déjà retiré ou non.
    Sans gain, une telle enveloppe n'a ni impôt ni crédit de moins-value.
    """
    paid = np.asarray(book.paid, dtype=float)
    net = book.value.astype(float).copy()
    for k in range(len(net)):
        if book.value[k] <= 0 or paid[k] < 0:
            gain = float(book.value[k] - (book.basis[k] if book.annual_income else paid[k]))
            if gain > 0:
                premiums = max(float(paid[k]), 0.0)
                net[k] -= liquidation_tax(
                    regime,  # type: ignore[arg-type]
                    wrapper, contributions=premiums, final_value=premiums + gain,
                    holding_years=holding_years, couple=couple,
                ).total_tax[0]
            continue
        net[k] = liquidation_tax(
            regime,  # type: ignore[arg-type]
            wrapper, contributions=float(paid[k]), final_value=float(book.value[k]),
            holding_years=holding_years, couple=couple,
            cost_basis=float(book.basis[k]) if book.annual_income else None,
        ).net_value[0]
    return net


@dataclass(frozen=True)
class WealthWaterfall:
    """
    Du capital de départ au patrimoine net : moyennes sur les scénarios, en euros.

    Les étapes s'enchaînent et s'additionnent exactement :
    ``starting_capital + market_gains - fees - income_tax - exit_tax == net_wealth``.
    Chaque coût est mesuré par différence entre deux projections des mêmes
    scénarios, l'une avec ce coût et l'autre sans. Il compte donc aussi ce que
    l'argent prélevé aurait rapporté jusqu'à l'horizon.
    """

    existing_savings: float  # valeur actuelle de l'épargne existante
    contributions: float  # nouveaux versements
    market_gains: float  # gains des marchés, sans frais ni impôt
    fees: float  # frais d'entrée et frais annuels du catalogue
    income_tax: float  # impôt annuel sur les revenus distribués (compte-titres, SCPI en direct)
    exit_tax: float  # impôt de sortie à l'horizon
    net_wealth: float

    @property
    def starting_capital(self) -> float:
        """Épargne existante et nouveaux versements."""
        return self.existing_savings + self.contributions

    def as_steps(self) -> list[tuple[str, float]]:
        """Étapes de la cascade, coûts en négatif, pour un graphique."""
        return [
            ("Épargne existante", self.existing_savings),
            ("Versements", self.contributions),
            ("Gains des marchés", self.market_gains),
            ("Frais", -self.fees),
            ("Impôt annuel", -self.income_tax),
            ("Impôt de sortie", -self.exit_tax),
        ]


def wealth_waterfall(
    gross: pd.DataFrame,
    gross_without_fees: pd.DataFrame,
    catalog: PlacementCatalog,
    profile: TaxProfile,
    weights: pd.Series,
    flows: np.ndarray,
    horizon: int,
    holdings: tuple[Holding, ...] = (),
) -> WealthWaterfall:
    """
    Décomposer le patrimoine net projeté : gains, frais, impôt annuel, impôt de sortie.

    Trois projections des mêmes scénarios, du plus brut au plus net :

    1. sans frais ni impôt annuel (``gross_without_fees``, sans frais d'entrée) ;
    2. avec les frais, sans impôt annuel ;
    3. la projection réelle, dont on lit la valeur avant et après l'impôt de sortie.

    Les frais sont l'écart entre 1 et 2, l'impôt annuel l'écart entre 2 et 3,
    l'impôt de sortie l'écart entre la valeur de 3 et son net. L'ordre compte :
    les frais sont retranchés avant l'impôt, comme dans la projection.

    Args:
        gross: GSE+ (:func:`~investment_calculator.modules.placements.build_gross_placements`).
        gross_without_fees: le même GSE+, construit avec ``with_fees=False``.
        catalog, profile, weights, flows, horizon, holdings: comme :func:`simulate_wealth`.
    """
    args = (catalog, profile, weights, flows, horizon, holdings)
    raw = simulate_wealth(gross_without_fees, *args, entry_fees=False, annual_income_tax=False)
    with_fees = simulate_wealth(gross, *args, annual_income_tax=False)
    actual = simulate_wealth(gross, *args)

    raw_value = float(raw.value_paths[:, -1].mean())
    fee_value = float(with_fees.value_paths[:, -1].mean())
    pre_exit = float(actual.value_paths[:, -1].mean())
    net = float(actual.net_terminal.mean())
    existing = float(sum(h.value for h in holdings))
    contributions = float(np.asarray(flows, dtype=float)[: horizon + 1].sum())
    return WealthWaterfall(
        existing_savings=existing,
        contributions=contributions,
        market_gains=raw_value - existing - contributions,
        fees=raw_value - fee_value,
        income_tax=fee_value - pre_exit,
        exit_tax=pre_exit - net,
        net_wealth=net,
    )
