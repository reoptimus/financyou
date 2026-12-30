"""
Projection d'un plan par tranches, scénario par scénario.

La courbe de capital (:mod:`household_cash_flow`) est découpée en tranches
(:mod:`capital_tranches`). Chaque tranche reçoit la répartition optimale de sa
durée (:func:`placement_optimizer.optimize_by_horizon`). Ce module projette ce
plan sur GSE+, comme :mod:`wealth_simulation` projette une allocation unique :

1. **Poches.** Une tranche est versée l'année où la courbe l'atteint, frais
   d'entrée déduits, et suit les rendements GSE+ de ses placements.
2. **Retraits.** Les tranches retirées la même année (la courbe passe sous
   elles : un projet, un apport, une épargne négative) sont liquidées ensemble,
   enveloppe par enveloppe : l'abattement annuel de l'assurance-vie n'est compté
   qu'une fois par an. Leur valeur nette paie le montant de la tranche.
3. **Surplus ou déficit.** L'écart entre la valeur nette retirée et le montant
   à payer est réinvesti la même année avec la répartition de la durée qui reste
   jusqu'à l'horizon, s'il est positif. S'il est négatif, il est pris sur le
   capital encore placé, avec la même répartition, sans frais d'entrée.
4. **Horizon.** Les tranches encore placées, l'épargne existante et les surplus
   sont liquidés à l'horizon, une fois par enveloppe, comme dans
   :func:`wealth_simulation.simulate_wealth`.

Quand toutes les tranches restent placées jusqu'à l'horizon avec la même
répartition, la projection est exactement celle de ``simulate_wealth``.

Équivalent R : ``Assembl_investV3.R`` (``Rdt_liquide``). Le R faisait sortir de
la projection la valeur d'une tranche retirée, gain compris : le gain n'y était
ni dépensé ni réinvesti.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace

import numpy as np
import pandas as pd

from investment_calculator.modules.capital_tranches import Tranche
from investment_calculator.modules.net_returns import TaxProfile, distributes_rental_income
from investment_calculator.modules.purchasing_power import wealth_statistics
from investment_calculator.modules.tranche_allocation import required_horizons, tranche_weights
from investment_calculator.modules.wealth_simulation import (
    Holding,
    PositionProjection,
    _WrapperBook,
    liquidate_books,
    project_positions,
)
from investment_calculator.placement_catalog import PlacementCatalog

logger = logging.getLogger(__name__)

__all__ = [
    "KNOWN_GAPS", "TranchePlanSimulation", "TrancheWithdrawal", "WrapperState", "plan_horizons",
    "simulate_tranche_plan", "withdrawal_net_value",
]

KNOWN_GAPS = [
    "Un retrait avant l'horizon est imposé sur les versements et les gains des seules "
    "tranches retirées, et non au prorata des gains du contrat entier comme un rachat "
    "partiel d'assurance-vie.",
    "Un retrait d'un PEA avant 5 ans en entraîne la clôture ; la projection garde le "
    "reste du PEA ouvert.",
    "L'ancienneté d'une enveloppe est comptée depuis le début du plan (année 0), même "
    "si elle ne reçoit son premier versement que plus tard.",
    "L'épargne prélevée pour payer une dépense est imposée à la fin de la projection, avec "
    "le reste de son enveloppe, et non l'année du retrait. Ce qui reviendrait aux enfants "
    "ne déduit pas cet impôt.",
    "Le surplus ou le déficit d'une tranche retirée n'est pas placé en SCPI détenue en "
    "direct : sa part est répartie entre les autres placements de la répartition.",
]


@dataclass(frozen=True)
class TrancheWithdrawal:
    """
    Tranches retirées une même année pour financer une dépense.

    Attributes:
        year: année du retrait.
        amount: montant à payer, en euros : la baisse de la courbe de capital.
        net_value: valeur nette d'impôt des tranches retirées, par scénario.
        tax: impôt de sortie de ce retrait, par scénario.
    """

    year: int
    amount: float
    net_value: np.ndarray = field(repr=False)
    tax: np.ndarray = field(repr=False)

    @property
    def surplus(self) -> np.ndarray:
        """Valeur nette moins montant à payer : réinvestie si positive, prélevée sinon."""
        return self.net_value - self.amount

    @property
    def funded_share(self) -> float:
        """Part des scénarios où les tranches retirées suffisent à payer le montant."""
        return float((self.surplus >= -1e-9).mean())


@dataclass(frozen=True)
class TranchePlanSimulation:
    """Patrimoine d'un plan par tranches, par scénario, avant et après l'impôt de sortie."""

    scenario_ids: list[str]
    value_paths: np.ndarray = field(repr=False)  # [scénarios, années + 1], capital placé
    net_terminal: np.ndarray = field(repr=False)  # [scénarios], après impôt de sortie
    contributions: float  # euros versés dans le plan (somme des tranches)
    unplaced: float  # euros qui n'arrivent qu'à l'horizon, non placés
    withdrawals: list[TrancheWithdrawal]
    income_tax: dict[str, np.ndarray] = field(repr=False)  # enveloppe -> impôt annuel cumulé
    exit_tax: dict[str, np.ndarray] = field(repr=False)  # enveloppe -> impôt de sortie à l'horizon
    # Enveloppe -> valeur à l'horizon avant impôt de sortie, [scénarios].
    terminal_value: dict[str, np.ndarray] = field(repr=False, default_factory=dict)
    # Enveloppe -> versements nets de chaque année, [scénarios, années + 1] : tranches
    # restées jusqu'à l'horizon et surplus réinvestis (négatifs s'ils sont prélevés).
    premiums_by_year: dict[str, np.ndarray] = field(repr=False, default_factory=dict)
    # Enveloppe -> prix de revient à l'horizon, [scénarios].
    terminal_basis: dict[str, np.ndarray] = field(repr=False, default_factory=dict)
    # Enveloppe -> valeur et prix de revient à chaque date, [scénarios, années + 1],
    # avant impôt de sortie : tranches pas encore retirées, gardées et surplus
    # réinvestis (ADR 0007, âge de décès tiré au hasard).
    value_by_year: dict[str, np.ndarray] = field(repr=False, default_factory=dict)
    basis_by_year: dict[str, np.ndarray] = field(repr=False, default_factory=dict)
    # Versements de chaque groupe de tranches retirées ensemble : (année de retrait,
    # enveloppe -> versements par date, [années + 1]).
    withdrawn_premiums: list[tuple[int, dict[str, np.ndarray]]] = field(
        repr=False, default_factory=list)
    # Sommes propres à chaque scénario (ADR 0009) : année -> euros courants,
    # [scénarios] ; reçues (héritage) placées, payées (reste à charge d'un
    # proche) prélevées, de leur année à l'horizon.
    inflows: dict[int, np.ndarray] = field(repr=False, default_factory=dict)

    def statistics(self) -> dict[str, object]:
        """Statistiques du patrimoine net à l'horizon et financement des retraits."""
        return {
            **wealth_statistics(self.net_terminal),
            "total_contributions": self.contributions,
            "withdrawals": [
                {"year": w.year, "amount": w.amount, "funded_share": w.funded_share,
                 "median_surplus": float(np.median(w.surplus))}
                for w in self.withdrawals
            ],
        }

    def state_at(self, year: int) -> WrapperState:
        """
        Valeur, prix de revient et versements nets encore investis, enveloppe par
        enveloppe, à la date ``year`` (un décès cette année-là), avant impôt de
        sortie. À l'horizon, ce sont ``terminal_value`` et ``terminal_basis``.

        Raises:
            ValueError: date hors de 0 à l'horizon.
        """
        horizon = self.value_paths.shape[1] - 1
        if not 0 <= year <= horizon:
            raise ValueError(f"Date {year} hors du plan : choisissez-la de 0 à {horizon}.")
        if year == horizon:
            return WrapperState(dict(self.terminal_value), dict(self.terminal_basis),
                                {w: p.copy() for w, p in self.premiums_by_year.items()})
        n_scenarios = len(self.scenario_ids)
        premiums: dict[str, np.ndarray] = {}
        for wrapper, flows in self.premiums_by_year.items():
            alive = np.zeros((n_scenarios, horizon + 1))
            alive[:, : year + 1] = flows[:, : year + 1]
            premiums[wrapper] = alive
        for withdrawal_year, paid in self.withdrawn_premiums:
            if withdrawal_year <= year:
                continue
            for wrapper, flows in paid.items():
                alive = premiums.setdefault(wrapper, np.zeros((n_scenarios, horizon + 1)))
                alive[:, : year + 1] += flows[None, : year + 1]
        return WrapperState(
            {w: v[:, year].copy() for w, v in self.value_by_year.items()},
            {w: b[:, year].copy() for w, b in self.basis_by_year.items()},
            premiums,
        )


