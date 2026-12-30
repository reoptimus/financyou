"""
Calcul lancé par l'interface : GSE → GSE+ → GSE++ → Markowitz par placement.

Séparé de ``app_enhanced.py`` pour être testé sans Streamlit. L'interface ne
fait que rassembler les choix de l'utilisateur et afficher le résultat.

Quand le foyer saisit des projets, le calcul y ajoute un plan par tranches
(portage du R, étapes 1 à 4) : courbe de capital, découpage en tranches,
allocation optimale à l'horizon de chaque tranche, puis assemblage en euros.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date
from typing import Any

import numpy as np
import pandas as pd

from investment_calculator.macro_scenarios import MacroScenario
from investment_calculator.market_assumptions import load_market_assumptions
from investment_calculator.modules import scenario_generator, user_profile
from investment_calculator.modules.benchmark_consumption import wealth_propensity_by_rank
from investment_calculator.modules.capital_tranches import Tranche, split_into_tranches
from investment_calculator.modules.consumption_units import (
    household_units,
    load_consumption_scale,
)
from investment_calculator.modules.divorce import (
    DIVORCE_GAPS,
    Divorce,
    DivorceRules,
    budget_after_divorce,
    buyout_loan,
    home_settlement,
    load_divorce_rules,
    parse_divorce,
)
from investment_calculator.modules.estate_tax import (
    load_death_social_contributions,
    load_inheritance_rules,
)
from investment_calculator.modules.family_view import FamilyView, uncovered_by_year
from investment_calculator.modules.funding_risk import FundingRequirement
from investment_calculator.modules.heir_returns import HeirsSetup
from investment_calculator.modules.household_budget import KNOWN_GAPS as BUDGET_GAPS
from investment_calculator.modules.household_budget import (
    WEALTH_DRIVEN_GAPS,
    Earner,
    FutureChild,
    WealthDrivenExpenses,
    WorkChange,
    household_budget,
)
from investment_calculator.modules.household_cash_flow import (
    Project,
    capital_curve,
    project_flows,
)
from investment_calculator.modules.household_loans import Loan, debt_ratio, loan_schedule
from investment_calculator.modules.household_tax import (
    household_shares,
    load_care_home_reduction,
    marginal_rate,
)
from investment_calculator.modules.longevity import (
    RANDOM_GAPS,
    death_age_window,
    draw_death_ages,
)
from investment_calculator.modules.placement_plan import profile_holdings
from investment_calculator.modules.purchasing_power import price_index
from investment_calculator.modules.rental_property import KNOWN_GAPS as RENTAL_GAPS
from investment_calculator.modules.rental_property import (
    RentalProperty,
    in_current_euros,
    leased_property_values,
    property_flows,
    property_values,
)
from investment_calculator.modules.risk_preferences import load_glide_path
from investment_calculator.modules.tranche_plan import plan_tranches
from investment_calculator.modules.transmission import transmission, transmission_at_death_years
from investment_calculator.modules.wealth_simulation import Holding, contribution_flows
from investment_calculator.placement_catalog import PlacementCatalog, load_placement_catalog

logger = logging.getLogger(__name__)


# Enjeu d'un projet (ADR 0006) : part des scénarios dans lesquels l'argent
# retiré pour lui doit suffire. Niveaux proposés dans l'ADR et retenus par
# l'utilisateur le 2026-12-09.
FUNDING_LEVELS: dict[str, tuple[str, float]] = {
    'essential': ("Indispensable", 0.95),
    'important': ("Important", 0.80),
    'optional': ("Souhaitable", 0.50),
}


def funding_probability(priority: str | None) -> float | None:
    """
    Probabilité de financement exigée pour un enjeu, ``None`` sans exigence.

    Raises:
        ValueError: enjeu inconnu.
    """
    if priority is None:
        return None
    if priority not in FUNDING_LEVELS:
        raise ValueError(
            f"Enjeu « {priority} » inconnu : choisissez parmi {list(FUNDING_LEVELS)}, ou aucun."
        )
    return FUNDING_LEVELS[priority][1]


def build_projects(rows: Sequence[Mapping[str, Any]]) -> list[Project]:
    """
    Projets du foyer à partir des lignes saisies.

    Chaque ligne porte ``name``, ``start_year`` (années à partir d'aujourd'hui),
    ``initial_payment``, ``annual_payment``, ``duration_years`` et ``resale``,
    le montant récupéré en fin de projet (revente), positif. La revente
    s'ajoute au dernier versement.

    ``funding_priority`` (facultatif, une clé de :data:`FUNDING_LEVELS`) fixe la
    part des scénarios dans lesquels le projet doit être financé (ADR 0006).

    Les montants sont en euros d'aujourd'hui (ADR 0005). Les annuités d'un
    projet à crédit (``fixed_annual_payment``, ou modèle ``loan``) sont fixes
    en euros à partir du début ; :func:`run_projection` fait suivre les prix
    à tous les autres montants.

    Raises:
        ValueError: une ligne est refusée par :class:`Project` ; le message
            nomme le projet.
    """
    projects = []
    for row in rows:
        try:
            projects.append(Project(
                str(row['name']), int(row['start_year']), float(row['initial_payment']),
                float(row['annual_payment']), int(row['duration_years']),
                -float(row['resale']),
                fixed_annual_payment=bool(row.get('fixed_annual_payment',
                                                  row.get('template') == 'loan')),
                funding_probability=funding_probability(row.get('funding_priority')),
                care_home=row.get('template') == 'care_home',
            ))
        except ValueError as error:
            raise ValueError(f"Projet « {row['name']} » : {error}") from error
    return projects


def work_changes_by_earner(
    rows: Sequence[Mapping[str, Any]], adults: int
) -> list[tuple[WorkChange, ...]]:
    """
    Temps partiels et congés de chaque adulte, à partir des lignes de la page
    Projets : ``earner`` (0 ou 1), ``start_year``, ``years``, ``worked_share``.

    Raises:
        ValueError: adulte absent du foyer, ou période invalide.
    """
    changes: list[list[WorkChange]] = [[] for _ in range(adults)]
    for row in rows:
        k = int(row['earner'])
        if not 0 <= k < adults:
            raise ValueError(
                f"Temps partiel « {row.get('name', '')} » de l'adulte {k + 1} : le foyer "
                f"compte {adults} adulte(s). Retirez ce projet ou corrigez le foyer."
            )
        changes[k].append(WorkChange(int(row['start_year']), int(row['years']),
                                     float(row['worked_share'])))
    return [tuple(c) for c in changes]


def build_budget(
    budget: Mapping[str, Any], *, catalog: PlacementCatalog, horizon: int,
    annual_savings_now: float | None = None, inflation: float = 0.0,
    care_home_costs: Sequence[Sequence[float] | np.ndarray] = (),
    wealth_driven: WealthDrivenExpenses | None = None,
) -> pd.DataFrame:
    """
    Budget du foyer à partir de la saisie de la page Budget.

    ``budget`` porte ``earners`` (``taxable_income``, ``annual_growth``,
    ``retirement_year``, ``replacement_rate``), ``rent``, ``loans`` (``name``,
    ``annual_payment``, ``rate``, ``years_left``), ``dependent_years``,
    ``children_ages``, ``children_end_age`` et ``future_children`` (voir
    :func:`future_children` et :func:`budget_units`),
    ``expenses_follow_income``, ``work_changes`` (voir
    :func:`work_changes_by_earner`), ``properties`` (champs de
    :class:`RentalProperty`) et, facultatif, ``home`` (voir :func:`home_loan`) :
    le crédit de la résidence principale s'ajoute aux crédits.
    ``current_expenses`` (dépenses courantes de l'année 0, hors impôt, loyer
    et crédits) fixe les dépenses ; l'épargne en découle. Une saisie qui ne
    l'a pas (enregistrée avant qu'elle soit demandée) prend à la place
    ``annual_savings_now``, l'épargne actuelle du profil sur un an, dont les
    dépenses se déduisent.

    Avec ``inflation`` (hypothèses de marché), la saisie est en euros
    d'aujourd'hui et le budget en euros de chaque année (ADR 0005).

    ``care_home_costs`` : frais d'Ehpad de chaque personne hébergée, en euros
    d'aujourd'hui (voir :func:`care_home_costs`), pour la réduction d'impôt.

    ``wealth_driven`` : dépenses qui suivent revenus et patrimoine (voir
    :func:`wealth_driven_rule`), quand ``budget['expenses_follow_wealth']``.

    Raises:
        ValueError: saisie refusée par :mod:`household_budget` ; le message dit
            quoi corriger.
    """
    changes = work_changes_by_earner(budget.get('work_changes', []), len(budget['earners']))
    earners = [
        Earner(float(e['taxable_income']), float(e['annual_growth']),
               None if e.get('retirement_year') is None else int(e['retirement_year']),
               None if e.get('replacement_rate') is None else float(e['replacement_rate']),
               changes[k])
        for k, e in enumerate(budget['earners'])
    ]
    loans = [
        Loan(str(c['name']), float(c['annual_payment']), float(c['rate']), int(c['years_left']))
        for c in budget.get('loans', [])
    ]
    residence = home_loan(budget.get('home'))
    if residence is not None:
        loans.append(residence)
    properties = [build_property(p) for p in budget.get('properties', [])]
    table = household_budget(
        catalog.regime, earners, horizon=horizon,
        current_expenses=(None if budget.get('current_expenses') is None
                          else float(budget['current_expenses'])),
        current_savings=(None if budget.get('current_expenses') is not None
                         else annual_savings_now),
        rent=float(budget['rent']), loans=loans,
        dependent_years=[int(n) for n in budget.get('dependent_years', [])],
        future_children=[
            FutureChild(int(c['arrival_year']), int(c['dependent_years']))
            for c in budget.get('future_children', [])
        ],
        consumption_units=budget_units(budget, horizon),
        child_ages=budget_child_ages(budget),
        child_end_age=(None if budget.get('children_end_age') is None
                       else int(budget['children_end_age'])),
        childcare_cost=float(budget.get('childcare_cost') or 0.0),
        expenses_follow_income=bool(budget['expenses_follow_income']),
        retirement_expenses_ratio=(None if budget.get('retirement_expenses_ratio') is None
                                   else float(budget['retirement_expenses_ratio'])),
        properties=properties,
        rental_regime=str(budget.get('rental_regime', 'micro_foncier')),
        inflation=inflation,
        care_home_costs=care_home_costs,
        wealth_driven=wealth_driven,
    )
    return table


SUPPORT_GAP = "Les pensions alimentaires"
"""Début de la lacune du budget que le calcul d'un divorce comble."""


