"""
Budget carbone du foyer : de la saisie à ce que l'écran affiche (ADR 0011).

La rubrique ``carbon`` de la saisie décrit le foyer (logement, voitures,
déplacements) ; la clé ``carbon`` d'un projet décrit ce qu'il y change. Ce
module les traduit pour le moteur, sans rien inventer : une réponse absente
reste absente, et le poste concerné est signalé comme une moyenne.

Il ne lit ni ne modifie aucun résultat financier.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

import numpy as np

from investment_calculator.carbon_factors import (
    CarbonFactors,
    list_carbon_factors,
    load_carbon_factors,
)
from investment_calculator.financed_emissions import (
    FinancedEmissions,
    list_financed_emissions,
    load_financed_emissions,
)
from investment_calculator.modules.household_footprint import (
    Car,
    Footprint,
    HomeEnergy,
    Household,
    Travel,
    household_footprint,
    per_person,
    reference_path,
)
from investment_calculator.modules.project_footprint import (
    AbatementCost,
    CarPurchase,
    HeatingChange,
    Project,
    Trip,
    abatement_cost,
    footprint_path,
    project_effect,
)
from investment_calculator.modules.savings_footprint import SavingsFootprint

__all__ = [
    "CARBON_KINDS",
    "PROJECT_KINDS",
    "SCREEN_GAPS",
    "CarbonOutlook",
    "GroupRow",
    "ProjectCarbon",
    "abatement_text",
    "carbon_outlook",
    "carbon_project",
    "factors_for",
    "household_from",
    "group_rows",
    "item_labels",
    "missing_answers",
    "savings_amounts",
    "savings_emissions_for",
]

KG_PER_TONNE = 1000

POWERS = {'petrol': "Essence", 'diesel': "Diesel", 'electric': "Électrique"}

# Ce qu'un projet peut changer à l'empreinte du foyer.
CARBON_KINDS = {
    'heating': "Il change l'énergie ou l'isolation de mon logement",
    'car': "J'achète une voiture",
    'trip': "Je voyage en avion",
}
# Effets proposés selon le modèle de projet ; un modèle absent n'en propose aucun.
PROJECT_KINDS: dict[str, tuple[str, ...]] = {
    'custom': ('heating', 'car', 'trip'),
    'one_off': ('trip', 'car', 'heating'),
    'upkeep': ('car',),
    'loan': ('car', 'heating'),
    'energy_works': ('heating',),
}

# Lacunes de la projection, en plus de celles des facteurs.
SCREEN_GAPS = [
    "Le nombre d'habitants, les kilomètres et les vols restent ceux d'aujourd'hui : ni le "
    "départ des enfants ni la retraite ne les modifient.",
    "Une voiture achetée est conservée jusqu'à la fin de la projection, même si vous prévoyez "
    "de la revendre ; le renouvellement des voitures n'est compté que si vous en faites un "
    "projet.",
]


def factors_for(country: str) -> CarbonFactors | None:
    """Facteurs validés les plus récents d'un pays, ou ``None`` s'il n'y en a pas."""
    candidates = [load_carbon_factors(i) for i in list_carbon_factors()]
    own = [f for f in candidates if f.document['country'] == country]
    return max(own, key=lambda f: f.id) if own else None


def item_labels(factors: CarbonFactors) -> dict[str, str]:
    """Nom affiché de chaque poste de l'empreinte."""
    fixed = {k: str(v['label']) for k, v in factors.document['fixed_items'].items()}
    return {
        'home_energy': "Chauffage, eau chaude et cuisson",
        'other_electricity': "Autres usages de l'électricité",
        'cars': "Voitures (usage)",
        'flights': "Avion",
        'public_transport': "Train et transports en commun",
        **fixed,
    }


def missing_answers(answers: Mapping[str, Any], labels: Mapping[str, str]) -> list[str]:
    """Libellés des réponses obligatoires laissées vides ; zéro est une réponse."""
    return [label for key, label in labels.items() if answers.get(key) in (None, "")]


def household_from(carbon: Mapping[str, Any]) -> Household:
    """
    Le foyer du moteur, depuis la rubrique ``carbon`` de la saisie.

    Raises:
        ValueError: valeur hors de son domaine, ou deux voitures du même nom.
    """
    names = [car['name'] for car in carbon['cars']]
    if len(set(names)) != len(names):
        raise ValueError(
            "Deux voitures portent le même nom : donnez-leur des noms différents, un projet "
            "désigne par son nom la voiture qu'il remplace."
        )
    return Household(
        residents=int(carbon['residents']),
        home=HomeEnergy(**carbon['home']),
        cars=tuple(_car(car) for car in carbon['cars']),
        travel=Travel(**carbon['travel']),
    )