@dataclass(frozen=True)
class WrapperState:
    """Enveloppes à une date : valeur, prix de revient, versements nets par date."""

    value: dict[str, np.ndarray]
    basis: dict[str, np.ndarray]
    premiums_by_year: dict[str, np.ndarray]

    @property
    def total(self) -> np.ndarray:
        """Valeur de toutes les enveloppes, avant impôt de sortie, [scénarios]."""
        values = list(self.value.values())
        return np.asarray(sum(values[1:], values[0].copy()) if values else np.zeros(0))


def plan_horizons(tranches: Sequence[Tranche]) -> list[int]:
    """
    Durées dont le plan a besoin d'une répartition optimale : celle de chaque
    tranche, et celle qui reste jusqu'à l'horizon après chaque retrait, pour y
    réinvestir le surplus.
    """
    needed = set(required_horizons(tranches))
    for tranche in tranches:
        if tranche.withdrawal_year is not None and tranche.horizon > tranche.withdrawal_year:
            needed.add(tranche.horizon - tranche.withdrawal_year)
    return sorted(needed)


def simulate_tranche_plan(
    gross: pd.DataFrame,
    catalog: PlacementCatalog,
    profile: TaxProfile,
    tranches: Sequence[Tranche],
    weights_by_horizon: pd.DataFrame,
    holdings: tuple[Holding, ...] = (),
    *,
    weights_by_withdrawal: Mapping[int | None, pd.DataFrame] | None = None,
    entry_fees: bool = True,
    annual_income_tax: bool = True,
    exit_tax: bool = True,
    scenario_inflows: Mapping[int, np.ndarray] | None = None,
) -> TranchePlanSimulation:
    """
    Projeter un plan par tranches jusqu'à son horizon.

    Args:
        gross: GSE+ (:func:`~investment_calculator.modules.placements.build_gross_placements`).
        catalog: catalogue des placements et, par lui, le régime fiscal.
        profile: situation fiscale (couple, ancienneté des enveloppes, tranche marginale).
        tranches: tranches d'une même courbe de capital.
        weights_by_horizon: poids par placement (lignes) et par durée (colonnes),
            pour toutes les durées de :func:`plan_horizons`.
        holdings: épargne existante, laissée dans ses placements jusqu'à l'horizon.
        weights_by_withdrawal: pour une année de retrait, poids par durée des
            tranches retirées cette année-là, à la place de ``weights_by_horizon``
            (:func:`tranche_allocation.tranche_weights`).
        entry_fees, annual_income_tax, exit_tax: ``False`` retire les frais
            d'entrée, l'impôt annuel ou l'impôt de sortie (aux retraits comme à
            l'horizon). Sert uniquement à décomposer le patrimoine
            (:func:`tranche_metrics.tranche_waterfall`), jamais à une projection.
            Les tranches gardées jusqu'à l'horizon suivent la clé ``None`` de
            ``weights_by_withdrawal`` si elle existe (ADR 0007).
        scenario_inflows: année -> somme en euros courants de chaque scénario
            (ordre de GSE+) : reçue si positive, placée de cette année à
            l'horizon selon la répartition de la durée restante ; payée si
            négative, prélevée de la même façon sans frais d'entrée ; comme le
            surplus ou le déficit d'un retrait (ADR 0009). La durée
            ``horizon − année`` doit figurer dans ``weights_by_horizon`` ; une
            somme de l'horizon n'est ni placée ni prélevée : elle s'ajoute au
            liquide.

    Raises:
        ValueError: aucune tranche, horizons différents, durée sans répartition,
            ou poids qui ne somment pas à 1.
    """
    horizon = _check_plan(tranches, weights_by_horizon, weights_by_withdrawal)
    seniority = {w: float(y) for w, y in profile.wrapper_seniority.items()}
    for holding in holdings:
        wrapper = str(catalog.placement(holding.placement_id)["wrapper"])
        seniority[wrapper] = max(seniority.get(wrapper, 0.0), holding.years_held)
    profile = replace(profile, wrapper_seniority=seniority)
    options = {"entry_fees": entry_fees, "annual_income_tax": annual_income_tax}

    withdrawals: list[TrancheWithdrawal] = []
    paths: np.ndarray | None = None
    group_years: list[tuple[int, PositionProjection, dict[str, np.ndarray]]] = []
    by_year: dict[int | None, list[Tranche]] = {}
    for tranche in tranches:
        if tranche.duration > 0:
            by_year.setdefault(tranche.withdrawal_year, []).append(tranche)
    for year in sorted(y for y in by_year if y is not None):
        group = by_year[year]
        group_paid = _paid(group, weights_by_horizon, year, weights_by_withdrawal)
        projection, net, taxes = _withdraw(
            gross, catalog, profile, group, group_paid, year, exit_tax, options,
        )
        group_years.append((year, projection, group_paid))
        withdrawals.append(TrancheWithdrawal(
            year=year, amount=float(sum(t.due for t in group)), net_value=net,
            tax=sum(taxes.values(), np.zeros_like(net)),
        ))
        paths = _add_paths(paths, projection.paths[:, :year], horizon)

    kept_paid = _paid(by_year.get(None, []), weights_by_horizon, horizon, weights_by_withdrawal)
    final = project_positions(gross, catalog, profile, kept_paid, horizon, holdings, **options)
    n_scenarios = len(final.scenario_ids)
    premiums: dict[str, np.ndarray] = {}
    for pid, flows in kept_paid.items():
        wrapper = str(catalog.placement(pid)["wrapper"])
        premiums.setdefault(wrapper, np.zeros((n_scenarios, horizon + 1)))
        premiums[wrapper] += flows[None, :]
    paths = _add_paths(paths, final.paths, horizon)
    cash_at_horizon = np.zeros(n_scenarios)
    for withdrawal in withdrawals:
        if withdrawal.year == horizon:
            cash_at_horizon += withdrawal.surplus
            continue
        reinvested = _reinvest(
            gross, catalog, profile, final, withdrawal,
            weights_by_horizon[horizon - withdrawal.year], horizon, entry_fees,
            annual_income_tax, premiums,
        )
        paths[:, withdrawal.year:] += reinvested
    inflows = {int(y): np.asarray(a, dtype=float) for y, a in (scenario_inflows or {}).items()}
    for year, amounts in sorted(inflows.items()):
        if year == horizon:
            cash_at_horizon += amounts
            continue
        arrival = TrancheWithdrawal(year=year, amount=0.0, net_value=amounts,
                                    tax=np.zeros_like(amounts))
        paths[:, year:] += _reinvest(
            gross, catalog, profile, final, arrival, weights_by_horizon[horizon - year],
            horizon, entry_fees, annual_income_tax, premiums,
        )
    net_terminal, _, income_tax, exit_taxes = _liquidate(final, catalog, profile, horizon, exit_tax)
    value_by_year, basis_by_year, withdrawn_premiums = _years_of(
        final, group_years, catalog, horizon)
    unplaced = float(sum(t.amount for t in tranches if t.duration == 0))
    paths[:, horizon] += unplaced + cash_at_horizon
    net_terminal = net_terminal + unplaced + cash_at_horizon
    logger.info(
        "Plan par tranches projeté à %d ans : %d retrait(s), médiane nette %.0f €",
        horizon, len(withdrawals), float(np.median(net_terminal)),
    )
    return TranchePlanSimulation(
        scenario_ids=final.scenario_ids, value_paths=paths, net_terminal=net_terminal,
        contributions=float(sum(t.amount for t in tranches)), unplaced=unplaced,
        withdrawals=withdrawals, income_tax=income_tax, exit_tax=exit_taxes,
        terminal_value={w: np.asarray(b.value, dtype=float) for w, b in final.books.items()},
        terminal_basis={w: np.asarray(b.basis, dtype=float) for w, b in final.books.items()},
        premiums_by_year=premiums,
        value_by_year=value_by_year, basis_by_year=basis_by_year,
        withdrawn_premiums=withdrawn_premiums, inflows=inflows,
    )