def divorce_of(budget: Mapping[str, Any] | None) -> Divorce | None:
    """
    Divorce saisi (``budget['divorce']``), ou ``None``.

    Raises:
        ValueError, NotImplementedError: foyer d'un seul adulte, ou saisie que le
            calcul d'un divorce ne sait pas encore traiter.
    """
    if budget is None or not budget.get('divorce'):
        return None
    if len(budget['earners']) != 2:
        raise ValueError(
            "Divorce saisi pour un foyer d'un seul adulte : cochez l'imposition en couple "
            "(page Profil) et saisissez les deux revenus (page Budget), ou retirez le "
            "divorce de la page Projets."
        )
    if budget.get('properties'):
        raise NotImplementedError(
            "Divorce avec des biens loués : leur partage n'est pas encore calculé. Retirez "
            "les biens de la page Locatif, ou le divorce de la page Projets."
        )
    if budget.get('expenses_follow_wealth'):
        raise NotImplementedError(
            "Divorce avec des dépenses qui suivent le patrimoine : ce cas n'est pas encore "
            "calculé. Choisissez à la page Budget des dépenses constantes, ou qui suivent "
            "vos revenus."
        )
    if budget.get('dependent_years') and not budget.get('children_ages'):
        raise ValueError(
            "Divorce avec des enfants dont l'âge manque : enregistrez de nouveau la page "
            "Budget, qui le demande."
        )
    divorce = parse_divorce(budget['divorce'])
    home = budget.get('home') or {}
    if divorce.keeps_home and not home.get('owner'):
        raise ValueError(
            "Divorce où vous gardez le logement, alors que le foyer est locataire : corrigez "
            "le logement (page Budget) ou le divorce (page Projets)."
        )
    return divorce


def divorced_budget(
    couple: pd.DataFrame, budget: Mapping[str, Any], divorce: Divorce, rules: DivorceRules, *,
    catalog: PlacementCatalog, inflation: float,
    care_home_costs: Sequence[Sequence[float] | np.ndarray] = (),
) -> pd.DataFrame:
    """
    Budget du couple jusqu'au divorce, puis de l'adulte 1 seul
    (:func:`divorce.budget_after_divorce`), à partir de la saisie.
    """
    row = budget['earners'][0]
    earner = Earner(
        float(row['taxable_income']), float(row['annual_growth']),
        None if row.get('retirement_year') is None else int(row['retirement_year']),
        None if row.get('replacement_rate') is None else float(row['replacement_rate']),
        work_changes_by_earner(budget.get('work_changes', []), len(budget['earners']))[0],
    )
    end_age = budget.get('children_end_age')
    ratio = budget.get('retirement_expenses_ratio')
    return budget_after_divorce(
        couple, catalog.regime, rules, divorce, earner, scale=load_consumption_scale(),
        couple_units_0=budget_units(budget, len(couple) - 1)[0],
        child_ages=budget_child_ages(budget),
        child_end_age=None if end_age is None else int(end_age),
        childcare_cost=float(budget.get('childcare_cost') or 0.0),
        home_loan=home_loan(budget.get('home')),
        other_loans=[Loan(str(c['name']), float(c['annual_payment']), float(c['rate']),
                          int(c['years_left'])) for c in budget.get('loans', [])],
        expenses_follow_income=bool(budget['expenses_follow_income']),
        retirement_expenses_ratio=None if ratio is None else float(ratio),
        inflation=inflation, care_home_costs=care_home_costs,
    )


def divorce_settlement(
    budget: Mapping[str, Any], divorce: Divorce, rules: DivorceRules,
    scenarios: pd.DataFrame, horizon: int, inflation: float,
) -> tuple[list[Project], pd.DataFrame | None, np.ndarray | None, float]:
    """
    Sommes versées ou reçues l'année du divorce : prestation compensatoire et
    partage du logement.

    Le partage du logement dépend du prix atteint dans chaque scénario : sa
    médiane est un flux certain de la courbe de capital, l'écart de chaque
    scénario à cette médiane s'y ajoute (:func:`plan_tranches`,
    ``scenario_inflows``). Chaque scénario compte ainsi son propre montant.

    Returns:
        Les flux certains (projets, recettes en négatif), les écarts par
        scénario (``None`` sans logement), le partage du logement par scénario, en
        euros d'aujourd'hui, et la somme empruntée pour racheter le logement, en
        euros de l'année du divorce : elle n'est alors pas un flux certain, ses
        annuités sont au budget.
    """
    projects = []
    if divorce.compensatory_payment:
        projects.append(Project("Prestation compensatoire", divorce.year,
                                -divorce.compensatory_payment, 0.0, 0, inflation=inflation))
    home = budget.get('home') or {}
    if not home.get('owner'):
        return projects, None, None, 0.0
    ids = np.sort(scenarios['scenario_id'].unique())
    nominal = home_settlement(home_net_values(home, scenarios, horizon)[:, divorce.year],
                              divorce, rules)
    level = price_index(scenarios, list(ids), horizon)[:, divorce.year]
    settlement = nominal / level
    middle = float(np.median(settlement))
    name = ("Rachat de la part du logement (divorce)" if divorce.keeps_home
            else "Partage du logement (divorce)")
    certain = middle * (1 + inflation) ** divorce.year
    borrowed = max(-certain, 0.0) if divorce.buyout_rate is not None else 0.0
    if not borrowed:
        projects.append(Project(name, divorce.year, -middle, 0.0, 0, inflation=inflation))
    gaps = pd.DataFrame({'year': divorce.year, 'amount': (nominal - certain) / level},
                        index=pd.Index(ids, name='scenario_id'))
    return projects, gaps, settlement, borrowed


def net_wealth_today(budget: Mapping[str, Any], financial_wealth: float) -> float:
    """
    Patrimoine net d'aujourd'hui, qui situe le foyer parmi les ménages.

    Capital financier, plus la résidence principale (valeur moins capital
    restant dû) et les biens loués achetés cette année (valeur moins somme
    empruntée). Les achats à venir n'y sont pas.
    """
    total = float(financial_wealth)
    home = budget.get('home')
    if home and home.get('owner'):
        total += float(home['value'])
        loan = home_loan(home)
        if loan is not None:
            total -= float(loan_schedule(loan, 1)['outstanding'].iloc[0])
    for row in budget.get('properties', []):
        if int(row['purchase_year']) == 0:
            total += float(row['market_value']) - (float(row['price'])
                                                   - float(row['down_payment']))
    return total


def wealth_driven_rule(
    budget: Mapping[str, Any], *, financial_wealth: float, projects: Sequence[Project],
    horizon: int,
) -> WealthDrivenExpenses:
    """
    Règle ``C = a·Y + b·W`` du papier pour les dépenses du budget.

    b se lit au rang du patrimoine net d'aujourd'hui (:func:`net_wealth_today`)
    parmi les ménages (Arrondel, Lamarche et Savignac 2015, tableau 4 A, choix
    de seb du 2026-12-13). W part du capital financier (épargne disponible et
    épargne déjà placée) et perd chaque année les sorties des projets.
    """
    outflows = np.zeros(horizon + 1)
    for project in projects:
        outflows += project_flows(project, horizon)
    return WealthDrivenExpenses(
        wealth_propensity=wealth_propensity_by_rank(net_wealth_today(budget, financial_wealth)),
        initial_wealth=float(financial_wealth), wealth_outflows=tuple(outflows.tolist()),
    )


CARE_HOME_NOT_COUNTED = (
    "Réduction d'impôt pour frais d'Ehpad non comptée : ses valeurs, dans le régime "
    "fiscal, n'ont pas encore été validées. L'impôt des années de séjour est donc "
    "surestimé du montant de cette réduction."
)
CARE_HOME_COUNTED = (
    "Réduction d'impôt pour frais d'Ehpad comptée, dans la limite de l'impôt dû : "
    "chaque projet « Maison de retraite » est une personne hébergée, son reste à charge "
    "est supposé net des aides (APA, aide au logement) et l'établissement ouvrir droit "
    "à la réduction (Ehpad, unité de soins de longue durée)."
)


