"""
Indépendance financière d'un foyer, à partir de sa saisie (ADR 0012).

Sans Streamlit, comme ``pipeline.py`` : l'écran (``independence_page.py``) ne fait
que rassembler les choix et afficher. Les scénarios, la répartition optimale et le
budget viennent des mêmes modules que la projection ; seul le calcul des retraits
est propre à la question (:mod:`financial_independence`).
"""

from __future__ import annotations

import copy
import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np
import pandas as pd

from investment_calculator.market_assumptions import load_market_assumptions
from investment_calculator.modules import scenario_generator, user_profile
from investment_calculator.modules.financial_independence import (
    KNOWN_GAPS,
    Decumulation,
    DecumulationMarket,
    budget_draws,
    earliest_year,
    pension_share,
    prepare_market,
    required_amount,
    simulate_decumulation,
    yearly_weights,
)
from investment_calculator.modules.household_budget import KNOWN_GAPS as BUDGET_GAPS
from investment_calculator.modules.household_cash_flow import Project, project_flows
from investment_calculator.modules.net_returns import (
    TaxProfile,
    build_net_returns,
    without_unpriced_placements,
)
from investment_calculator.modules.placement_optimizer import (
    optimize_by_horizon,
    placement_constraints,
)
from investment_calculator.modules.placement_plan import profile_holdings
from investment_calculator.modules.placements import build_gross_placements
from investment_calculator.modules.purchasing_power import price_index
from investment_calculator.modules.risk_floor import glide_path_floors
from investment_calculator.modules.risk_preferences import load_glide_path
from investment_calculator.modules.wealth_simulation import Holding
from investment_calculator.placement_catalog import PlacementCatalog, load_placement_catalog
from web_ui.pipeline import (
    APP_YIELD_CURVE_ID,
    USE_STOCHASTIC_GSE,
    budget_marginal_rate,
    build_budget,
    build_profile_config,
    care_home_costs,
    resampling_batches,
)

logger = logging.getLogger(__name__)

#: Part des scénarios où le capital doit tenir. Les niveaux de l'enjeu d'un projet
#: (ADR 0006), sans le plus bas : une chance sur deux de manquer d'argent n'est pas
#: une indépendance.
LEVELS: dict[float, str] = {0.95: "19 fois sur 20", 0.90: "9 fois sur 10",
                            0.80: "8 fois sur 10"}
DEFAULT_LEVEL = 0.95

#: Durées dont la répartition est optimisée ; entre deux, elle est interpolée.
WEIGHT_DURATIONS = (1, 2, 3, 5, 8, 12, 17, 23, 30, 40, 50, 65, 80)

MONTHLY_STEP = 10.0
CAPITAL_STEP = 1_000.0
MAX_CAPITAL = 20_000_000.0

PENSION_GAPS = [
    "Pension d'une carrière raccourcie : réduite au prorata des années travaillées et "
    "calculée sur le dernier salaire réel. La décote pour trimestres manquants et la règle "
    "des 25 meilleures années ne sont pas calculées : la pension réelle peut être plus "
    "basse. Demandez une estimation sur info-retraite.fr, ou regardez le résultat sans "
    "pension.",
]
SCREEN_GAPS = [
    "Résidence principale et placements non liquides (SCPI en direct) : jamais vendus pour "
    "vivre. Un héritage attendu ou la vue d'un proche ne sont pas comptés.",
    "Dépenses constantes en euros d'aujourd'hui, même si le Budget les fait suivre les "
    "revenus ou le patrimoine : sans salaire, cette règle les ferait tomber.",
]


@dataclass(frozen=True)
class IndependencePlan:
    """Tout ce qui ne dépend ni de l'année d'arrêt ni des efforts envisagés."""

    age: int
    horizon: int
    last_stop: int
    market: DecumulationMarket = field(repr=False)
    weights_by_horizon: pd.DataFrame = field(repr=False)
    holdings: tuple[Holding, ...]
    budget: Mapping[str, Any] = field(repr=False)
    projects: tuple[Project, ...]
    catalog: PlacementCatalog = field(repr=False)
    available_savings: float
    inflation: float
    years_worked: tuple[float | None, ...]
    cache: dict[int, tuple[np.ndarray, np.ndarray, pd.DataFrame]] = field(
        repr=False, default_factory=dict)

    @property
    def end_age(self) -> int:
        """Âge jusqu'auquel le capital doit tenir."""
        return self.age + self.horizon