def _years_of(
    final: PositionProjection,
    group_years: Sequence[tuple[int, PositionProjection, dict[str, np.ndarray]]],
    catalog: PlacementCatalog,
    horizon: int,
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray], list[tuple[int, dict[str, np.ndarray]]]]:
    """
    Enveloppes à chaque date : celles gardées jusqu'à l'horizon (surplus
    réinvestis compris), et celles des tranches pas encore retirées, jusqu'à
    l'année avant leur retrait.
    """
    n_scenarios = len(final.scenario_ids)
    values: dict[str, np.ndarray] = {}
    bases: dict[str, np.ndarray] = {}

    def add(wrapper: str, value: np.ndarray, basis: np.ndarray, end: int) -> None:
        values.setdefault(wrapper, np.zeros((n_scenarios, horizon + 1)))
        bases.setdefault(wrapper, np.zeros((n_scenarios, horizon + 1)))
        values[wrapper][:, :end] += value[:, :end]
        bases[wrapper][:, :end] += basis[:, :end]

    for wrapper, book in final.books.items():
        if book.value_by_year is not None and book.basis_by_year is not None:
            add(wrapper, book.value_by_year, book.basis_by_year, horizon + 1)
    withdrawn: list[tuple[int, dict[str, np.ndarray]]] = []
    for year, projection, paid in group_years:
        for wrapper, book in projection.books.items():
            if book.value_by_year is not None and book.basis_by_year is not None:
                add(wrapper, book.value_by_year, book.basis_by_year, year)
        flows: dict[str, np.ndarray] = {}
        for pid, amounts in paid.items():
            wrapper = str(catalog.placement(pid)["wrapper"])
            padded = flows.setdefault(wrapper, np.zeros(horizon + 1))
            padded[: len(amounts)] += amounts
        withdrawn.append((year, flows))
    return values, bases, withdrawn