def care_home_costs(projects: Sequence[Project], horizon: int) -> list[np.ndarray]:
    """
    Frais annuels de chaque projet « Maison de retraite », années 0 à
    ``horizon``, en euros d'aujourd'hui : un projet par personne hébergée.
    """
    return [project_flows(replace(p, inflation=0.0), horizon) for p in projects if p.care_home]


def _bands(equity: np.ndarray) -> pd.DataFrame:
    """5e centile, médiane et 95e centile, année par année, sur les scénarios."""
    return pd.DataFrame(
        {'p5': np.percentile(equity, 5, axis=0), 'median': np.median(equity, axis=0),
         'p95': np.percentile(equity, 95, axis=0)},
        index=pd.RangeIndex(equity.shape[1], name='year'),
    )


def _house_price_returns(scenarios: pd.DataFrame, horizon: int) -> np.ndarray:
    returns: np.ndarray = scenarios.pivot(
        index='scenario_id', columns='time_period', values='house_price_return'
    ).to_numpy()[:, :horizon]
    return returns


def property_equity_bands(
    budget: Mapping[str, Any], scenarios: pd.DataFrame, horizon: int, inflation: float = 0.0,
    valuation: Mapping[str, Any] | None = None,
) -> pd.DataFrame:
    """
    Valeur nette des biens loués en début d'année : 5e centile, médiane et 95e
    centile sur les scénarios du GSE.

    La valeur de chaque bien suit l'indice de prix des logements de chaque scénario
    (:func:`property_values`) ; on en retranche le capital restant dû. C'est
    une valeur avant frais et impôt de revente. Avec ``inflation``, le bien
    saisi en euros d'aujourd'hui est acheté en euros de son année d'achat
    (:func:`in_current_euros`), comme dans le budget.
    """
    return _bands(property_net_values(budget, scenarios, horizon, inflation, valuation))


def property_net_values(
    budget: Mapping[str, Any], scenarios: pd.DataFrame, horizon: int, inflation: float = 0.0,
    valuation: Mapping[str, Any] | None = None,
) -> np.ndarray:
    """
    Valeur nette des biens loués, ``[scénarios, années 0 à horizon]``, scénarios
    dans l'ordre de ``scenario_id`` : voir :func:`property_equity_bands`.

    Avec ``valuation`` (scénarios du GSE stochastique, ``generate(...)['valuation']``),
    un bien déjà détenu est valorisé selon RN-IMO, bail en cours et valeur libre
    (:func:`leased_property_values`, PR B2) ; un achat futur garde l'indice de
    prix des logements (lacune déclarée dans ``RENTAL_GAPS``).
    """
    returns = _house_price_returns(scenarios, horizon)
    equity = np.zeros((returns.shape[0], horizon + 1))
    lease_years = None if valuation is None else load_market_assumptions().rental_lease_years
    for row in budget.get('properties', []):
        prop = in_current_euros(build_property(row), inflation)
        outstanding = property_flows(prop, horizon)['outstanding'].to_numpy()
        if valuation is not None and lease_years is not None and prop.purchase_year == 0:
            values, _ = leased_property_values(prop, valuation, lease_years)
            values = values[:, :horizon + 1]
        else:
            values = property_values(prop, returns)
        equity += values - outstanding
    return equity


def dependent_years_from_ages(ages: Sequence[int], end_age: int | None) -> list[int]:
    """
    Années à charge de chaque enfant, à partir de son âge et de l'âge auquel il
    cessera d'être à charge, saisi par l'utilisateur (prototypes R : écran Vous,
    bloc Foyer fiscal, âge de chaque enfant).

    L'âge de fin de charge n'est pas supposé : il dépend de la situation de
    chaque foyer (études, rattachement au foyer fiscal).

    Raises:
        ValueError: âge négatif, ou âges saisis sans âge de fin de charge.
    """
    if not ages:
        return []
    if end_age is None:
        raise ValueError(
            "Âges des enfants saisis sans âge de fin de charge : indiquez à quel âge "
            "ils cesseront d'être à votre charge."
        )
    if any(age < 0 for age in ages) or end_age < 0:
        raise ValueError(f"Âges {list(ages)} et fin de charge à {end_age} ans : saisissez "
                         "des âges positifs.")
    return [max(int(end_age) - int(age), 0) for age in ages]


def future_children(arrivals: Sequence[int], end_age: int | None) -> list[dict[str, int]]:
    """
    Enfants à venir (prototypes R : projet « agrandir la famille »), à partir
    de l'année d'arrivée de chacun et de l'âge de fin de charge saisi par
    l'utilisateur. Leur coût vient des unités de consommation (:func:`budget_units`).

    Raises:
        ValueError: arrivées saisies sans âge de fin de charge, ou arrivée qui
            n'est pas à venir.
    """
    if not arrivals:
        return []
    if end_age is None:
        raise ValueError(
            "Enfants à venir saisis sans âge de fin de charge : indiquez à quel âge "
            "ils cesseront d'être à votre charge."
        )
    if any(a < 1 for a in arrivals) or end_age < 1:
        raise ValueError(f"Arrivées {list(arrivals)} et fin de charge à {end_age} ans : "
                         "saisissez des arrivées dans un an au moins (un enfant déjà né "
                         "se saisit par son âge) et une fin de charge d'au moins 1 an.")
    return [{'arrival_year': int(a), 'dependent_years': int(end_age)} for a in arrivals]


def budget_child_ages(budget: Mapping[str, Any]) -> list[int]:
    """Âge de chaque enfant aujourd'hui ; négatif pour une arrivée à venir."""
    ages = [int(a) for a in budget.get('children_ages', [])]
    return ages + [-int(c['arrival_year']) for c in budget.get('future_children', [])]


def budget_units(budget: Mapping[str, Any], horizon: int) -> list[float]:
    """
    Unités de consommation du foyer, années 0 à ``horizon``, selon l'échelle de
    l'OCDE modifiée (:mod:`consumption_units`) : adultes, enfants à charge
    selon leur âge, enfants à venir dès leur arrivée.
    """
    ages = budget_child_ages(budget)
    end_age = budget.get('children_end_age')
    units = household_units(
        load_consumption_scale(), adults=len(budget['earners']), child_ages=ages,
        end_age=None if end_age is None else int(end_age), horizon=horizon,
    )
    return [float(u) for u in units]


def wealth_bands(value_paths: np.ndarray) -> pd.DataFrame:
    """
    Patrimoine par niveau de probabilité, année par année (prototypes R :
    « Capital par niveau de probabilité »).

    La ligne 10 % se lit : une chance sur dix d'être en dessous. Les
    trajectoires sont celles du plan par tranches, projets payés, avant impôt
    de sortie.

    Args:
        value_paths: une ligne par scénario, une colonne par année, de 0 à
            l'horizon (``TranchePlanSimulation.value_paths``).
    """
    values = np.asarray(value_paths, dtype=float)
    levels = (5, 10, 50, 90, 95)
    return pd.DataFrame(
        {f'p{q}': np.percentile(values, q, axis=0) for q in levels},
        index=pd.RangeIndex(values.shape[1], name='year'),
    )


def paid_in(capital: Sequence[float], holdings: Sequence[Holding]) -> pd.Series:
    """
    Épargne existante et capital constitué, année par année, sans rendement :
    ce que l'utilisateur a mis, projets déduits, à comparer aux niveaux de
    :func:`wealth_bands`.

    ``capital`` est la courbe du plan par tranches : épargne disponible et
    épargne cumulée, moins les projets. La dernière valeur égale donc
    ``existing_savings + contributions - projects`` de la cascade du plan.
    """
    values = np.asarray(capital, dtype=float)
    existing = float(sum(holding.value for holding in holdings))
    return pd.Series(existing + values, index=pd.RangeIndex(values.size, name='year'),
                     name='paid_in')


def budget_indicators(table: pd.DataFrame) -> dict[str, Any]:
    """
    Indicateurs du budget sur l'horizon, repris des prototypes R (écran Vos
    projections) : impôts, taux d'endettement maximal, épargne libre minimale.

    Le taux d'endettement n'est calculé que sans loyers perçus : avec des biens
    loués, il dépend de la part des loyers que la banque retient, qui n'est pas
    saisie. Il vaut alors ``None`` et ``debt_ratio_reason`` dit pourquoi.
    """
    income = (table['salaries'] + table['pensions']).to_numpy()
    rents = table['rental_income'].to_numpy()
    worst = int(table['free_savings'].idxmin())
    indicators: dict[str, Any] = {
        'total_income': float(income.sum() + rents.sum()),
        'total_income_tax': float(table['income_tax'].sum() + table['rental_social_tax'].sum()),
        'min_free_savings': float(table['free_savings'].min()),
        'min_free_savings_year': worst,
        'max_debt_ratio': None,
        'debt_ratio_reason': None,
    }
    if rents.any():
        indicators['debt_ratio_reason'] = (
            "loyers perçus : la part retenue par la banque n'est pas saisie"
        )
        return indicators
    try:
        ratio = debt_ratio(income, rental_income=rents, rental_income_weight=0.0,
                           rent_paid=table['rent'].to_numpy(),
                           loan_payments=table['loan_payments'].to_numpy())
    except ValueError as error:
        indicators['debt_ratio_reason'] = str(error)
        return indicators
    indicators['max_debt_ratio'] = float(ratio.max())
    return indicators