def _car(row: Mapping[str, Any]) -> Car:
    return Car(power=row['power'], size=row['size'], annual_km=row['annual_km'],
               consumption_per_100km=row.get('consumption_per_100km'))


def carbon_project(row: Mapping[str, Any], carbon: Mapping[str, Any]) -> Project | None:
    """
    L'effet d'un projet saisi sur le foyer, ou ``None`` s'il n'est pas renseigné.

    Raises:
        ValueError: travaux sans consommation ni DPE alors que l'énergie ne change
            pas, voiture remplacée absente du foyer, réponse hors de son domaine.
    """
    change = row.get('carbon')
    if change is None:
        return None
    name, start = str(row['name']), int(row['start_year'])
    if change['kind'] == 'heating':
        home = household_from(carbon).home
        if (change['energy'] == home.energy and change.get('annual_kwh') is None
                and change.get('dpe') is None):
            # La moyenne nationale remplacerait la consommation actuelle : l'écart
            # affiché ne viendrait pas des travaux.
            raise ValueError(
                f"« {name} » garde la même énergie : saisissez la consommation ou la classe "
                "DPE attendue après travaux, sinon leur effet n'est pas calculable."
            )
        return HeatingChange(name, start, replace(
            home, energy=change['energy'], annual_kwh=change.get('annual_kwh'),
            dpe=change.get('dpe')))
    if change['kind'] == 'car':
        names = [car['name'] for car in carbon['cars']]
        replaced = change.get('replaces')
        if replaced is not None and replaced not in names:
            raise ValueError(
                f"« {name} » remplace la voiture « {replaced} », absente de la page Énergie : "
                "modifiez le projet pour choisir une voiture du foyer."
            )
        return CarPurchase(name, start, _car(change),
                           None if replaced is None else names.index(replaced),
                           bool(change['is_new']))
    if change['kind'] == 'trip':
        return Trip(name, start, change['short_haul_hours'], change['long_haul_hours'])
    raise ValueError(f"Effet carbone inconnu : {change['kind']!r}. Choisissez parmi "
                     f"{list(CARBON_KINDS)}.")


@dataclass(frozen=True)
class ProjectCarbon:
    """
    Effet d'un projet pris seul, en tonnes pour le foyer entier.

    ``first_year`` et ``yearly`` valent ``None`` au-delà de l'horizon.
    """

    name: str
    start_year: int
    first_year: float | None
    yearly: float | None
    total: float
    cost: AbatementCost | None
    estimated: bool


@dataclass(frozen=True)
class CarbonOutlook:
    """Ce que montre l'onglet Carbone ; trajectoires en tonnes par personne et par an."""

    footprint: Footprint
    residents: int
    years: list[int]
    without_projects: np.ndarray
    with_projects: np.ndarray
    reference_low: np.ndarray
    reference_high: np.ndarray
    projects: list[ProjectCarbon]
    uncounted: list[str]


def carbon_outlook(
    carbon: Mapping[str, Any],
    projects: Sequence[Mapping[str, Any]],
    *,
    first_year: int,
    n_years: int,
    factors: CarbonFactors,
) -> CarbonOutlook:
    """
    Trajectoire du foyer avec et sans ses projets, repère national et effet de
    chaque projet, sur ``n_years`` années à partir de ``first_year``.

    Raises:
        ValueError: saisie incohérente ; le message dit quoi corriger.
    """
    household = household_from(carbon)
    effects: list[tuple[Mapping[str, Any], Project]] = []
    uncounted = []
    for row in projects:
        project = carbon_project(row, carbon)
        if project is None:
            uncounted.append(str(row['name']))
        else:
            effects.append((row, project))

    def tonnes(path: np.ndarray) -> np.ndarray:
        return np.asarray([per_person(kg, household) / KG_PER_TONNE for kg in path])

    reference = reference_path(factors, first_year, n_years)
    return CarbonOutlook(
        footprint=household_footprint(household, factors),
        residents=household.residents,
        years=[first_year + k for k in range(n_years)],
        without_projects=tonnes(footprint_path(household, [], n_years, factors)),
        with_projects=tonnes(footprint_path(household, [p for _, p in effects], n_years, factors)),
        reference_low=reference['low'] / KG_PER_TONNE,
        reference_high=reference['high'] / KG_PER_TONNE,
        projects=[_project_carbon(row, p, household, n_years, factors) for row, p in effects],
        uncounted=uncounted,
    )