def stopped_budget(
    budget: Mapping[str, Any], stop_year: int, years_worked: Sequence[float | None],
) -> dict[str, Any]:
    """
    Copie du budget où chaque adulte encore en activité cesse de travailler à
    l'année ``stop_year``. Son salaire s'arrête ; sa pension arrive à la date
    saisie au Budget, réduite par :func:`pension_share`. Sans date de retraite, ou
    sans nombre d'années travaillées (``None``), aucune pension n'est comptée, quelle
    que soit l'année d'arrêt ; un adulte déjà à la retraite garde la sienne.
    """
    changed = copy.deepcopy(dict(budget))
    changed['expenses_follow_income'] = False
    changed['expenses_follow_wealth'] = False
    changes = list(changed.get('work_changes') or [])
    for k, earner in enumerate(changed['earners']):
        retire = earner.get('retirement_year')
        worked = years_worked[k]
        if retire is not None and int(retire) == 0:
            continue  # Déjà à la retraite aujourd'hui.
        if retire is None or worked is None:
            end = stop_year if retire is None else min(stop_year, int(retire))
            earner['retirement_year'], earner['replacement_rate'] = end, 0.0
            continue
        if int(retire) <= stop_year:
            continue  # Retraite avant l'arrêt étudié : carrière complète.
        earner['replacement_rate'] = float(earner['replacement_rate']) * pension_share(
            years_worked=worked, stop_year=stop_year, pension_year=int(retire),
            annual_growth=float(earner['annual_growth']))
        changes.append({'name': "Indépendance financière", 'earner': k,
                        'start_year': stop_year, 'years': int(retire) - stop_year,
                        'worked_share': 0.0})
    changed['work_changes'] = changes
    return changed


def last_stop_year(form: Mapping[str, Any], budget: Mapping[str, Any]) -> int:
    """Dernier départ étudié : la retraite du dernier adulte, ou celle du Profil."""
    years = [int(form['retirement_age']) - int(form['age'])]
    years += [int(e['retirement_year']) for e in budget['earners']
              if e.get('retirement_year') is not None]
    return max(years)