def home_loan(home: Mapping[str, Any] | None) -> Loan | None:
    """
    Crédit de la résidence principale saisi sur la page Budget, ou ``None``.

    ``home`` porte ``owner`` (propriétaire ou non), ``value`` (prix net vendeur
    estimé) et ``loan`` (``annual_payment``, ``rate`` en fraction,
    ``years_left``), ``None`` si le bien est payé.
    """
    if not home or not home.get('owner') or home.get('loan') is None:
        return None
    loan = home['loan']
    return Loan("Résidence principale", float(loan['annual_payment']), float(loan['rate']),
                int(loan['years_left']))


def build_home(answers: Mapping[str, Any]) -> tuple[float, dict[str, Any]]:
    """
    Loyer annuel et résidence principale à partir des questions « Votre logement »,
    reprises des prototypes R (écran Vous, bloc Logement).

    ``answers`` porte ``status`` (``'tenant'`` ou ``'owner'``), puis pour un
    locataire ``monthly_rent`` (charges comprises), pour un propriétaire
    ``value`` (prix net vendeur estimé) et ``paid`` ; s'il n'a pas fini de
    payer, ``monthly_payment``, ``rate`` (en %) et ``years_left``.

    Returns:
        Le loyer annuel versé et le logement au format de :func:`home_loan`.

    Raises:
        ValueError: une réponse manque ; le message la nomme.
    """
    def need(key: str, label: str) -> float:
        value = answers.get(key)
        if value is None:
            raise ValueError(f"Logement : renseignez {label}.")
        return float(value)

    status = answers.get('status')
    if status == 'tenant':
        rent = 12 * need('monthly_rent', "le loyer mensuel, charges comprises")
        return rent, {'owner': False, 'value': None, 'loan': None}
    if status != 'owner':
        raise ValueError("Logement : dites si vous êtes locataire ou propriétaire.")
    value = need('value', "la valeur estimée du bien")
    if answers.get('paid') is None:
        raise ValueError("Logement : dites si vous avez fini de payer le bien.")
    loan = None
    if not answers['paid']:
        loan = {
            'annual_payment': 12 * need('monthly_payment', "la mensualité du crédit"),
            'rate': need('rate', "le taux du crédit") / 100,
            'years_left': int(need('years_left', "le nombre d'années restantes")),
        }
    return 0.0, {'owner': True, 'value': value, 'loan': loan}


def home_equity_bands(
    home: Mapping[str, Any], scenarios: pd.DataFrame, horizon: int
) -> pd.DataFrame:
    """
    Valeur nette de la résidence principale en début d'année : 5e centile,
    médiane et 95e centile sur les scénarios du GSE.

    Comme pour un bien loué (:func:`property_values`), le prix suit l'indice
    de prix des logements du GSE (``house_price_return``) : l'inflation du
    scénario et un écart réel autour d'une tendance (hypothèses de marché,
    clé ``house_price``). Le loyer que l'on ne paie pas n'y entre pas. On retranche le
    capital restant dû du crédit (prochaines annuités actualisées à son taux).
    C'est une valeur avant frais de revente.

    Raises:
        ValueError: valeur du bien absente ou négative.
    """
    return _bands(home_net_values(home, scenarios, horizon))


def home_net_values(
    home: Mapping[str, Any], scenarios: pd.DataFrame, horizon: int
) -> np.ndarray:
    """
    Valeur nette de la résidence principale, ``[scénarios, années 0 à
    horizon]``, scénarios dans l'ordre de ``scenario_id`` : voir
    :func:`home_equity_bands`.

    Raises:
        ValueError: valeur du bien absente ou négative.
    """
    value = home.get('value')
    if value is None or not math.isfinite(float(value)) or float(value) < 0:
        raise ValueError(
            f"Valeur de la résidence principale invalide ({value!r}) : saisissez "
            "son prix net vendeur estimé, en euros."
        )
    returns = _house_price_returns(scenarios, horizon)
    growth = np.cumprod(1.0 + returns, axis=1)
    values = np.empty((returns.shape[0], horizon + 1))
    values[:, 0] = float(value)
    values[:, 1:] = float(value) * growth
    loan = home_loan(home)
    if loan is not None:
        values -= loan_schedule(loan, horizon)['outstanding'].to_numpy()
    return values


def real_estate_paths(
    budget: Mapping[str, Any], scenarios: pd.DataFrame, horizon: int, inflation: float,
    valuation: Mapping[str, Any] | None = None,
) -> pd.DataFrame | None:
    """
    Valeur nette de la résidence principale (si le foyer en est propriétaire) et
    des biens loués, en euros de l'époque, une ligne par ``scenario_id``, une
    colonne par année 0 à ``horizon`` ; ``None`` sans aucun bien (ADR 0007,
    avenant du 2026-12-13).
    """
    home = budget.get('home')
    owner = bool(home and home.get('owner'))
    if not owner and not budget.get('properties'):
        return None
    total = property_net_values(budget, scenarios, horizon, inflation, valuation)
    if home and owner:
        own = home_net_values(home, scenarios, horizon)
        divorce = divorce_of(budget)
        if divorce is not None:
            # Sa part avant le divorce ; ensuite la maison entière, ou rien.
            own[:, :divorce.year] *= divorce.home_share
            if not divorce.keeps_home:
                own[:, divorce.year:] = 0.0
        total = total + own
    ids = np.sort(scenarios['scenario_id'].unique())
    return pd.DataFrame(total, index=ids)


def real_estate_at_horizon(
    budget: Mapping[str, Any], scenarios: pd.DataFrame, horizon: int, inflation: float,
    valuation: Mapping[str, Any] | None = None,
) -> pd.Series | None:
    """
    Valeur nette à l'horizon de :func:`real_estate_paths`, indexée par
    ``scenario_id`` ; ``None`` sans aucun bien.
    """
    paths = real_estate_paths(budget, scenarios, horizon, inflation, valuation)
    return None if paths is None else paths[horizon].rename('real_estate')


SAVINGS_DRAWS_GAP = (
    "Dépenses financées en partie par l'épargne liquide déjà placée : {total} € "
    "d'aujourd'hui prélevés à partir de {first} ans, comparés à cette épargne sans autre "
    "rendement que l'inflation, et prélevés selon la répartition du plan, non sur les "
    "placements détenus."
)


def savings_draws(capital: pd.Series, *, inflation: float,
                  todays_euros: bool) -> tuple[np.ndarray, list[Project]]:
    """
    Ce que la courbe de capital ne finance pas, année par année : à prendre sur
    l'épargne déjà placée (choix de seb du 2026-12-21).

    Le déficit cumulé à financer à la fin de l'année ``t`` est le plus grand
    capital négatif des années 0 à ``t`` ; son accroissement est l'apport de
    l'année. Les apports sont rendus en euros d'aujourd'hui et sous forme de
    projets (montant négatif, indexés sur ``inflation``) qui ramènent la courbe à
    zéro.

    Args:
        capital: courbe de :func:`capital_timeline`.
        inflation: inflation des montants des projets.
        todays_euros: la courbe est en euros d'aujourd'hui (projection jusqu'au
            décès) ; sinon en euros de l'époque.
    """
    values = capital.to_numpy(dtype=float)
    needed = np.maximum.accumulate(np.maximum(-values, 0.0))
    added = np.diff(needed, prepend=0.0)
    years = np.arange(values.size)
    draws = added if todays_euros else added / (1.0 + inflation) ** years
    # Arrondi au centime supérieur : la courbe revient à zéro sans résidu négatif.
    draws = np.where(draws > 0, np.ceil(draws * 100.0 + 1e-6) / 100.0, 0.0)
    apports = [Project("Épargne déjà placée réutilisée", int(t), -float(draws[t]), 0.0, 0,
                       inflation=inflation)
               for t in np.flatnonzero(draws > 0)]
    return draws, apports


def capital_timeline(
    flows: Sequence[float], *, projects: Sequence[Project], available_savings: float | None,
    todays_euros_inflation: float | None = None,
) -> dict[str, Any]:
    """
    Chronologie du capital constitué, en euros, années 0 à ``horizon``.

    C'est la courbe certaine des flux (épargne versée, projets payés), sans
    rendement ni scénario économique : celle que le plan par tranches découpe
    horizontalement (:func:`split_into_tranches`). Le capital de l'année 0 est
    l'épargne déjà disponible plus l'épargne de l'année 0, comme dans
    :func:`plan_tranches`.

    Args:
        flows: épargne de chaque année 0 à ``horizon`` (versements du profil, ou
            épargne libre du budget).
        projects: projets du foyer, éventuellement aucun.
        available_savings: épargne déjà disponible ; ``None`` si elle n'est pas
            saisie, la courbe part alors de la seule épargne de l'année 0.

    Avec ``todays_euros_inflation`` (projection jusqu'au décès, ADR 0007), la
    courbe et ses tranches sont en euros d'aujourd'hui : ``unit`` vaut alors
    ``'today'``, sinon ``'current'``.

    Returns:
        ``capital`` (série par année), ``unit``, ``tranches`` (liste de :class:`Tranche`,
        vide si la courbe ne se découpe pas), ``layers`` (montant de chaque
        tranche présente, une colonne par tranche) et ``reason`` (pourquoi la
        courbe ne se découpe pas, sinon ``None``).
    """
    values = np.asarray(flows, dtype=float)
    horizon = values.size - 1
    start = (available_savings or 0.0) + float(values[0])
    curve = capital_curve(projects, horizon, start, values[1:].tolist(),
                          todays_euros_inflation=todays_euros_inflation)
    capital = pd.Series(curve, index=pd.RangeIndex(horizon + 1, name='year'), name='capital')
    unit = 'current' if todays_euros_inflation is None else 'today'
    try:
        tranches = split_into_tranches(curve)
    except ValueError as error:
        return {'capital': capital, 'unit': unit, 'tranches': [], 'layers': None,
                'reason': str(error)}
    layers = pd.DataFrame(
        {k: [t.amount if t.is_present(year) else 0.0 for year in capital.index]
         for k, t in enumerate(tranches)},
        index=capital.index,
    )
    return {'capital': capital, 'unit': unit, 'tranches': tranches, 'layers': layers,
            'reason': None}


