"""
Indicateurs d'un plan par tranches : cascade du patrimoine et rendement interne.

Ils remplacent, pour la projection par tranches (ADR 0003), la cascade de
:func:`wealth_simulation.wealth_waterfall` et le rendement annualisé d'une
allocation unique, qui supposent une seule répartition et aucun retrait.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.optimize import brentq

from investment_calculator.modules.capital_tranches import Tranche
from investment_calculator.modules.net_returns import TaxProfile
from investment_calculator.modules.tranche_simulation import (
    TranchePlanSimulation,
    simulate_tranche_plan,
)
from investment_calculator.modules.wealth_simulation import Holding
from investment_calculator.placement_catalog import PlacementCatalog

logger = logging.getLogger(__name__)

__all__ = ["TrancheWaterfall", "internal_rates_of_return", "tranche_waterfall"]


@dataclass(frozen=True)
class TrancheWaterfall:
    """
    Du capital de départ au patrimoine net d'un plan par tranches, en moyenne
    sur les scénarios, en euros.

    Les étapes s'additionnent exactement :
    ``existing_savings + contributions + inflows - outflows + settlements
    - savings_drawn - projects + market_gains - fees
    - income_tax - exit_tax == net_wealth``. Chaque coût est l'écart entre deux
    projections des mêmes scénarios, l'une avec ce coût et l'autre sans ; il
    compte donc aussi ce que l'argent prélevé aurait rapporté jusqu'à l'horizon.
    L'impôt de sortie comprend celui des retraits avant l'horizon.
    """

    existing_savings: float
    contributions: float  # euros versés dans le plan
    projects: float  # euros retirés pour les projets et les dépenses du foyer
    market_gains: float
    fees: float
    income_tax: float
    exit_tax: float
    net_wealth: float
    inflows: float = 0.0  # sommes reçues propres à chaque scénario (héritage), en moyenne
    outflows: float = 0.0  # sommes payées propres à chaque scénario (reste à charge d'un proche)
    # Épargne déjà placée prélevée pour financer la courbe de capital : elle revient
    # dans les versements, d'où une ligne négative qui la compense.
    savings_drawn: float = 0.0
    # Partage d'un logement au divorce : écart moyen au montant médian, que la courbe
    # de capital compte déjà (ADR 0013). Positif ou négatif.
    settlements: float = 0.0

    def as_steps(self) -> list[tuple[str, float]]:
        """Étapes de la cascade, sorties en négatif, pour un graphique."""
        return [
            ("Épargne existante", self.existing_savings),
            ("Versements", self.contributions),
            *([("Héritage reçu", self.inflows)] if self.inflows else []),
            *([("Reste à charge d'un proche payé", -self.outflows)] if self.outflows else []),
            *([("Partage du logement, écart à la médiane", self.settlements)]
              if self.settlements else []),
            *([("Épargne déjà placée réutilisée", -self.savings_drawn)]
              if self.savings_drawn else []),
            ("Projets payés", -self.projects),
            ("Gains des marchés", self.market_gains),
            ("Frais", -self.fees),
            ("Impôt annuel", -self.income_tax),
            ("Impôt de sortie", -self.exit_tax),
        ]


def tranche_waterfall(
    gross: pd.DataFrame,
    gross_without_fees: pd.DataFrame,
    catalog: PlacementCatalog,
    profile: TaxProfile,
    tranches: Sequence[Tranche],
    weights_by_horizon: pd.DataFrame,
    holdings: tuple[Holding, ...] = (),
    weights_by_withdrawal: Mapping[int | None, pd.DataFrame] | None = None,
    scenario_inflows: Mapping[int, np.ndarray] | None = None,
    savings_draws: Mapping[int, np.ndarray] | None = None,
    settlements: Mapping[int, np.ndarray] | None = None,
) -> TrancheWaterfall:
    """
    Décomposer le patrimoine net d'un plan par tranches.

    Quatre projections des mêmes scénarios, du plus brut au plus net : sans
    frais ni impôt (``gross_without_fees``), avec les frais, avec l'impôt
    annuel, puis la projection réelle avec l'impôt de sortie.

    Args:
        gross: GSE+ (:func:`~investment_calculator.modules.placements.build_gross_placements`).
        gross_without_fees: le même GSE+, construit avec ``with_fees=False``.
        catalog, profile, tranches, weights_by_horizon, holdings,
        weights_by_withdrawal, scenario_inflows: comme
            :func:`tranche_simulation.simulate_tranche_plan`.
        savings_draws: année -> euros courants (négatifs) prélevés sur
            l'épargne déjà placée pour financer la courbe de capital ; simulés
            avec ``scenario_inflows``, comptés à part dans la cascade.
        settlements: année -> écarts du partage d'un logement (ADR 0013), en euros
            courants, simulés de même et comptés sur leur propre ligne.
    """
    args = (catalog, profile, tranches, weights_by_horizon, holdings)
    own = weights_by_withdrawal
    extra = merge_flows(scenario_inflows, savings_draws, settlements)
    raw = simulate_tranche_plan(
        gross_without_fees, *args, weights_by_withdrawal=own, entry_fees=False,
        annual_income_tax=False, exit_tax=False, scenario_inflows=extra,
    )
    with_fees = simulate_tranche_plan(
        gross, *args, weights_by_withdrawal=own, annual_income_tax=False, exit_tax=False,
        scenario_inflows=extra,
    )
    pre_exit = simulate_tranche_plan(gross, *args, weights_by_withdrawal=own, exit_tax=False,
                                     scenario_inflows=extra)
    actual = simulate_tranche_plan(gross, *args, weights_by_withdrawal=own,
                                   scenario_inflows=extra)
    family = scenario_inflows or {}
    inflows = float(sum(np.mean(np.clip(a, 0.0, None)) for a in family.values()))
    outflows = float(sum(np.mean(np.clip(-a, 0.0, None)) for a in family.values()))
    drawn = float(sum(np.mean(-a) for a in (savings_draws or {}).values()))
    settled = float(sum(np.mean(a) for a in (settlements or {}).values()))
    existing = float(sum(h.value for h in holdings))
    projects = float(sum(w.amount for w in actual.withdrawals))
    raw_net = float(raw.net_terminal.mean())
    fee_net = float(with_fees.net_terminal.mean())
    pre_exit_net = float(pre_exit.net_terminal.mean())
    net = float(actual.net_terminal.mean())
    return TrancheWaterfall(
        existing_savings=existing,
        contributions=actual.contributions,
        projects=projects,
        market_gains=(raw_net - existing - actual.contributions - inflows + outflows
                      - settled + drawn + projects),
        fees=raw_net - fee_net,
        income_tax=fee_net - pre_exit_net,
        exit_tax=pre_exit_net - net,
        net_wealth=net,
        inflows=inflows,
        outflows=outflows,
        savings_drawn=drawn,
        settlements=settled,
    )


def internal_rates_of_return(
    simulation: TranchePlanSimulation,
    tranches: Sequence[Tranche],
    holdings: tuple[Holding, ...] = (),
) -> np.ndarray:
    """
    Taux de rendement interne du plan, par scénario.

    Flux du foyer : chaque tranche et l'épargne existante sont versées (sorties),
    chaque retrait rend son montant (le projet payé), et le patrimoine net est
    récupéré à l'horizon. Le surplus d'un retrait, réinvesti, n'est pas un flux.

    Returns:
        Un taux annuel par scénario, ``nan`` quand l'équation n'a pas de racine
        entre −99 % et +100 % par an (patrimoine nul, par exemple).
    """
    horizon = tranches[0].horizon
    flows = np.zeros(horizon + 1)
    for tranche in tranches:
        flows[tranche.start_year] -= tranche.amount
    flows[0] -= sum(h.value for h in holdings)
    for withdrawal in simulation.withdrawals:
        flows[withdrawal.year] += withdrawal.amount
    years = np.arange(horizon + 1)
    rates = np.full(len(simulation.net_terminal), np.nan)
    for k, terminal in enumerate(simulation.net_terminal):
        cash = flows.copy()
        for year, amounts in simulation.inflows.items():
            # Un héritage reçu est un versement de plus dans ce scénario, un reste
            # à charge payé un retrait (ADR 0009).
            cash[year] -= amounts[k]
        cash[horizon] += terminal

        def npv(rate: float, cash: np.ndarray = cash) -> float:
            return float((cash / (1.0 + rate) ** years).sum())

        low, high = -0.99, 1.0
        if npv(low) * npv(high) > 0:
            continue
        rates[k] = brentq(npv, low, high, xtol=1e-10)
    missing = int(np.isnan(rates).sum())
    if missing:
        logger.warning("Rendement interne non défini pour %d scénario(s).", missing)
    return rates



def merge_flows(*parts: Mapping[int, np.ndarray] | None) -> dict[int, np.ndarray]:
    """Additionner, année par année, des sommes propres à chaque scénario."""
    merged: dict[int, np.ndarray] = {}
    for part in parts:
        for year, amounts in (part or {}).items():
            merged[year] = merged.get(year, 0.0) + np.asarray(amounts, dtype=float)
    return merged
