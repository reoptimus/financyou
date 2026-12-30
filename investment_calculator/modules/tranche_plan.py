"""
Plan de placement par tranches, de la courbe de capital au patrimoine projeté.

Orchestration de l'ADR 0003 : la courbe de capital (épargne de chaque année,
moins les projets, :mod:`household_cash_flow`) est découpée en tranches
(:mod:`capital_tranches`), chaque durée reçoit sa répartition optimale
(:func:`placement_optimizer.optimize_by_horizon`), puis le plan est projeté
scénario par scénario (:mod:`tranche_simulation`), avec sa cascade et son
rendement interne (:mod:`tranche_metrics`).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from functools import partial
from typing import Any

import numpy as np
import pandas as pd

from investment_calculator.modules.capital_tranches import (
    Tranche,
    index_tranches,
    split_into_tranches,
    tranche_balance,
)
from investment_calculator.modules.funding_risk import (
    FundingRequirement,
    funding_floors,
    funding_targets,
)
from investment_calculator.modules.heir_returns import (
    HeirsSetup,
    HeirTaxRates,
    allowance_share,
    build_heir_returns,
    expand_constraints,
    heir_tax_rates,
    merge_beyond,
)
from investment_calculator.modules.household_cash_flow import Project, capital_curve
from investment_calculator.modules.net_returns import (
    TaxProfile,
    build_net_returns,
    without_unpriced_placements,
)
from investment_calculator.modules.placement_optimizer import (
    optimize_by_horizon,
    placement_constraints,
)
from investment_calculator.modules.placements import build_gross_placements
from investment_calculator.modules.purchasing_power import (
    PURCHASING_POWER_GAPS,
    deflate_paid_in,
    price_index,
    wealth_statistics,
)
from investment_calculator.modules.risk_floor import (
    RiskAversionFloor,
    glide_path_floors,
    plan_weights,
)
from investment_calculator.modules.risk_preferences import RetirementGlidePath
from investment_calculator.modules.tranche_allocation import (
    assemble_allocation,
    required_horizons,
)
from investment_calculator.modules.tranche_metrics import (
    internal_rates_of_return,
    merge_flows,
    tranche_waterfall,
)
from investment_calculator.modules.tranche_simulation import KNOWN_GAPS as TRANCHE_SIMULATION_GAPS
from investment_calculator.modules.tranche_simulation import (
    TranchePlanSimulation,
    plan_horizons,
    simulate_tranche_plan,
)
from investment_calculator.modules.transmission import (
    Transmission,
    transmission,
)
from investment_calculator.modules.wealth_simulation import Holding
from investment_calculator.placement_catalog import PlacementCatalog
from investment_calculator.wrapper_allocation import WeightConstraints

logger = logging.getLogger(__name__)

__all__ = ["TRANCHE_PLAN_GAPS", "plan_tranches", "report_inputs"]

# Limites du plan par tranches, affichées avec lui.
TRANCHE_PLAN_GAPS = [
    "Les plafonds de versement des enveloppes sont appliqués à chaque horizon "
    "séparément, sur le capital maximal de la courbe : une enveloppe peut "
    "dépasser son plafond une fois les tranches additionnées.",
]


def plan_tranches(
    scenarios: pd.DataFrame,
    catalog: PlacementCatalog,
    flows: Sequence[float] | np.ndarray,
    *,
    projects: Sequence[Project],
    available_savings: float,
    risk_aversion: float,
    couple: bool = False,
    max_equity: float | None = None,
    min_bond: float | None = None,
    holdings: tuple[Holding, ...] = (),
    n_batches: int | None = None,
    marginal_income_tax_rate: float | None = None,
    glide_path: RetirementGlidePath | None = None,
    risk_profile: str | None = None,
    todays_euros_inflation: float | None = None,
    heirs: HeirsSetup | None = None,
    scenario_inflows: pd.DataFrame | None = None,
    savings_draws: Sequence[float] | np.ndarray | None = None,
    settlements: pd.DataFrame | None = None,
) -> dict[str, Any]:
    """
    Plan de placement par tranches, projeté scénario par scénario (ADR 0003) :
    chaque euro est placé jusqu'à son projet, ou jusqu'à l'horizon.

    Le capital de l'année 0 est ``available_savings`` plus l'épargne de
    l'année 0 ; s'y ajoute ensuite l'épargne de chaque année (``flows``, années
    0 à l'horizon : versements du profil ou épargne libre du budget), et s'en
    retranchent les projets. Une épargne négative se retranche comme un
    projet. L'épargne existante saisie à part reste dans ses placements
    jusqu'à l'horizon.

    Avec ``glide_path`` et ``risk_profile`` (prudent, balanced, dynamic),
    l'aversion de chaque durée est relevée au plancher de la gestion pilotée du
    PER (ADR 0006, :mod:`risk_floor`) ; ``results['risk_aversion_by_horizon']``
    rend, pour chaque durée, l'aversion retenue et la part à faible risque.

    Avec ``todays_euros_inflation`` (ADR 0007, projection jusqu'au décès), la
    courbe est découpée en euros d'aujourd'hui : un retrait est financé si les
    versements le couvrent une fois l'inflation retirée, chaque tranche devant
    rendre au retrait son montant revalorisé (:func:`index_tranches`).
    ``results['capital']`` reste le cumul des versements en euros courants.

    Avec ``heirs`` (ADR 0007, avenant du 2026-12-12), les tranches gardées
    jusqu'à l'horizon sont réparties sur ce que reçoivent les enfants
    (:mod:`heir_returns`) plutôt que sur la valeur après impôt de sortie : le
    plan sans cette optimisation fixe les taux marginaux des droits, puis ces
    tranches sont réoptimisées et le plan projeté de nouveau.
    ``results['before_heirs']`` garde le plan sans l'optimisation, et
    ``results['heir_rates']`` les taux retenus.

    Avec ``scenario_inflows`` (index ``scenario_id``, colonnes ``year`` et
    ``amount`` en euros d'aujourd'hui, autant de lignes par scénario que
    voulu), chaque scénario reçoit ou paie des sommes qui lui sont propres
    (ADR 0009) : un montant positif est reçu (héritage), un montant négatif
    est payé (reste à charge d'un proche). Revalorisé par l'indice des prix du
    scénario, un montant reçu est placé de sa date à l'horizon selon la
    répartition de cette durée ; un montant payé est prélevé sur le capital
    placé de la même façon, sans frais d'entrée. La courbe de capital, commune
    à tous les scénarios, ne les voit pas : ils ne financent aucun projet et ne
    changent pas la répartition des tranches. ``results['inflows']`` et
    ``results['outflows']`` donnent, par scénario, la somme reçue et la somme
    payée en euros d'aujourd'hui (hors du plan : non comptées).

    ``savings_draws`` (années 0 à l'horizon, euros d'aujourd'hui) : épargne
    déjà placée prélevée chaque année, dans tous les scénarios, pour financer
    ce que la courbe de capital ne finance pas. Les projets correspondants
    (apports) doivent figurer dans ``projects`` : la courbe reste alors
    positive, et ces montants sont prélevés sur le capital placé comme un
    reste à charge, sans frais d'entrée, selon la répartition de la durée
    restante (et non sur les placements détenus).

    ``settlements`` (même forme que ``scenario_inflows``) : au divorce, écart de
    chaque scénario au partage médian du logement, que ``projects`` compte déjà
    (ADR 0013). Placé ou prélevé comme une somme propre au scénario, il a sa ligne
    dans la cascade et n'entre ni dans ``inflows`` ni dans ``outflows``.

    Raises:
        ValueError: projets non financés (capital négatif), épargne existante
            sur un placement écarté, profil de gestion pilotée sans référence
            (ou l'inverse), ou entrées refusées par les modules appelés.
    """
    if (glide_path is None) != (risk_profile is None):
        raise ValueError(
            "La gestion pilotée demande à la fois glide_path et risk_profile : "
            "donnez les deux, ou aucun."
        )
    values = np.asarray(flows, dtype=float)
    horizon = values.size - 1
    curve = capital_curve(
        projects, horizon, float(available_savings) + float(values[0]), values[1:].tolist()
    )
    if todays_euros_inflation is None:
        tranches = split_into_tranches(curve)
    else:
        tranches = index_tranches(
            split_into_tranches(capital_curve(
                projects, horizon, float(available_savings) + float(values[0]),
                values[1:].tolist(), todays_euros_inflation=todays_euros_inflation,
            )),
            todays_euros_inflation,
        )
    if not required_horizons(tranches):
        raise ValueError(
            "Aucun capital à placer pour au moins un an : augmentez l'épargne ou "
            "décalez les projets."
        )
    seniority: dict[str, float] = {}
    existing: dict[str, float] = {}
    for holding in holdings:
        wrapper = str(catalog.placement(holding.placement_id)["wrapper"])
        seniority[wrapper] = max(seniority.get(wrapper, 0.0), holding.years_held)
        existing[wrapper] = existing.get(wrapper, 0.0) + holding.contributions
    # Plus gros encours placé : en euros d'aujourd'hui, celui des tranches revalorisées.
    largest = (float(curve.max()) if todays_euros_inflation is None
               else float(tranche_balance(tranches, horizon).max()))
    gross, excluded = without_unpriced_placements(
        build_gross_placements(scenarios, catalog), catalog, marginal_income_tax_rate
    )
    unknown = [h.placement_id for h in holdings if h.placement_id not in gross.columns]
    if unknown:
        raise ValueError(
            f"Épargne existante sur des placements que le calcul ne peut pas projeter : "
            f"{unknown}. Saisissez le budget du foyer (tranche marginale) ou retirez "
            "cette épargne de la page Épargne."
        )
    profile = TaxProfile(
        invested_amount=largest, couple=couple, wrapper_seniority=seniority,
        marginal_income_tax_rate=marginal_income_tax_rate,
    )
    ids = list(dict.fromkeys(gross.sort_index().index.get_level_values(0)))
    index = price_index(scenarios, ids, horizon)
    family, received, paid = _scenario_inflows(scenario_inflows, ids, index, horizon)
    settled, _, _ = _scenario_inflows(settlements, ids, index, horizon)
    drawn = np.asarray(savings_draws if savings_draws is not None else [], dtype=float)
    draws = {t: -float(a) * index[:, t] for t, a in enumerate(drawn) if a > 0}
    inflows = merge_flows(family, draws, settled)
    horizons = sorted(set(plan_horizons(tranches))
                      | {horizon - year for year in inflows if year < horizon})
    net = build_net_returns(gross, catalog, profile, horizons)
    constraints = placement_constraints(
        catalog, list(gross.columns), total_contributions=largest, n_periods=horizon,
        max_equity=max_equity, min_bond=min_bond, existing_contributions=existing,
    )
    floors: dict[int, RiskAversionFloor] = {}
    if glide_path is not None and risk_profile is not None:
        floors = glide_path_floors(
            net, constraints, horizons, risk_aversion=risk_aversion,
            glide_path=glide_path, profile=risk_profile, n_batches=n_batches,
        )
        weights = pd.DataFrame({h: floors[h].weights for h in horizons})
    else:
        weights = optimize_by_horizon(
            net, constraints, horizons, risk_aversion=risk_aversion, n_batches=n_batches
        )
    funding: dict[int, FundingRequirement] = {}
    targets = funding_targets(projects, horizon)
    if targets:
        funding = funding_floors(
            gross, catalog, profile, tranches, targets, weights_by_horizon=weights,
            risk_aversion_by_horizon={
                h: floors[h].risk_aversion if h in floors else risk_aversion for h in horizons
            },
            base_risk_aversion=risk_aversion,
            weights_at=partial(plan_weights, net, constraints, n_batches),
        )
    own: dict[int | None, pd.DataFrame] | None = {
        y: f.weights for y, f in funding.items() if f.risk_aversion is not None
    } or None
    simulation = simulate_tranche_plan(
        gross, catalog, profile, tranches, weights, holdings, weights_by_withdrawal=own,
        scenario_inflows=inflows,
    )
    if simulation.scenario_ids != ids:
        raise RuntimeError("Ordre des scénarios inattendu entre GSE+ et la simulation.")
    before_heirs = None
    heir_rates = None
    if heirs is not None and any(t.withdrawal_year is None and t.duration > 0
                                 for t in tranches):
        first = _transmission_of(simulation, heirs, index)
        heir_rates = heir_tax_rates(
            heirs.rules, heirs.social,
            estate_share=float(np.median(first.gross_per_child
                                         - first.life_insurance_per_child)) / heirs.parents,
            life_insurance_share=float(np.median(first.life_insurance_per_child))
            / heirs.parents,
        )
        kept_weights = _heir_weights(
            gross, catalog, profile, tranches, constraints, heirs, heir_rates, index,
            risk_aversion=risk_aversion, n_batches=n_batches,
        )
        before_heirs = {'transmission': first,
                        'statistics': wealth_statistics(simulation.net_terminal / index[:, -1])}
        own = {**(own or {}), None: kept_weights}
        simulation = simulate_tranche_plan(
            gross, catalog, profile, tranches, weights, holdings, weights_by_withdrawal=own,
            scenario_inflows=inflows,
        )
    without_fees = build_gross_placements(scenarios, catalog, with_fees=False)[gross.columns]
    waterfall = tranche_waterfall(
        gross, without_fees, catalog, profile, tranches, weights, holdings, own,
        scenario_inflows=family, savings_draws=draws, settlements=settled,
    )
    rates = internal_rates_of_return(simulation, tranches, holdings)
    defined = rates[~np.isnan(rates)]
    allocation = assemble_allocation(tranches, weights, own)
    existing_value = float(sum(h.value for h in holdings))
    results: dict[str, Any] = {
        'horizon': horizon,
        'placement_catalog': catalog.id,
        'capital': curve.tolist(),
        'tranches': [
            {'amount': t.amount, 'start_year': t.start_year,
             'withdrawal_year': t.withdrawal_year, 'duration': t.duration}
            for t in tranches
        ],
        'weights_by_horizon': weights,
        # Vide sans gestion pilotée : λ₀ vaut alors pour toutes les durées.
        'risk_aversion_by_horizon': floors,
        # Retraits qui financent un projet exigeant (ADR 0006, enjeu), par année.
        'funding': funding,
        'amounts': allocation.amounts,
        'unplaced': allocation.unplaced,
        'statistics': simulation.statistics(),
        'value_paths': simulation.value_paths,
        'scenario_ids': simulation.scenario_ids,
        'net_terminal': simulation.net_terminal,
        # Par enveloppe, pour la transmission au décès (ADR 0007).
        'terminal_value': simulation.terminal_value,
        'premiums_by_year': simulation.premiums_by_year,
        'terminal_basis': simulation.terminal_basis,
        # Enveloppes à une date du plan, pour un décès avant l'horizon.
        'state_at': simulation.state_at,
        'before_heirs': before_heirs,
        'heir_rates': heir_rates,
        'exit_tax': simulation.exit_tax,
        'internal_rate_of_return': {
            'median': float(np.median(defined)) if defined.size else None,
            'undefined_scenarios': int(rates.size - defined.size),
        },
        'waterfall': waterfall,
        'constraints_explanation': constraints.explanation,
        # Les mêmes montants en euros d'aujourd'hui : chaque scénario divisé par
        # son propre indice des prix cumulé.
        'todays_euros': {
            'price_index': index,
            'value_paths': simulation.value_paths / index,
            'net_terminal': simulation.net_terminal / index[:, -1],
            'statistics': wealth_statistics(simulation.net_terminal / index[:, -1]),
            'paid_in': deflate_paid_in(existing_value + curve, index),
            'median_inflation': float(np.median(index[:, -1] ** (1.0 / horizon) - 1.0)),
        },
        'known_gaps': [*catalog.known_gaps, *TRANCHE_PLAN_GAPS, *TRANCHE_SIMULATION_GAPS,
                       *PURCHASING_POWER_GAPS],
        'excluded_placements': excluded,
        'inflows': received,
        'outflows': paid,
        # Années où une somme propre à chaque scénario arrive ou part (ADR 0009).
        'inflow_years': sorted(family),
        'savings_draws': np.asarray(savings_draws if savings_draws is not None else [],
                                    dtype=float),
        # Entrées de l'optimisation, pour tracer la frontière de chaque durée.
        'net_returns': net,
        'weight_constraints': constraints,
    }
    if holdings:
        results['existing_holdings'] = [
            {'placement': h.placement_id, 'value': h.value,
             'contributions': h.contributions, 'years_held': h.years_held}
            for h in holdings
        ]
    return results


def report_inputs(plan: dict[str, Any]) -> dict[str, Any]:
    """
    Résultats d'un plan par tranches sous la forme que lit
    :class:`~investment_calculator.modules.reporting.ReportGenerator`
    (``optimization_results``).

    La répartition rendue est celle des euros placés l'année 0, toutes
    tranches confondues : le plan a une répartition par durée, pas une seule.
    Rendement attendu, volatilité et ratio de Sharpe d'une répartition unique
    n'existent pas ici et ne sont pas rendus.

    Args:
        plan: sortie de :func:`plan_tranches`.
    """
    horizon = int(plan['horizon'])
    years = [str(t) for t in range(horizon + 1)]
    wealth_paths = pd.DataFrame(plan['value_paths'], columns=years)
    wealth_paths.insert(0, 'scenario_id', plan['scenario_ids'])
    first_year = plan['amounts'].iloc[0]
    total = float(first_year.sum())
    weights = (
        {str(p): float(v) / total for p, v in first_year.items() if v > 1e-6 * total}
        if total > 0 else {}
    )
    return {
        'optimal_portfolio': {
            'weights': weights,
            'weights_label': "Répartition des euros placés l'année 0, toutes tranches confondues",
            'horizon': horizon,
            'placement_catalog': plan['placement_catalog'],
        },
        'simulation_results': {
            'wealth_paths': wealth_paths,
            'wealth_paths_label': "avant impôt de sortie, projets payés",
            'terminal_wealth': pd.DataFrame(
                {'scenario_id': plan['scenario_ids'], 'wealth': plan['net_terminal']}
            ),
            'statistics': plan['statistics'],
        },
        'wealth_waterfall': plan['waterfall'],
        'constraints_explanation': plan['constraints_explanation'],
        'known_gaps': plan['known_gaps'],
    }


def _transmission_of(
    simulation: TranchePlanSimulation, heirs: HeirsSetup, index: np.ndarray,
) -> Transmission:
    """Ce que reçoivent les enfants avec le plan simulé (:func:`transmission.transmission`)."""
    return transmission(
        terminal_value=simulation.terminal_value, exit_tax=simulation.exit_tax,
        net_terminal=simulation.net_terminal, premiums_by_year=simulation.premiums_by_year,
        terminal_basis=simulation.terminal_basis, existing_premiums=heirs.existing_premiums,
        price_index=index[:, -1], age=heirs.age, children=heirs.children,
        rules=heirs.rules, parents=heirs.parents, social=heirs.social,
        real_estate=heirs.real_estate_values(simulation.scenario_ids),
    )


def _heir_weights(
    gross: pd.DataFrame,
    catalog: PlacementCatalog,
    profile: TaxProfile,
    tranches: Sequence[Tranche],
    constraints: WeightConstraints,
    heirs: HeirsSetup,
    rates: HeirTaxRates,
    index: np.ndarray,
    *,
    risk_aversion: float,
    n_batches: int | None,
) -> pd.DataFrame:
    """Répartition, par durée, des tranches gardées jusqu'à l'horizon, sur le reçu des enfants."""
    horizon = tranches[0].horizon
    kept = [t for t in tranches if t.withdrawal_year is None and t.duration > 0]
    durations = sorted({t.duration for t in kept})
    limit_year = heirs.rules.life_insurance_age_limit - heirs.age
    late = {d for d in durations if horizon - d >= limit_year}
    net = build_heir_returns(gross, catalog, profile, durations, rates,
                             first_late_horizon=max(late) if late else None)
    amounts: dict[int, float] = {}
    for tranche in kept:
        amounts[tranche.duration] = amounts.get(tranche.duration, 0.0) + tranche.amount
    growth = {d: float(np.median(index[:, horizon] / index[:, horizon - d])) for d in durations}
    capacity = heirs.rules.before_limit_allowance * heirs.children * heirs.parents
    share = allowance_share(net, amounts, growth, capacity, late_horizons=late)
    weights = optimize_by_horizon(
        net, expand_constraints(constraints, net.placement_ids, share), durations,
        risk_aversion=risk_aversion, n_batches=n_batches,
    )
    return merge_beyond(weights, list(gross.columns))


def _scenario_inflows(
    table: pd.DataFrame | None, ids: Sequence[str], index: np.ndarray, horizon: int,
) -> tuple[dict[int, np.ndarray], np.ndarray, np.ndarray]:
    """
    Sommes propres à chaque scénario, par année, en euros courants (positives
    reçues, négatives payées) ; et, par scénario, le total reçu et le total
    payé en euros d'aujourd'hui (hors du plan : non comptés).

    Raises:
        ValueError: colonnes manquantes, ou scénario du tableau absent du plan.
    """
    received = np.zeros(len(ids))
    paid = np.zeros(len(ids))
    if table is None or table.empty:
        return {}, received, paid
    missing_columns = {"year", "amount"} - set(table.columns)
    unknown = sorted(set(table.index) - set(ids))
    if missing_columns or unknown:
        raise ValueError(
            f"Sommes par scénario incomplètes (colonnes manquantes {sorted(missing_columns)}, "
            f"{len(unknown)} scénario(s) inconnu(s) du plan) : donnez une année et un "
            "montant par ligne, pour des scénarios générés comme ceux du plan."
        )
    years = table["year"].to_numpy(dtype=int)
    inside = (years >= 0) & (years <= horizon)
    rows = table[inside]
    grid = (rows.rename_axis("scenario_id").reset_index()
            .pivot_table(index="scenario_id", columns="year", values="amount", aggfunc="sum")
            .reindex(list(ids)).fillna(0.0))
    by_year: dict[int, np.ndarray] = {}
    for year in grid.columns:
        amounts = grid[year].to_numpy(dtype=float)
        if not amounts.any():
            continue
        received += np.clip(amounts, 0.0, None)
        paid += np.clip(-amounts, 0.0, None)
        by_year[int(year)] = amounts * index[:, int(year)]
    return by_year, received, paid