def prepare_independence(
    form: Mapping[str, Any], budget: Mapping[str, Any], *, holdings: Sequence[Mapping[str, Any]],
    projects: Sequence[Project], available_savings: float | None, end_age: int,
    years_worked: Sequence[float | None], num_scenarios: int, catalog_id: str,
    risk_aversion: float, retirement_profile: str | None = None,
) -> IndependencePlan:
    """
    Scénarios, répartition optimale et impôts du foyer jusqu'à ``end_age``.

    Args:
        form, budget, holdings, projects, available_savings: la saisie, comme
            pour :func:`pipeline.run_projection`.
        end_age: âge jusqu'auquel le capital doit tenir.
        years_worked: années déjà travaillées par chaque adulte ; ``None`` pour
            ne compter aucune pension.

    Raises:
        ValueError: âge de fin trop proche, dépenses non saisies, nombre
            d'adultes différent.
    """
    if budget.get('current_expenses') is None:
        raise ValueError("Dépenses courantes absentes : saisissez-les à la page Budget, "
                         "c'est d'elles que dépend l'indépendance.")
    if budget.get('divorce'):
        raise ValueError("Divorce saisi : cette page ne sait pas encore séparer les deux "
                         "foyers, et donnerait les chiffres du couple. Retirez le divorce de la "
                         "saisie pour la calculer.")
    if len(years_worked) != len(budget['earners']):
        raise ValueError(f"{len(years_worked)} carrière(s) pour {len(budget['earners'])} "
                         "adulte(s) : donnez une valeur par adulte, ou aucune pension.")
    if projects and available_savings is None:
        raise ValueError("Projets saisis sans épargne disponible : indiquez à la page Projets "
                         "l'épargne déjà disponible pour les financer (0 si aucune).")
    age = int(form['age'])
    horizon = int(end_age) - age
    last_stop = last_stop_year(form, budget)
    if horizon <= last_stop:
        raise ValueError(
            f"Capital à tenir jusqu'à {end_age} ans, dernier départ étudié à "
            f"{age + last_stop} ans : choisissez un âge de fin plus tardif."
        )
    income = sum(float(e['taxable_income']) for e in budget['earners'])
    config = build_profile_config({**form, 'death_age': int(end_age), 'death_age_random': False,
                                   'annual_income': income, 'holdings': holdings})
    profile = user_profile.UserProfileManager().process(config)['validated_profile']
    held = profile_holdings(profile)
    scenarios = scenario_generator.ScenarioGenerator(random_seed=42).generate({
        'num_scenarios': num_scenarios, 'time_horizon': horizon, 'timestep': 1.0,
        'use_stochastic': USE_STOCHASTIC_GSE, 'currency': 'EUR',
        'yield_curve_id': APP_YIELD_CURVE_ID if USE_STOCHASTIC_GSE else None,
    })['scenarios']
    catalog = load_placement_catalog(catalog_id)
    marginal = budget_marginal_rate(budget, catalog=catalog)
    gross, _ = without_unpriced_placements(
        build_gross_placements(scenarios, catalog), catalog, marginal)
    ids = list(dict.fromkeys(gross.sort_index().index.get_level_values(0)))
    index = price_index(scenarios, ids, horizon)
    inflation = load_market_assumptions().inflation_mean
    indexed = tuple(replace(p, inflation=inflation) for p in projects)
    seniority: dict[str, float] = {}
    existing: dict[str, float] = {}
    for holding in held:
        wrapper = str(catalog.placement(holding.placement_id)['wrapper'])
        seniority[wrapper] = max(seniority.get(wrapper, 0.0), holding.years_held)
        existing[wrapper] = existing.get(wrapper, 0.0) + holding.contributions
    # Versements d'une vie de travail complète : ils fixent plafonds et seuils.
    working = build_budget(
        stopped_budget(budget, last_stop, years_worked), catalog=catalog, horizon=horizon,
        inflation=inflation, care_home_costs=care_home_costs(indexed, horizon))
    saved = np.clip(working['free_savings'].to_numpy(dtype=float)[:last_stop + 1], 0.0, None)
    invested = float(available_savings or 0.0) + float(saved.sum())
    if invested <= 0 and not held:
        raise ValueError(
            "Aucune épargne : vos revenus ne dépassent jamais vos dépenses et aucun capital "
            "n'est saisi. Revoyez le Budget ou ajoutez vos placements à la page Épargne."
        )
    invested = max(invested, 1.0)
    tax_profile = TaxProfile(
        invested_amount=invested, couple=bool(form.get('couple')), wrapper_seniority=seniority,
        marginal_income_tax_rate=marginal,
    )
    durations = sorted({d for d in WEIGHT_DURATIONS if d < horizon} | {horizon})
    net = build_net_returns(gross, catalog, tax_profile, durations)
    limits = profile['constraints']
    constraints = placement_constraints(
        catalog, list(gross.columns), total_contributions=invested, n_periods=horizon,
        max_equity=limits['max_equity_allocation'], min_bond=limits['min_bond_allocation'],
        existing_contributions=existing,
    )
    batches = resampling_batches(num_scenarios)
    if retirement_profile:
        floors = glide_path_floors(
            net, constraints, durations, risk_aversion=risk_aversion,
            glide_path=load_glide_path(), profile=retirement_profile, n_batches=batches)
        weights = pd.DataFrame({d: floors[d].weights for d in durations})
    else:
        weights = optimize_by_horizon(net, constraints, durations, risk_aversion=risk_aversion,
                                      n_batches=batches)
    return IndependencePlan(
        age=age, horizon=horizon, last_stop=last_stop,
        market=prepare_market(gross, catalog, tax_profile, index), weights_by_horizon=weights,
        holdings=tuple(held), budget=copy.deepcopy(dict(budget)), projects=indexed,
        catalog=catalog, available_savings=float(available_savings or 0.0),
        inflation=inflation, years_worked=tuple(years_worked),
    )


def _draws(plan: IndependencePlan, stop_year: int) -> tuple[np.ndarray, np.ndarray, pd.DataFrame]:
    """Flux du foyer qui s'arrête à ``stop_year`` ; gardés, ils servent à chaque effort."""
    if stop_year not in plan.cache:
        table = build_budget(
            stopped_budget(plan.budget, stop_year, plan.years_worked), catalog=plan.catalog,
            horizon=plan.horizon, inflation=plan.inflation,
            care_home_costs=care_home_costs(plan.projects, plan.horizon))
        costs = [(np.asarray(project_flows(p, plan.horizon), dtype=float),
                  p.fixed_annual_payment) for p in plan.projects]
        plan.cache[stop_year] = (*budget_draws(
            table, costs, inflation=plan.inflation, price_index=plan.market.price_index,
            available_savings=plan.available_savings), table)
    return plan.cache[stop_year]