def tranche_label(tranche: Tranche) -> str:
    """Libellé d'une tranche : dates de placement et de retrait, durée."""
    end = "l'horizon" if tranche.withdrawal_year is None else f"l'année {tranche.withdrawal_year}"
    return f"Placée de l'année {tranche.start_year} à {end} ({tranche.duration} ans)"


def build_property(row: Mapping[str, Any]) -> RentalProperty:
    """Bien loué saisi dans l'application (taux en fractions, 0,04 pour 4 %)."""
    return RentalProperty(
        name=str(row['name']), price=float(row['price']),
        down_payment=float(row['down_payment']), loan_rate=float(row['loan_rate']),
        loan_years=int(row['loan_years']), gross_yield=float(row['gross_yield']),
        collected_share=float(row['collected_share']),
        annual_charges=float(row['annual_charges']), rent_growth=float(row['rent_growth']),
        purchase_year=int(row['purchase_year']), market_value=float(row['market_value']),
        landlord_status=row.get('landlord_status'),
        housing_type=str(row.get('housing_type') or 'new'),
    )


def budget_marginal_rate(budget: Mapping[str, Any], *, catalog: PlacementCatalog) -> float:
    """
    Tranche marginale du foyer aujourd'hui, à partir de la saisie de la page Budget :
    revenus imposables des adultes et personnes à charge de l'année 0.

    Elle impose les revenus fonciers des SCPI détenues en direct, pour toute la
    durée de la projection.
    """
    earners = budget['earners']
    dependents = sum(1 for n in budget.get('dependent_years', []) if int(n) > 0)
    shares = household_shares(catalog.regime, adults=len(earners), dependents=dependents)
    income = sum(float(e['taxable_income']) for e in earners)
    return marginal_rate(catalog.regime, income, shares)


def _household_amounts(plan: dict[str, Any], household: np.ndarray) -> None:
    """
    Montants à placer chaque année ramenés à ceux du couple avant le divorce : le
    plan est calculé sur la part de l'utilisateur, mais c'est toute l'épargne du
    couple qui est à placer aujourd'hui.
    """
    plan['amounts'] = plan['amounts'].div(household, axis=0)
    plan['unplaced'] = plan['unplaced'] / household


def withdrawal_funding(
    withdrawals: Sequence[Mapping[str, Any]], projects: Sequence[Project],
    flows: Sequence[float] | np.ndarray,
    requirements: Mapping[int, FundingRequirement] | None = None,
) -> pd.DataFrame:
    """
    Financement de chaque retrait du plan par tranches, avec son motif.

    Un retrait est la baisse de la courbe de capital une année : les projets
    payés cette année-là, moins l'épargne de l'année. Son motif nomme ces
    projets, et l'épargne négative du budget quand elle y contribue.

    Args:
        withdrawals: ``statistics()['withdrawals']`` de la simulation du plan.
        projects: projets du foyer.
        flows: épargne de chaque année, de 0 à l'horizon.

    Returns:
        Une ligne par retrait : ``year``, ``reason``, ``amount``,
        ``funded_share`` (part des scénarios où la tranche liquidée suffit) et
        ``median_surplus`` (surplus médian, réinvesti ; négatif, il est pris
        sur le capital encore placé). Avec ``requirements`` (``plan['funding']``),
        ``required`` (part exigée, NaN sans exigence), ``reached`` et
        ``best_share`` (meilleure part atteignable si elle ne l'est pas).
    """
    values = np.asarray(flows, dtype=float)
    horizon = values.size - 1
    paid = {p.name: project_flows(p, horizon) for p in projects}
    rows = []
    for withdrawal in withdrawals:
        year = int(withdrawal['year'])
        reasons = [name for name, amounts in paid.items() if amounts[year] > 0]
        if values[year] < 0:
            reasons.append("épargne négative du budget")
        rows.append({
            'year': year, 'reason': ", ".join(reasons),
            'amount': float(withdrawal['amount']),
            'funded_share': float(withdrawal['funded_share']),
            'median_surplus': float(withdrawal['median_surplus']),
        })
        requirement = (requirements or {}).get(year)
        rows[-1].update({
            'required': np.nan if requirement is None else requirement.required_probability,
            'reached': None if requirement is None else requirement.reached,
            'best_share': np.nan if requirement is None else requirement.best_share,
        })
    return pd.DataFrame(rows, columns=[
        'year', 'reason', 'amount', 'funded_share', 'median_surplus', 'required', 'reached',
        'best_share',
    ])


def build_profile_config(form: dict[str, Any]) -> dict[str, Any]:
    """
    Configuration du profil à partir de la saisie du formulaire.

    Seules les valeurs saisies sont transmises : rien n'est complété à la place
    de l'utilisateur. Les clés attendues sont ``age``, ``retirement_age``,
    ``annual_income`` et ``holdings`` (liste de dictionnaires ``placement``,
    ``value``, ``contributions``, ``years_held``) ; ``annual_expenses``,
    ``max_equity`` et ``min_bond`` sont facultatives (``None`` si non
    renseignées). ``monthly_amount`` et ``annual_increase`` donnent des
    versements fixes ; sans eux, le profil n'en porte aucun et l'épargne vient
    du budget du foyer (voir :func:`run_projection`).

    ``death_age`` (facultatif, ADR 0007) prolonge la projection au-delà de la
    retraite, jusqu'à cet âge ; sans lui, elle s'arrête à la retraite. Avec
    ``death_age_random``, ``death_age`` est l'âge de prudence
    (:func:`longevity.prudence_age`) et l'âge du décès est tiré dans chaque
    scénario (voir :func:`run_projection`).

    Raises:
        KeyError: une saisie obligatoire manque.
        ValueError: l'âge de décès ne suit pas l'âge de départ à la retraite.
    """
    death_age = form.get('death_age')
    random_death = bool(form.get('death_age_random'))
    if random_death and death_age is None:
        raise ValueError(
            "Âge de décès tiré au hasard sans âge de fin du plan : enregistrez de nouveau "
            "le Profil, l'âge de prudence y est calculé."
        )
    if death_age is not None and int(death_age) <= int(form['retirement_age']):
        raise ValueError(
            f"Âge de fin de projection {death_age} ans, retraite à "
            f"{form['retirement_age']} ans : saisissez un âge de fin postérieur à la "
            "retraite, ou laissez-le vide pour arrêter la projection à la retraite."
        )
    end_age = int(form['retirement_age']) if death_age is None else int(death_age)
    horizon = end_age - int(form['age'])
    holdings = [dict(h) for h in form['holdings']]
    financial: dict[str, Any] = {
        'current_savings': sum(float(h['value']) for h in holdings),
        'annual_income': float(form['annual_income']),
        'existing_holdings': holdings,
    }
    if form.get('annual_expenses') is not None:
        financial['annual_expenses'] = float(form['annual_expenses'])
    constraints: dict[str, float] = {}
    if form.get('max_equity') is not None:
        constraints['max_equity_allocation'] = float(form['max_equity'])
    if form.get('min_bond') is not None:
        constraints['min_bond_allocation'] = float(form['min_bond'])
    return {
        'user_profile': {
            'personal_info': {
                'age': int(form['age']),
                'retirement_age': int(form['retirement_age']),
                **({} if death_age is None else {'death_age': int(death_age)}),
                **({'death_age_random': True} if random_death else {}),
            },
            'financial_situation': financial,
            'investment_preferences': {'time_horizon': horizon},
            'constraints': constraints,
        },
        'contribution_schedule': [] if form.get('monthly_amount') is None else [{
            'start_year': 0,
            'end_year': horizon,
            'monthly_amount': float(form['monthly_amount']),
            'annual_increase': float(form['annual_increase']),
        }],
        'withdrawal_schedule': [],
    }


RESAMPLING_BATCH_SIZE = 50
"""Scénarios par paquet du rééchantillonnage : assez pour estimer une covariance
entre une dizaine de placements, assez peu pour avoir 20 paquets sur 1 000
scénarios. Mesure sur la saisie d'exemple : la part d'obligations du
compte-titres décroît alors régulièrement avec la durée."""


def resampling_batches(num_scenarios: int) -> int | None:
    """
    Nombre de paquets du rééchantillonnage pour ``num_scenarios`` scénarios :
    un par tranche entière de :data:`RESAMPLING_BATCH_SIZE`, ``None`` (pas de
    rééchantillonnage) s'il n'y en a pas au moins deux.
    """
    batches = num_scenarios // RESAMPLING_BATCH_SIZE
    return batches if batches >= 2 else None


#: GSE de l'application (chantier GSE, PR B3, ADR 0008) : le GSE stochastique,
#: risque-neutre (Hull-White, Black-Scholes, immobilier RN-IMO) passé en monde
#: réel par les primes de risque. Le mode simple, aux pondérations écrites en
#: dur, ne sert plus qu'aux tests rapides de la bibliothèque.
USE_STOCHASTIC_GSE = True