def _liquidate(
    projection: PositionProjection, catalog: PlacementCatalog, profile: TaxProfile,
    year: int, exit_tax: bool,
) -> tuple[np.ndarray, dict[str, np.ndarray], dict[str, np.ndarray], dict[str, np.ndarray]]:
    """Liquidation de :func:`liquidate_books`, ou valeur avant impôt sans ``exit_tax``."""
    if exit_tax:
        return liquidate_books(projection, catalog, profile, year)
    n_scenarios = len(projection.scenario_ids)
    books = projection.books
    value = sum((b.value for b in books.values()), np.zeros(n_scenarios))
    zero = {w: np.zeros(n_scenarios) for w in books}
    paid = {
        w: np.broadcast_to(np.asarray(b.paid, dtype=float), (n_scenarios,))
        for w, b in books.items()
    }
    return value, paid, {w: b.taxed for w, b in books.items()}, zero


def withdrawal_net_value(
    gross: pd.DataFrame,
    catalog: PlacementCatalog,
    profile: TaxProfile,
    group: Sequence[Tranche],
    weights_by_duration: pd.DataFrame,
) -> np.ndarray:
    """
    Valeur nette d'impôt, par scénario, des tranches ``group`` retirées ensemble
    leur année de retrait, chacune avec la répartition de sa durée dans
    ``weights_by_duration`` : le calcul de :func:`simulate_tranche_plan`, isolé
    pour chercher l'aversion d'un projet (ADR 0006, enjeu).

    Raises:
        ValueError: tranches de retraits différents, ou sans retrait.
    """
    years = {t.withdrawal_year for t in group}
    if len(years) != 1 or None in years:
        raise ValueError(
            f"Années de retrait {sorted(years, key=str)} : donnez les tranches d'un seul "
            "retrait avant l'horizon."
        )
    year = int(years.pop())  # type: ignore[arg-type]
    paid = _paid(group, weights_by_duration, year, None)
    return _withdraw(gross, catalog, profile, group, paid, year, True, {})[1]