def _project_carbon(row: Mapping[str, Any], project: Project, household: Household,
                    n_years: int, factors: CarbonFactors) -> ProjectCarbon:
    effect = project_effect(household, project, n_years, factors) / KG_PER_TONNE
    start = project.start_year
    answers = row.get('answers') or {}
    cost = None
    # Seul ce modèle saisit le coût, l'économie annuelle et la durée de vie.
    if isinstance(project, HeatingChange) and row.get('template') == 'energy_works':
        cost = abatement_cost(household, project, factors, cost=answers['cost'],
                              annual_saving=answers['saving'],
                              lifetime_years=int(answers['years']))
    change = row['carbon']
    estimated = (
        (change['kind'] == 'heating'
         and (change.get('annual_kwh') is None or household.home.annual_kwh is None))
        or (change['kind'] == 'car' and change.get('consumption_per_100km') is None)
    )
    return ProjectCarbon(
        name=project.name, start_year=start,
        first_year=float(effect[start]) if start < n_years else None,
        yearly=float(effect[start + 1]) if start + 1 < n_years else None,
        total=float(effect.sum()), cost=cost, estimated=estimated,
    )


def abatement_text(cost: AbatementCost | None, euros: Any) -> str:
    """Le coût par tonne évitée en mots ; ``euros`` met un montant en forme."""
    if cost is None:
        return "Non calculé"
    if cost.euros_per_tonne is None:
        return str(cost.reason)
    if cost.euros_per_tonne < 0:
        return f"Gain de {euros(-cost.euros_per_tonne)} par tonne évitée"
    return f"{euros(cost.euros_per_tonne)} par tonne évitée"


# --- Épargne : émissions financées (ADR 0018) ------------------------------------------

# Une ligne de l'écran par groupe d'émetteurs ; deux lignes ne s'additionnent pas.
GROUP_LABELS = {
    'states': "États",
    'companies': "Entreprises",
    'real_estate': "Immobilier",
    'public_bank': "Caisse des Dépôts (Livret A)",
}
SCOPE3_MISSING = {'not_applicable': "Sans objet", 'not_published': "Non publié"}


def savings_emissions_for(catalog_id: str) -> FinancedEmissions | None:
    """Émissions financées validées les plus récentes d'un catalogue, ``None`` sans elles."""
    candidates = [load_financed_emissions(i) for i in list_financed_emissions()]
    own = [e for e in candidates if e.document['placement_catalog'] == catalog_id]
    return max(own, key=lambda e: e.id) if own else None


def savings_amounts(plan: Mapping[str, Any]) -> dict[str, float]:
    """
    Euros placés aujourd'hui, par placement : première année du plan, plus
    l'épargne existante, que le plan laisse dans ses placements.
    """
    # Moins d'un euro : reste numérique de l'optimiseur, comme dans « Vos placements ».
    first_year = plan['amounts'].iloc[0]
    amounts = {str(p): float(v) for p, v in first_year.items() if v >= 1.0}
    for holding in plan.get('existing_holdings', []):
        placement = holding['placement']
        amounts[placement] = amounts.get(placement, 0.0) + float(holding['value'])
    return amounts


@dataclass(frozen=True)
class GroupRow:
    """Un groupe d'émetteurs ; ``with_scope3_kg`` est un texte quand il n'y a pas de chiffre."""

    label: str
    euros: float
    direct_kg: float
    with_scope3_kg: float | str


def group_rows(footprint: SavingsFootprint) -> list[GroupRow]:
    """Une ligne par groupe d'émetteurs, du plus gros montant au plus petit."""
    rows = []
    for group in footprint.groups:
        shares = footprint.group(group)
        totals = [s.with_scope3_kg for s in shares if s.with_scope3_kg is not None]
        missing = [s for s in shares if s.with_scope3_kg is None]
        rows.append(GroupRow(
            label=GROUP_LABELS[group],
            euros=sum(s.euros for s in shares),
            direct_kg=sum(s.direct_kg for s in shares),
            # Une somme partielle passerait pour le total du groupe.
            with_scope3_kg=SCOPE3_MISSING[missing[0].scope3_status] if missing else sum(totals),
        ))
    return rows