#: Courbe des taux de l'application (audit des rendements négatifs, choix de seb
#: du 2026-12-17) : la courbe EIOPA du 30 septembre 2026. Sur celle d'avril 2018,
#: défaut de la bibliothèque, le taux court part de −0,36 % et la plupart des
#: placements avaient un rendement net négatif aux courtes durées. La volatilité
#: Hull-White reste celle des swaptions de 2018 (lacune déclarée).
APP_YIELD_CURVE_ID = "eiopa-fr-2026-09"


def run_projection(
    profile_config: dict[str, Any],
    *,
    num_scenarios: int,
    catalog_id: str,
    risk_aversion: float,
    retirement_profile: str | None = None,
    couple: bool = False,
    projects: Sequence[Project] = (),
    available_savings: float | None = None,
    budget: Mapping[str, Any] | None = None,
    macro_scenario: MacroScenario | None = None,
    scenario_years: int | None = None,
    care_home_until_end: bool = False,
    shortfall_years: bool = False,
    scenario_inflows: pd.DataFrame | None = None,
) -> dict[str, Any]:
    """
    Projeter le profil sur les placements du catalogue choisi, par le plan par
    tranches (ADR 0003), seule méthode de projection de l'application.

    L'horizon est celui du profil (``investment_preferences.time_horizon``) ;
    les scénarios sont générés sur cette durée, graine 42. ``couple`` vaut pour
    l'imposition à la sortie (abattement de l'assurance-vie).

    Avec des ``projects``, ``available_savings`` est requis : c'est l'épargne
    déjà disponible pour les financer, saisie par l'utilisateur. Sans projet,
    elle vaut 0 si elle n'est pas saisie.

    Avec un ``budget`` (voir :func:`build_budget`), le budget du foyer est
    calculé, et son épargne libre de chaque année remplace les versements du
    profil ; une année d'épargne négative est retirée du capital, comme un
    projet. ``contributions_source`` dit lesquels ont servi : ``'profile'`` ou
    ``'budget'``.

    Avec un ``retirement_profile`` (``'prudent'``, ``'balanced'``, ``'dynamic'``),
    l'aversion de chaque durée est relevée au plancher de la gestion pilotée du
    PER (ADR 0006).

    La répartition de chaque durée est rééchantillonnée (Michaud) : moyenne des
    optima de paquets de :data:`RESAMPLING_BATCH_SIZE` scénarios, voir
    :func:`resampling_batches`. Sans cela, sur quelques centaines de scénarios,
    deux placements proches se départagent au hasard d'une durée à l'autre.

    Avec ``scenario_years`` (au moins l'horizon), les scénarios sont générés sur
    cette durée puis ramenés à l'horizon (:func:`truncate_scenarios`) : deux
    projections générées sur la même durée partagent leurs scénarios, ce qui
    permet de les associer scénario par scénario (projections d'une famille).
    Sans lui, rien ne change.

    ``care_home_until_end`` prolonge chaque séjour en maison de retraite de son
    âge d'entrée jusqu'à la fin de la projection, l'âge du décès (vue partagée,
    ADR 0009). ``scenario_inflows`` (index ``scenario_id``, colonnes ``year``
    et ``amount`` en euros d'aujourd'hui) ajoute dans chaque scénario des
    sommes reçues (positives) ou payées (négatives) à leur propre date
    (:func:`plan_tranches`). ``shortfall_years`` ajoute
    ``results['shortfall_by_year']`` : le reste à charge du foyer, par scénario
    et par année, en euros d'aujourd'hui (:func:`uncovered_by_year`).

    Returns:
        ``scenarios``, ``profile``, ``catalog`` (identifiant), ``plan`` (sortie
        de :func:`plan_tranches`), ``wealth_bands`` (voir :func:`wealth_bands`),
        ``paid_in`` (voir :func:`paid_in`), ``todays_euros`` (les mêmes bandes
        et versements en euros d'aujourd'hui), ``capital_timeline``,
        ``resampling_batches`` (nombre de paquets, ``None`` sans rééchantillonnage)
        et, avec un budget, ``budget``.
    """
    horizon = int(profile_config['user_profile']['investment_preferences']['time_horizon'])
    if horizon < 1:
        raise ValueError(
            f"Horizon de {horizon} an(s) : l'âge de départ à la retraite doit être "
            "postérieur à l'âge actuel."
        )
    personal = profile_config['user_profile']['personal_info']
    if personal.get('death_age') is not None and budget is not None:
        # Après un divorce, seul le revenu de l'adulte 1 compte jusqu'au bout.
        lasting = budget['earners'][:1] if budget.get('divorce') else budget['earners']
        working = [k + 1 for k, earner in enumerate(lasting)
                   if earner.get('retirement_year') is None
                   or int(earner['retirement_year']) >= horizon]
        if working:
            raise ValueError(
                f"Projection jusqu'à {personal['death_age']} ans : le revenu de l'adulte "
                f"{', '.join(map(str, working))} continuerait jusqu'au bout. Indiquez à la "
                f"page Budget sa retraite (dans moins de {horizon} ans) et son taux de "
                "remplacement."
            )
    if projects and available_savings is None:
        raise ValueError(
            "Projets saisis sans épargne disponible : indiquez l'épargne déjà "
            "disponible pour les financer (0 si aucune)."
        )
    if scenario_years is not None and scenario_years < horizon:
        raise ValueError(
            f"Scénarios sur {scenario_years} ans pour une projection de {horizon} ans : "
            "donnez une durée commune au moins égale à la plus longue des projections."
        )
    generated = horizon if scenario_years is None else int(scenario_years)
    scenario_results = scenario_generator.ScenarioGenerator(random_seed=42).generate({
        'num_scenarios': num_scenarios,
        'time_horizon': generated,
        'timestep': 1.0,
        'use_stochastic': USE_STOCHASTIC_GSE,
        'currency': 'EUR',
        'yield_curve_id': APP_YIELD_CURVE_ID if USE_STOCHASTIC_GSE else None,
        # Scénario macro « Et si… » (chantier GSE, phase C) : mêmes tirages que
        # le central, chocs décalés par conditionnement gaussien.
        'macro_scenario': macro_scenario,
    })
    if generated != horizon:
        scenario_results = scenario_generator.truncate_scenarios(scenario_results, horizon)
    profile_results = user_profile.UserProfileManager().process(profile_config)
    catalog = load_placement_catalog(catalog_id)
    marginal = None if budget is None else budget_marginal_rate(budget, catalog=catalog)
    # Saisie en euros d'aujourd'hui, budget en euros de chaque année, au rythme
    # de l'inflation moyenne des hypothèses de marché des scénarios (ADR 0005).
    inflation = load_market_assumptions().inflation_mean
    projects = [replace(project, inflation=inflation) for project in projects]
    random_death = bool(personal.get('death_age_random'))
    if random_death or care_home_until_end:
        # Âge de décès tiré (avenant ADR 0007 du 2026-12-13) : le séjour en Ehpad va
        # de l'âge d'entrée saisi jusqu'à l'âge de prudence, la fin du plan.
        projects = [replace(p, duration_years=horizon - p.start_year)
                    if p.care_home and p.start_year < horizon else p for p in projects]
    divorce = divorce_of(budget)
    divorce_rules = None if divorce is None else load_divorce_rules(catalog.regime)
    if divorce is not None and shortfall_years:
        raise NotImplementedError(
            "Vue partagée d'une projection avec un divorce : ce cas n'est pas encore calculé. "
            "Retirez le divorce de la page Projets pour partager votre projection."
        )
    flows = contribution_flows(profile_results['investment_time_series'], horizon)
    holdings = profile_holdings(profile_results['validated_profile'])
    results: dict[str, Any] = {
        'scenarios': scenario_results,
        'profile': profile_results,
        'catalog': catalog.id,
        'contributions_source': 'profile',
    }
    buyout_debt = np.zeros(horizon + 1)
    gaps_by_scenario: pd.DataFrame | None = None
    if budget is not None:
        # Sans versements au profil, aucune épargne actuelle n'est connue : le
        # budget exige alors ses dépenses courantes.
        has_schedule = bool(profile_config.get('contribution_schedule'))
        stays = care_home_costs(projects, horizon)
        rule = None
        if budget.get('expenses_follow_wealth'):
            rule = wealth_driven_rule(
                budget, projects=projects, horizon=horizon,
                financial_wealth=(available_savings or 0.0) + sum(h.value for h in holdings),
            )
        table = build_budget(budget, catalog=catalog, horizon=horizon,
                             annual_savings_now=float(flows[0]) if has_schedule else None,
                             inflation=inflation, care_home_costs=stays, wealth_driven=rule)
        if divorce is not None and divorce_rules is not None:
            couple_table = table
            table = divorced_budget(table, budget, divorce, divorce_rules, catalog=catalog,
                                    inflation=inflation, care_home_costs=stays)
            settlement, gaps_by_scenario, home_shares, borrowed = divorce_settlement(
                budget, divorce, divorce_rules, scenario_results['scenarios'], horizon,
                inflation)
            if borrowed:
                # Annuités au budget dès l'année du divorce ; capital restant dû
                # retranché de la valeur du logement.
                schedule = loan_schedule(buyout_loan(divorce, borrowed), horizon)
                late = slice(divorce.year, None)
                years_after = horizon + 1 - divorce.year
                payment = (schedule['interest'] + schedule['principal']).to_numpy()[:years_after]
                table.loc[late, 'loan_payments'] += payment
                table.loc[late, 'free_savings'] -= payment
                buyout_debt[late] = schedule['outstanding'].to_numpy()[:years_after]
        known = [g for g in BUDGET_GAPS if divorce is None or not g.startswith(SUPPORT_GAP)]
        gaps = (known + list(load_consumption_scale().known_gaps)
                + (RENTAL_GAPS if budget.get('properties') else [])
                + (WEALTH_DRIVEN_GAPS if rule is not None else []))
        if stays:
            counted = load_care_home_reduction(catalog.regime) is not None
            gaps = [*gaps, CARE_HOME_COUNTED if counted else CARE_HOME_NOT_COUNTED]
        budget_results: dict[str, Any] = {'table': table, 'known_gaps': gaps,
                                          'indicators': budget_indicators(table),
                                          'wealth_propensity': (None if rule is None
                                                                else rule.wealth_propensity)}
        if budget.get('properties'):
            budget_results['property_equity'] = property_equity_bands(
                budget, scenario_results['scenarios'], horizon, inflation,
                scenario_results.get('valuation'),
            )
        home = budget.get('home')
        if home and home.get('owner'):
            budget_results['home_equity'] = home_equity_bands(
                home, scenario_results['scenarios'], horizon
            )
            if divorce is not None and not divorce.keeps_home:
                budget_results['home_equity'].loc[divorce.year:] = 0.0
            budget_results['home_equity'] = budget_results['home_equity'].sub(buyout_debt, axis=0)
        results['budget'] = budget_results
        results['contributions_source'] = 'budget'
        flows = table['free_savings'].to_numpy(dtype=float)
    household = np.ones(horizon + 1)
    if divorce is not None and divorce_rules is not None and budget is not None:
        # Tout ce qui précède le divorce est compté à la part de l'utilisateur : le
        # calcul est linéaire dans les versements, il garde donc dans chaque scénario
        # cette part exacte de la valeur atteinte (ADR 0013).
        factor = divorce.savings_factor(divorce_rules)
        household[:divorce.year] = factor
        flows = flows * household
        available_savings = (available_savings or 0.0) * factor
        holdings = tuple(replace(h, value=h.value * factor,
                                 contributions=h.contributions * factor) for h in holdings)
        projects = [replace(p, share_until=divorce.year, early_share=factor)
                    for p in projects] + settlement
        couple = False
        results['divorce'] = {
            'year': divorce.year, 'factor': factor, 'keeps_home': divorce.keeps_home,
            'home_settlement': home_shares, 'borrowed': borrowed,
            'couple_budget': couple_table,
            'inflation': inflation,
        }
    # Projection jusqu'au décès : retraits et versements comparés en euros
    # d'aujourd'hui, rendement réel nul (ADR 0007, choix de seb du 2026-12-10).
    real = inflation if personal.get('death_age') is not None else None
    timeline = capital_timeline(
        flows.tolist(), projects=projects, available_savings=available_savings,
        todays_euros_inflation=real,
    )
    # Ce que la courbe ne finance pas est pris sur l'épargne déjà placée (choix de
    # seb du 2026-12-21) : prélevé chaque année dans tous les scénarios. Au-delà de
    # cette épargne, la projection est refusée, sauf pour une vue partagée, où le
    # déficit devient le reste à charge qu'un proche paie (ADR 0009).
    draws, apports = savings_draws(timeline['capital'], inflation=inflation,
                                   todays_euros=real is not None)
    # Seule l'épargne liquide se retire en partie pour payer une dépense (rachat
    # partiel, retrait d'un PEA) ; une SCPI en direct ou un compte à terme non.
    held = float(sum(h.value for h in holdings
                     if catalog.placement(h.placement_id)['liquid']))
    if draws.sum() > held + 0.5 and not shortfall_years:
        capital = timeline['capital']
        missing = f"{draws.sum() - held:,.0f}".replace(',', '\u202f')
        ages = capital.index[capital < 0] + int(personal['age'])
        raise ValueError(
            f"Le capital constitué devient négatif aux années "
            f"{capital.index[capital < 0].tolist()}, de {ages.min()} à {ages.max()} ans, "
            f"et votre épargne liquide déjà placée ne suffit pas à le couvrir (il manque "
            f"{missing} € d'aujourd'hui) : "
            "les projets, apports ou années d'épargne négative du budget ne sont pas "
            "financés. Indiquez l'épargne déjà disponible pour les financer (page "
            "Projets), ou réduisez ces dépenses."
            + ("" if divorce is None else
               " Avec un divorce, ces montants portent sur votre part de l'épargne.")
            + ("" if real is None else
               " Après la retraite, une année où les dépenses dépassent les pensions "
               "puise dans le capital. Versements et retraits sont comparés en euros "
               "d'aujourd'hui, sans autre rendement que l'inflation : un capital négatif "
               "signifie qu'il est épuisé avant l'âge de fin de projection.")
        )
    if apports:
        timeline = capital_timeline(
            flows.tolist(), projects=[*projects, *apports],
            available_savings=available_savings, todays_euros_inflation=real,
        )
    heirs = 0 if budget is None else len(budget_child_ages(budget))
    setup = None
    if personal.get('death_age') is not None and heirs:
        # Sommes transmises réparties sur ce que reçoivent les enfants (ADR 0007).
        existing: dict[str, float] = {}
        for holding in holdings:
            wrapper = str(catalog.placement(holding.placement_id)['wrapper'])
            existing[wrapper] = existing.get(wrapper, 0.0) + holding.contributions
        estate = None if budget is None else real_estate_at_horizon(
            budget, scenario_results['scenarios'], horizon, inflation,
            scenario_results.get('valuation'))
        if estate is not None:
            estate = estate - buyout_debt[horizon]
        setup = HeirsSetup(
            children=heirs, parents=2 if couple else 1, age=int(personal['age']),
            rules=load_inheritance_rules(catalog.regime),
            social=load_death_social_contributions(catalog.regime), existing_premiums=existing,
            real_estate=estate,
        )
    estate_paths = (None if setup is None or budget is None or not random_death
                    else real_estate_paths(budget, scenario_results['scenarios'], horizon,
                                           inflation, scenario_results.get('valuation')))
    if estate_paths is not None:
        estate_paths = estate_paths - buyout_debt
    constraints = profile_results['validated_profile']['constraints']
    n_batches = resampling_batches(num_scenarios)
    plan = plan_tranches(
        scenario_results['scenarios'], catalog, flows, projects=[*projects, *apports],
        available_savings=available_savings or 0.0, risk_aversion=risk_aversion,
        couple=couple, max_equity=constraints['max_equity_allocation'],
        min_bond=constraints['min_bond_allocation'], holdings=holdings,
        marginal_income_tax_rate=marginal, n_batches=n_batches,
        glide_path=load_glide_path() if retirement_profile else None,
        risk_profile=retirement_profile, todays_euros_inflation=real,
        heirs=setup, scenario_inflows=scenario_inflows,
        savings_draws=draws if apports else None, settlements=gaps_by_scenario,
    )
    if apports:
        plan['known_gaps'] = [*plan['known_gaps'], SAVINGS_DRAWS_GAP.format(
            total=f"{draws.sum():,.0f}".replace(',', '\u202f'),
            first=int(np.flatnonzero(draws)[0]) + int(personal['age']))]
    if divorce is not None:
        plan['known_gaps'] = [*plan['known_gaps'], *DIVORCE_GAPS]
        _household_amounts(plan, household)
    results['plan'] = plan
    results['resampling_batches'] = n_batches
    # Un projet qui déborde l'horizon n'est compté que jusqu'à l'horizon : on le
    # dit plutôt que de laisser croire qu'il est payé en entier.
    results['projects_beyond_horizon'] = [
        p.name for p in projects if p.start_year + p.duration_years > horizon
    ]
    results['funding'] = withdrawal_funding(
        plan['statistics']['withdrawals'], projects, flows, plan['funding']
    )
    if divorce is not None:
        # Avant le divorce, un retrait est celui du couple, non de la seule part gardée.
        shares = household[results['funding']['year'].to_numpy(dtype=int)]
        for column in ('amount', 'median_surplus'):
            results['funding'][column] /= shares
    # Avant un divorce, le patrimoine affiché est celui du couple. Une somme propre
    # à l'utilisateur reçue avant (héritage) n'est pas au couple : on montre alors
    # sa seule part, d'un bout à l'autre.
    shown = np.ones(horizon + 1)
    if divorce is not None:
        early = [y for y in plan['inflow_years'] if y < divorce.year]
        if not early:
            shown = household
        results['divorce']['shows_household'] = not early
    results['wealth_bands'] = wealth_bands(plan['value_paths'] / shown)
    results['paid_in'] = paid_in(plan['capital'], holdings) / shown
    todays = plan['todays_euros']
    results['todays_euros'] = {
        'wealth_bands': wealth_bands(todays['value_paths'] / shown),
        'paid_in': pd.Series(todays['paid_in'] / shown, index=results['paid_in'].index,
                             name='paid_in'),
    }
    results['capital_timeline'] = timeline
    results['transmission'] = None
    results['transmission_before_heirs'] = None
    if setup is not None:
        # Ce que chaque enfant recevrait au dernier âge de la projection, avec et
        # sans l'optimisation des sommes transmises (ADR 0007).
        results['transmission'] = transmission(
            terminal_value=plan['terminal_value'], exit_tax=plan['exit_tax'],
            net_terminal=plan['net_terminal'], premiums_by_year=plan['premiums_by_year'],
            terminal_basis=plan['terminal_basis'], existing_premiums=setup.existing_premiums,
            price_index=todays['price_index'][:, -1], age=setup.age, children=setup.children,
            rules=setup.rules, parents=setup.parents, social=setup.social,
            real_estate=setup.real_estate_values(plan['scenario_ids']),
            # Vue partagée : le proche paie le reste à charge au fil des ans (ADR 0009).
            shortfall_paid=shortfall_years,
        )
        if plan['before_heirs'] is not None:
            results['transmission_before_heirs'] = plan['before_heirs']['transmission']
    results['death_draw'] = None
    if setup is not None and random_death:
        # Âge de décès tiré dans chaque scénario : les enfants reçoivent le
        # patrimoine de cette année-là ; ce que le plan aurait dépensé ensuite
        # leur revient. Une vie plus longue que le plan ne transmet rien ici.
        ids = plan['scenario_ids']
        ages = draw_death_ages(setup.age, couple=couple, size=len(ids))
        draw = transmission_at_death_years(
            state_at=plan['state_at'], death_years=ages - setup.age,
            price_index=todays['price_index'], existing_premiums=setup.existing_premiums,
            age=setup.age, children=setup.children, rules=setup.rules,
            parents=setup.parents, social=setup.social,
            real_estate=None if estate_paths is None else estate_paths.loc[ids].to_numpy(),
            net_terminal=plan['net_terminal'], exit_tax=plan['exit_tax'],
        )
        results['death_draw'] = draw
        results['transmission'] = draw.transmission
        # Le gain de l'optimisation se mesure au dernier âge, pas à l'âge tiré.
        results['transmission_before_heirs'] = None
        results['death_draw_gaps'] = RANDOM_GAPS
    if shortfall_years:
        # Ce que l'épargne liquide ne couvre plus, année par année : le reste à
        # charge qu'un proche paierait (ADR 0009). La maison et l'épargne
        # illiquide ne sont pas vendues pour le payer (choix de seb du
        # 2026-12-21) : elles reviennent aux enfants à la succession.
        illiquid = {str(catalog.placement(pid)['wrapper']) for pid in catalog.placement_ids
                    if not catalog.placement(pid)['liquid']}
        liquid_wrappers = {str(catalog.placement(pid)['wrapper'])
                           for pid in catalog.placement_ids} - illiquid
        liquid = np.zeros_like(plan['value_paths'])
        for year in range(horizon + 1):
            state = plan['state_at'](year)
            for wrapper, value in state.value.items():
                if wrapper in liquid_wrappers:
                    liquid[:, year] += np.asarray(value, dtype=float)
        results['shortfall_by_year'] = uncovered_by_year(liquid, todays['price_index'])
    return results