def _withdraw(
    gross: pd.DataFrame,
    catalog: PlacementCatalog,
    profile: TaxProfile,
    group: Sequence[Tranche],
    paid: dict[str, np.ndarray],
    year: int,
    exit_tax: bool,
    options: Mapping[str, bool],
) -> tuple[PositionProjection, np.ndarray, dict[str, np.ndarray]]:
    """Projeter puis liquider ensemble les tranches retirées l'année ``year``."""
    projection = project_positions(gross, catalog, profile, paid, year, (), **options)
    net, _, _, taxes = _liquidate(projection, catalog, profile, year, exit_tax)
    return projection, net, taxes


def _check_plan(
    tranches: Sequence[Tranche],
    weights_by_horizon: pd.DataFrame,
    weights_by_withdrawal: Mapping[int | None, pd.DataFrame] | None = None,
) -> int:
    """Horizon commun des tranches, après contrôle des répartitions fournies."""
    if not tranches:
        raise ValueError(
            "Aucune tranche à projeter : la courbe de capital est nulle. "
            "Vérifiez l'épargne et les projets du foyer."
        )
    horizons = {t.horizon for t in tranches}
    if len(horizons) != 1:
        raise ValueError(
            f"Tranches d'horizons différents ({sorted(horizons)}) : projetez les tranches "
            "d'une seule courbe de capital."
        )
    needed = plan_horizons(tranches)
    missing = [h for h in needed if h not in weights_by_horizon.columns]
    if missing:
        raise ValueError(
            f"Pas de répartition pour les durées {missing} ans. Calculez-les avec "
            f"optimize_by_horizon(net, constraints, horizons=plan_horizons(tranches), ...)."
        )
    sums = weights_by_horizon[needed].sum(axis=0).to_numpy(dtype=float)
    if not np.allclose(sums, 1.0, atol=1e-6):
        raise ValueError(
            f"Les poids doivent sommer à 1 pour chaque durée ; reçu {sums.round(6).tolist()}."
        )
    for year, weights in (weights_by_withdrawal or {}).items():
        durations = sorted({t.duration for t in tranches
                            if t.withdrawal_year == year and t.duration > 0})
        absent = [d for d in durations if d not in weights.columns]
        if not durations or absent:
            raise ValueError(
                f"Répartition propre au retrait de l'année {year} : durées attendues "
                f"{durations}, manquantes {absent}. Donnez une colonne par durée des "
                "tranches retirées cette année-là."
            )
        own = weights[durations].sum(axis=0).to_numpy(dtype=float)
        if not np.allclose(own, 1.0, atol=1e-6):
            raise ValueError(
                f"Retrait de l'année {year} : les poids doivent sommer à 1 pour chaque "
                f"durée ; reçu {own.round(6).tolist()}."
            )
    return horizons.pop()