def simulate_stop(
    plan: IndependencePlan, stop_year: int, *, less_before: float = 0.0, less_after: float = 0.0,
    capital: float | None = None,
) -> Decumulation:
    """
    Vie du capital si le foyer cesse de travailler dans ``stop_year`` ans.

    ``less_before`` et ``less_after`` : dépenses en moins, par an et en euros
    d'aujourd'hui, avant et après l'arrêt. ``capital`` : capital de l'année de
    l'arrêt, imposé, en euros d'aujourd'hui.
    """
    flows, real, _ = _draws(plan, stop_year)
    effort = np.where(np.arange(plan.horizon + 1) < stop_year, less_before, less_after)
    weights = yearly_weights(plan.weights_by_horizon, real + effort, plan.market.placement_ids)
    return simulate_decumulation(
        plan.market, flows + effort * plan.market.price_index, weights, plan.holdings,
        capital_at=None if capital is None else (stop_year, capital))


def success_by_year(plan: IndependencePlan) -> list[float]:
    """Part des scénarios où le capital tient, pour chaque année d'arrêt."""
    return [simulate_stop(plan, s).success for s in range(plan.last_stop + 1)]


@dataclass(frozen=True)
class Conditions:
    """
    Ce qu'il faut pour être indépendant à un âge donné, un effort à la fois.

    Montants en euros d'aujourd'hui ; ``None`` : hors d'atteinte par ce seul
    moyen. ``yearly_draw`` est ce que le capital paie la première année sans
    salaire (0 si les autres revenus suffisent).
    """

    stop_year: int
    success: float
    median_capital: float
    required_capital: float | None
    yearly_draw: float
    less_before: float | None  # dépenser moins jusqu'à l'arrêt, par mois
    less_after: float | None  # dépenser moins après l'arrêt, par mois
    less_always: float | None  # dépenser moins dès aujourd'hui et ensuite, par mois


def conditions(plan: IndependencePlan, stop_year: int, level: float) -> Conditions:
    """
    Conditions d'une indépendance à ``stop_year`` avec la probabilité ``level``.

    Une baisse de dépenses ne peut pas dépasser les dépenses courantes du Budget.
    """
    _, real, _ = _draws(plan, stop_year)
    base = simulate_stop(plan, stop_year)
    most = float(plan.budget['current_expenses']) / 12

    def monthly(before: bool, after: bool) -> float | None:
        return required_amount(
            lambda m: simulate_stop(plan, stop_year, less_before=12 * m * before,
                                    less_after=12 * m * after).success,
            level=level, maximum=most, step=MONTHLY_STEP)

    # L'année 0, l'épargne disponible n'est pas encore placée : elle s'ajoute au capital.
    cash = plan.available_savings if stop_year == 0 else 0.0
    required = required_amount(
        lambda k: simulate_stop(plan, stop_year, capital=k).success,
        level=level, maximum=MAX_CAPITAL, step=CAPITAL_STEP)
    return Conditions(
        stop_year=stop_year, success=base.success,
        median_capital=float(np.median(base.capital_before[:, stop_year])) + cash,
        required_capital=None if required is None else required + cash,
        yearly_draw=max(cash - float(real[stop_year]), 0.0),
        less_before=monthly(True, False) if stop_year else None,
        less_after=monthly(False, True), less_always=monthly(True, True),
    )


def independence_gaps(plan: IndependencePlan) -> list[str]:
    """Limites à afficher avec le résultat."""
    counted = any(w is not None for w in plan.years_worked)
    return [*(PENSION_GAPS if counted else []), *SCREEN_GAPS, *KNOWN_GAPS, *BUDGET_GAPS]


def earliest_age(plan: IndependencePlan, success: Sequence[float], level: float) -> int | None:
    """Premier âge d'arrêt où le capital tient avec la probabilité ``level``."""
    year = earliest_year(success, level)
    return None if year is None else plan.age + year


def draw_multiple(capital: float, yearly_draw: float) -> float | None:
    """Capital en années de dépenses à couvrir ; ``None`` si rien n'est à couvrir."""
    return capital / yearly_draw if yearly_draw > 0 and math.isfinite(capital) else None