# --- Projections associées d'une famille (ADR 0009) ----------------------------------

MIN_AGE = 18
"""Âge minimal saisi au Profil."""

MAX_PROJECTION_AGE = 110
"""Âge maximal de fin de projection saisi au Profil."""

FAMILY_SCENARIO_YEARS = MAX_PROJECTION_AGE - MIN_AGE
"""Durée commune des scénarios d'une projection associée : elle couvre la plus longue
projection que l'application accepte, quel que soit l'âge du proche (ADR 0009). La
génération sur 92 ans prend moins d'une seconde."""

DEATH_AGE_SIGMAS = 1.0
"""Âge du décès d'une vue partagée (choix de seb du 2026-12-21, ADR 0009) : l'âge
médian du dernier survivant dans la table de l'Insee, plus un écart type. Le même
dans tous les scénarios ; le séjour en Ehpad va jusqu'à cet âge, puis la succession."""


def sharing_form(form: Mapping[str, Any]) -> dict[str, Any]:
    """
    Profil de la projection qui produit une vue partagée (ADR 0009) : la
    projection va jusqu'à l'âge de décès fixé par :func:`death_age_window`
    (médiane plus ``DEATH_AGE_SIGMAS`` écart type), le même dans tous les
    scénarios. À passer à :func:`run_projection` avec ``care_home_until_end`` et
    ``shortfall_years``.

    Raises:
        ValueError: la table de l'Insee ne couvre pas l'âge saisi.
    """
    _, death_age = death_age_window(int(form['age']), couple=bool(form.get('couple')),
                                    sigmas=DEATH_AGE_SIGMAS)
    return {**form, 'death_age': death_age, 'death_age_random': False}