def _paid(
    tranches: Sequence[Tranche],
    weights_by_horizon: pd.DataFrame,
    end: int,
    weights_by_withdrawal: Mapping[int | None, pd.DataFrame] | None,
) -> dict[str, np.ndarray]:
    """Versements par placement, de la date 0 à ``end``, des tranches données."""
    paid: dict[str, np.ndarray] = {}
    for tranche in tranches:
        weights = tranche_weights(tranche, weights_by_horizon, weights_by_withdrawal)
        for pid, weight in weights.items():
            if weight <= 0:
                continue
            flows = paid.setdefault(str(pid), np.zeros(end + 1))
            flows[tranche.start_year] += tranche.amount * float(weight)
    return paid


def _add_paths(paths: np.ndarray | None, values: np.ndarray, horizon: int) -> np.ndarray:
    """Ajoute des trajectoires partielles (années 0 à k) au cumul du plan."""
    if paths is None:
        paths = np.zeros((values.shape[0], horizon + 1))
    paths[:, : values.shape[1]] += values
    return paths


def _reinvest(
    gross: pd.DataFrame,
    catalog: PlacementCatalog,
    profile: TaxProfile,
    final: PositionProjection,
    withdrawal: TrancheWithdrawal,
    weights: pd.Series,
    horizon: int,
    entry_fees: bool,
    annual_income_tax: bool,
    premiums: dict[str, np.ndarray] | None = None,
) -> np.ndarray:
    """
    Réinvestir (ou prélever) le surplus d'un retrait jusqu'à l'horizon.

    Avec ``premiums`` (enveloppe -> [scénarios, années + 1]), le montant versé
    ou prélevé dans chaque enveloppe s'y ajoute, à l'année du retrait.

    L'opération est linéaire : on projette un euro versé l'année du retrait dans
    chaque placement, puis on le multiplie par le surplus de chaque scénario. Un
    surplus négatif est prélevé sans frais d'entrée. Les livres d'enveloppe de
    ``final`` reçoivent la valeur, le prix de revient et les versements, qui
    varient alors d'un scénario à l'autre.

    Returns:
        La valeur ajoutée au capital placé, des années ``withdrawal.year`` à l'horizon.
    """
    regime = catalog.regime
    kept = {
        str(pid): float(w) for pid, w in weights.items()
        if w > 0 and not distributes_rental_income(
            regime, str(catalog.placement(str(pid))["wrapper"])
        )
    }
    total = sum(kept.values())
    if total <= 0:
        raise NotImplementedError(
            f"La répartition à {horizon - withdrawal.year} ans ne contient que de la SCPI "
            "détenue en direct : le surplus d'un retrait n'y est pas réinvesti. Ajoutez un "
            "autre placement au catalogue ou décalez le projet."
        )
    surplus = withdrawal.surplus
    gain = np.clip(surplus, 0.0, None)
    loss = np.clip(surplus, None, 0.0)
    year = withdrawal.year
    added = np.zeros((len(surplus), horizon + 1 - year))
    unit = np.zeros(horizon + 1)
    unit[year] = 1.0
    for pid, weight in kept.items():
        share = weight / total
        with_fee, without_fee = (
            project_positions(
                gross, catalog, profile, {pid: unit}, horizon, (),
                entry_fees=fees and entry_fees, annual_income_tax=annual_income_tax,
            )
            for fees in (True, False)
        )
        wrapper = str(catalog.placement(pid)["wrapper"])
        book = final.books.setdefault(wrapper, _WrapperBook(
            np.zeros(len(surplus)), np.zeros(len(surplus)), np.zeros(len(surplus))
        ))
        if premiums is not None:
            premiums.setdefault(wrapper, np.zeros((len(surplus), horizon + 1)))
            premiums[wrapper][:, year] += (gain + loss) * share
        for amount, projection in ((gain, with_fee), (loss, without_fee)):
            scaled = amount * share
            unit_book = projection.books[wrapper]
            book.value = book.value + scaled * unit_book.value
            book.basis = book.basis + scaled * unit_book.basis
            book.taxed = book.taxed + scaled * unit_book.taxed
            book.paid = np.asarray(book.paid, dtype=float) + scaled
            book.annual_income = book.annual_income or unit_book.annual_income
            if unit_book.value_by_year is not None and unit_book.basis_by_year is not None:
                book.add_years(scaled[:, None] * unit_book.value_by_year,
                               scaled[:, None] * unit_book.basis_by_year)
            added += scaled[:, None] * projection.paths[:, year:]
    return added