def shared_view(results: Mapping[str, Any], *, age: int, couple: bool,
                today: date) -> FamilyView:
    """
    Vue partagée d'une projection calculée sur la durée commune, jusqu'à l'âge
    de décès de :func:`sharing_form`, avec ``shortfall_years`` : ce que les
    enfants recevraient (s'il y en a) et le reste à charge année par année.

    Raises:
        ValueError: projection calculée sur une autre durée, ou sans le reste
            à charge par année.
    """
    metadata = results['scenarios']['metadata']
    if metadata.get('generated_horizon') != FAMILY_SCENARIO_YEARS:
        raise ValueError(
            f"Projection calculée sur {metadata.get('generated_horizon')} ans de scénarios "
            f"au lieu de {FAMILY_SCENARIO_YEARS} : relancez-la sur la durée commune."
        )
    if results.get('shortfall_by_year') is None:
        raise ValueError("Vue sans reste à charge par année : relancez la projection avec "
                         "shortfall_years=True.")
    plan = results['plan']
    horizon = int(plan['horizon'])
    by_year = np.zeros((len(plan['scenario_ids']), FAMILY_SCENARIO_YEARS + 1))
    by_year[:, :horizon + 1] = results['shortfall_by_year']
    return FamilyView.from_transmission(
        transmission=results.get('transmission'), scenario_ids=plan['scenario_ids'],
        transmission_year=horizon, metadata=metadata, shortfall_by_year=by_year,
        created_on=today, author_age=int(age), end_age=int(age) + horizon,
        scenario_years=FAMILY_SCENARIO_YEARS,
        tax_regime_id=load_placement_catalog(results['catalog']).regime.id,
        couple=bool(couple),
    )


def check_view(view: FamilyView, *, num_scenarios: int, catalog_id: str,
               today: date) -> None:
    """
    Refuser une vue produite sous d'autres scénarios que ceux que la projection
    associée va générer.

    Raises:
        ValueError: voir :meth:`FamilyView.check_compatible`.
    """
    view.check_compatible(
        scenario_years=FAMILY_SCENARIO_YEARS, num_scenarios=num_scenarios, random_seed=42,
        market_assumptions_id=load_market_assumptions().id,
        yield_curve_id=APP_YIELD_CURVE_ID if USE_STOCHASTIC_GSE else None,
        tax_regime_id=load_placement_catalog(catalog_id).regime.id, today=today,
    )


def family_flows(view: FamilyView, horizon: int, *,
                 from_parents: bool) -> tuple[pd.DataFrame, dict[str, Any]]:
    """
    Ce qu'une vue associée apporte à la projection d'un proche (ADR 0009),
    scénario par scénario : l'héritage, si la vue est celle de ses parents,
    reçu l'année de la transmission ; et le reste à charge de l'auteur de la
    vue, payé l'année où il apparaît, quel que soit le lien.

    Returns:
        Les sommes (index ``scenario_id``, colonnes ``year`` et ``amount`` en
        euros d'aujourd'hui, positives reçues, négatives payées) pour
        :func:`run_projection` ; et pour l'affichage : ``inheritance`` (``None``
        si la vue n'est pas celle des parents, sinon ``within``,
        ``median_amount``, ``median_year``) et ``cost`` (``share`` des
        scénarios où un reste à charge est payé pendant la projection,
        ``median_total`` parmi eux, ``first_year`` médiane, ``beyond`` part des
        scénarios où une partie tombe après la fin de la projection).
    """
    ids = pd.Index(view.scenario_ids, name='scenario_id')
    parts = []
    inheritance = None
    if from_parents:
        years = np.asarray(view.transmission_years, dtype=int)
        amounts = np.where(years >= 0, np.asarray(view.net_per_child, dtype=float), 0.0)
        parts.append(pd.DataFrame({'year': years, 'amount': amounts}, index=ids))
        received = years >= 0
        within = received & (years <= horizon) & (amounts > 0)
        inheritance = {
            'within': float(within.mean()),
            'median_amount': float(np.median(amounts[within])) if within.any() else 0.0,
            'median_year': int(np.median(years[received])) if received.any() else None,
        }
    by_year = np.asarray(view.shortfall_by_year, dtype=float)
    rows, cols = np.nonzero(by_year)
    parts.append(pd.DataFrame({'year': cols, 'amount': -by_year[rows, cols]},
                              index=ids[rows]))
    inside = by_year[:, :horizon + 1].sum(axis=1)
    paid = inside > 0
    first = [int(np.flatnonzero(row)[0]) for row in by_year[paid, :horizon + 1]]
    cost = {
        'share': float(paid.mean()),
        'median_total': float(np.median(inside[paid])) if paid.any() else 0.0,
        'first_year': int(np.median(first)) if first else None,
        'beyond': float((by_year[:, horizon + 1:].sum(axis=1) > 0).mean()),
    }
    table = pd.concat(parts)
    table.index.name = 'scenario_id'
    return table, {'inheritance': inheritance, 'cost': cost}
