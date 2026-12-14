"""
Foyer représentatif d'une catégorie socioprofessionnelle (CSP), prêt pour le
budget du foyer (:mod:`household_budget`).

Un tirage donne, pour la CSP de la personne de référence :

1. son âge et le type de foyer (seul, couple, famille monoparentale), d'après
   le recensement 2023 (MEN5) ;
2. la taille du foyer, donc le nombre d'enfants, d'après le recensement 2023
   (MEN1) pour sa CSP ;
3. son revenu disponible : niveau de vie de la CSP (ERFS 2024,
   :func:`agent_profiles.sample_living_standard`) × unités de consommation ;
4. le revenu imposable qui, après impôt sur le revenu du régime, redonne ce
   revenu disponible ;
5. son épargne actuelle : taux d'épargne 2022 de sa CSP (Insee Focus n° 338)
   × revenu disponible ;
6. son patrimoine et la détention de chaque actif
   (:func:`agent_profiles.sample_wealth`, :func:`agent_profiles.sample_holdings`).

Chaque étape qui relie deux tableaux publiés repose sur une hypothèse, listée
dans ``KNOWN_GAPS``. Les retraités sont tirés par :mod:`agent_retiree`, comme
anciens actifs ; les inactifs ne sont pas tirés (voir ``INACTIVE_GAP``).
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from investment_calculator.modules import agent_profiles as ap
from investment_calculator.modules.consumption_units import ConsumptionScale
from investment_calculator.modules.household_budget import Earner
from investment_calculator.modules.household_tax import household_shares, income_tax_by_year
from investment_calculator.modules.retirement import (
    RetirementRules,
    median_replacement_rate,
    price_ratio,
)
from investment_calculator.tax_regime import TaxRegime

logger = logging.getLogger(__name__)

__all__ = [
    "INACTIVE_GAP", "KNOWN_GAPS", "AgentHousehold", "draw_household", "household_counts",
    "retirement_duration", "retirement_expenses_ratio", "saving_rate",
    "taxable_from_disposable",
]

# Lacune déclarée, citée telle quelle dans le papier. Les chiffres sont lus dans
# patrimoine_csp_2021.csv et detention_actifs_csp_2021.csv (CSP « inactif ») ;
# un test vérifie qu'ils y sont toujours.
INACTIVE_GAP = (
    "Inactifs n'ayant jamais travaillé (personne de référence) : exclus du modèle. Ils "
    "représentent 3,8 % des ménages (Insee Première n° 1899, 2021), avec un patrimoine net "
    "médian de 4 800 € (moyen 66 600 €) ; 3,4 % détiennent des valeurs mobilières et 16,9 % "
    "une assurance-vie. Aucun tableau public ne donne le niveau de vie des ménages dont la "
    "personne de référence est inactive (la fiche 1.15 de Revenus et patrimoine 2021 porte "
    "sur des individus, étudiants inclus), ni leur taux d'épargne (IF338) ni leurs "
    "préférences de cycle de vie (Cagetti 2003). Les résultats agrégés portent sur les "
    "autres ménages."
)

KNOWN_GAPS = [
    "Durée de retraite (retirement_duration) : espérance de vie du moment (quotients "
    "2023-2025 ajustés par CSP), pas de génération, donc sous-estimée pour les jeunes "
    "actifs ; dernier survivant du couple ; les deux adultes ont le même âge.",
    "Âge : aucun tableau public ne croise CSP et âge. Un actif reçoit l'âge d'une personne "
    "de référence de 25 à 64 ans tirée dans le recensement (MEN5), uniforme dans sa tranche ; "
    "le même tirage vaut pour toutes les CSP.",
    "Type de foyer : tiré selon l'âge (MEN5), parmi les foyers compatibles avec une personne "
    "de référence en emploi ; un foyer de plusieurs personnes sans famille est traité comme "
    "un adulte seul.",
    "Enfants : leur nombre est la taille du foyer (MEN1, selon la CSP) moins les adultes, "
    "et ils sont supposés mineurs, d'âge uniforme entre 0 et 17 ans. Les enfants majeurs "
    "vivant au foyer ne sont pas distingués.",
    "Revenu : le niveau de vie ERFS comprend prestations sociales et revenus du patrimoine. "
    "Le revenu imposable en est déduit en ajoutant seulement l'impôt sur le revenu ; "
    "prestations, CSG non déductible et abattements ne sont pas retranchés.",
    "Couple bi-actif : le revenu imposable est réparti à parts égales entre les deux adultes.",
    "Épargne : le taux de l'IF338 est au sens de la comptabilité nationale (loyers imputés "
    "des propriétaires dans le revenu et la consommation, remboursement du capital des "
    "emprunts compté en épargne). Il est appliqué tel quel au revenu disponible, sans "
    "loyer imputé ni crédit.",
    "Retraite (si des règles sont fournies) : naissance supposée au 1er juillet ; départ à "
    "l'âge légal arrondi à l'année supérieure, l'année suivante pour un actif qui l'a déjà "
    "atteint ; taux de remplacement médian DREES de sa tranche (voir retirement.KNOWN_GAPS). "
    "Sans règles fournies, aucun départ n'est tiré.",
    "Dépenses à la retraite (retirement_expenses_ratio) : le ratio est calé pour que "
    "l'épargne de la première année où tous les adultes sont retraités atteigne un taux "
    "publié (IF338, 65 ans ou plus : 8 %), puis gardé ensuite. Ce taux est une moyenne "
    "en coupe 2022 sur tous les 65 ans ou plus, pas la trajectoire d'un même foyer.",
    "Sexe des adultes : lu dans le type de foyer MEN5 ; un couple compte un homme et une "
    "femme ; pour un foyer sans famille, le taux de remplacement est la moyenne des taux "
    "des hommes et des femmes.",
    INACTIVE_GAP,
]

# Les niveaux de vie ERFS du fichier sont en euros 2024 constants.
INCOME_EURO_YEAR = 2024

# CSP du générateur -> groupe de l'Insee Focus n° 338, figure 3.
SAVINGS_GROUP = {
    "agriculteur": "Cadres, indépendants, chefs d'entreprise",
    "artisan_commercant": "Cadres, indépendants, chefs d'entreprise",
    "profession_liberale": "Cadres, indépendants, chefs d'entreprise",
    "cadre": "Cadres, indépendants, chefs d'entreprise",
    "profession_intermediaire": "Professions intermédiaires",
    "employe": "Employés",
    "ouvrier": "Ouvriers",
}

# Tranches d'âge MEN5 d'une personne de référence active : bornes incluses.
ACTIVE_AGE_BANDS = {"25 à 39 ans": (25, 39), "40 à 54 ans": (40, 54), "55 à 64 ans": (55, 64)}

# Type détaillé MEN5 -> (type, adultes, sexe de chaque adulte en emploi ; « ? » inconnu).
# Un couple sans aucun actif en emploi est exclu : la personne de référence
# d'une CSP active travaille.
HOUSEHOLD_TYPES = {
    "Homme vivant seul": ("seul", 1, ("M",)),
    "Femme vivant seule": ("seul", 1, ("F",)),
    "Plusieurs personnes ne comprenant aucune famille": ("seul", 1, ("?",)),
    "Famille principale monoparentale composée d'un homme avec enfant(s)":
        ("monoparental", 1, ("M",)),
    "Famille principale monoparentale composée d'une femme avec enfant(s)":
        ("monoparental", 1, ("F",)),
    "Famille principale composée d'un couple dont les deux membres sont  des 'actifs ayant "
    "un emploi'": ("couple", 2, ("M", "F")),
    "Famille principale composée d'un couple dont seul un homme est  un 'actif ayant un "
    "emploi'": ("couple", 2, ("M",)),
    "Famille principale composée d'un couple dont seule une femme est  un 'actif ayant un "
    "emploi'": ("couple", 2, ("F",)),
}

SIZE_COLUMNS = ("1 personne", "2 personnes", "3 personnes", "4 personnes", "5 personnes",
                "6 personnes ou plus")


@dataclass(frozen=True)
class AgentHousehold:
    """Un foyer tiré, avec ce qu'il faut pour :func:`household_budget.household_budget`."""

    csp: str
    age: int
    household_type: str
    adults: int
    child_ages: tuple[int, ...]
    consumption_units: float
    disposable_income: float
    earners: tuple[Earner, ...]
    current_savings: float
    net_wealth: float
    holdings: dict[str, bool]
    earner_sexes: tuple[str, ...] = ()


@lru_cache(maxsize=4)
def _census(data_dir: Path) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    men1 = pd.read_csv(data_dir / "menages_taille_csp_2023.csv")
    men5 = pd.read_csv(data_dir / "menages_type_age_2023.csv").set_index("household_type")
    savings = pd.read_csv(data_dir / "taux_epargne_2022.csv")
    return men1, men5, savings


def household_counts(data_dir: Path = ap.DATA_DIR) -> pd.Series:
    """
    Nombre de ménages par CSP de la personne de référence (RP 2023, MEN1),
    pour les CSP actives tirées par :func:`draw_household`.
    """
    men1, _, _ = _census(data_dir)
    counts = men1.groupby("csp")["Ensemble"].sum().astype(float)
    return counts.reindex(list(SAVINGS_GROUP))


def taxable_from_disposable(regime: TaxRegime, disposable: float, *, adults: int,
                            dependents: int) -> float:
    """
    Revenu imposable R tel que R − impôt sur le revenu(R) = ``disposable``.

    L'impôt croît moins vite que le revenu (taux marginal < 100 %) : la
    fonction est croissante et la bissection converge.
    """
    if disposable < 0:
        raise ValueError(f"Revenu disponible négatif ({disposable:,.0f} €) : rien à inverser.")
    shares = household_shares(regime, adults=adults, dependents=dependents)

    def net(r: float) -> float:
        return r - float(income_tax_by_year(regime, [r], [shares])[0])

    lo, hi = disposable, 2.0 * disposable + 1.0
    while net(hi) < disposable:
        hi *= 2.0
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if net(mid) < disposable:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _earner(taxable: float, sex: str, age: int, growth: float,
            rules: RetirementRules | None, reference_year: int | None) -> Earner:
    """Un adulte en emploi, avec son départ à la retraite si des règles sont fournies."""
    if rules is None:
        return Earner(taxable_income=taxable, annual_growth=growth)
    if reference_year is None:
        raise ValueError("Règles de retraite sans reference_year : donnez l'année de la "
                         "simulation pour dater la naissance des adultes.")
    legal = rules.legal_age(date(reference_year - age, 7, 1))
    years = max(1, math.ceil(legal - age))
    final_salary = taxable * (1 + growth) ** years
    monthly_2012 = final_salary / 12 / price_ratio(2012, INCOME_EURO_YEAR)
    if sex == "?":
        rate = 0.5 * (median_replacement_rate(monthly_2012, "F")
                      + median_replacement_rate(monthly_2012, "M"))
    else:
        rate = median_replacement_rate(monthly_2012, sex)
    return Earner(taxable_income=taxable, annual_growth=growth, retirement_year=years,
                  replacement_rate=rate)


def draw_household(csp: str, rng: np.random.Generator, regime: TaxRegime,
                   scale: ConsumptionScale, *, income_growth: float,
                   retirement: RetirementRules | None = None,
                   reference_year: int | None = None,
                   data_dir: Path = ap.DATA_DIR) -> AgentHousehold:
    """
    Tire un foyer dont la personne de référence est de la CSP ``csp``.

    Args:
        income_growth: évolution annuelle du revenu de chaque adulte, hypothèse
            de modélisation fournie par l'appelant (aucune donnée chargée ici ne
            la fixe).
        retirement: âge légal par date de naissance
            (:func:`retirement.load_retirement_rules`) ; s'il est donné, chaque
            adulte en emploi reçoit une année de départ et un taux de
            remplacement.
        reference_year: année de la simulation, requise avec ``retirement``
            pour dater la naissance.

    Raises:
        NotImplementedError: CSP de retraités (tirés par
            :func:`agent_retiree.draw_retiree`) ou d'inactifs (non tirés).
    """
    if csp not in SAVINGS_GROUP:
        raise NotImplementedError(
            f"CSP « {csp} » : draw_household tire les actifs ({', '.join(SAVINGS_GROUP)}). "
            "Pour les retraités, utilisez agent_retiree.draw_retiree ; les inactifs ne sont "
            "pas tirés, faute de source sur leur revenu."
        )
    data = ap.load_agent_data(data_dir)
    men1, men5, savings = _census(data_dir)

    # 1. Âge et type de foyer.
    bands = list(ACTIVE_AGE_BANDS)
    compatible = men5.loc[list(HOUSEHOLD_TYPES), bands]
    weights = compatible.to_numpy(dtype=float)
    cell = rng.choice(weights.size, p=(weights / weights.sum()).ravel())
    type_label = compatible.index[cell // len(bands)]
    low, high = ACTIVE_AGE_BANDS[bands[cell % len(bands)]]
    age = int(rng.integers(low, high + 1))
    kind, adults, sexes = HOUSEHOLD_TYPES[type_label]
    workers = len(sexes)

    # 2. Taille du foyer selon la CSP, compatible avec le type.
    sizes = men1[men1["csp"] == csp][list(SIZE_COLUMNS)].sum().to_numpy(dtype=float)
    allowed = np.arange(1, 7)
    # Un adulte seul vit seul ; une famille compte au moins deux personnes.
    allowed = np.array([1]) if kind == "seul" else allowed[allowed >= 2]
    p = sizes[allowed - 1] / sizes[allowed - 1].sum()
    size = int(rng.choice(allowed, p=p))
    children = size - adults
    oldest = max(0, min(17, age - 18))
    child_ages = tuple(int(a) for a in rng.integers(0, oldest + 1, size=children))

    # 3. Revenu disponible = niveau de vie × unités de consommation.
    units = scale.first_adult + (scale.other_person_from_threshold if adults == 2 else 0.0)
    units += sum(scale.child_weight(a) for a in child_ages)
    disposable = float(ap.sample_living_standard(csp, 1, rng, data)[0]) * units

    # 4. Revenu imposable, réparti entre les adultes en emploi.
    taxable = taxable_from_disposable(regime, disposable, adults=adults, dependents=children)
    earners = tuple(_earner(taxable / workers, sex, age, income_growth, retirement,
                            reference_year) for sex in sexes)

    # 5. Épargne actuelle.
    rates = savings[savings["dimension"] == "Catégorie socioprofessionnelle"]
    rate = float(rates.set_index("group").loc[SAVINGS_GROUP[csp], "net_saving_rate"]) / 100

    # 6. Patrimoine et détention.
    holdings = ap.sample_holdings(csp, 1, rng, data).iloc[0].astype(bool).to_dict()
    return AgentHousehold(
        csp=csp, age=age, household_type=kind, adults=adults, child_ages=child_ages,
        consumption_units=units, disposable_income=disposable, earners=earners,
        current_savings=rate * disposable,
        net_wealth=float(ap.sample_wealth(csp, 1, rng, data=data)[0]), holdings=holdings,
        earner_sexes=tuple(sexes),
    )


def retirement_duration(household: AgentHousehold, data: ap.AgentData | None = None) -> int:
    """
    Durée de la retraite du foyer, en années entières : espérance de vie, à
    son âge de départ, de l'adulte en emploi qui vivra le plus longtemps en
    moyenne (table de mortalité de la CSP, :func:`agent_profiles.csp_life_expectancy`).

    Sert de nombre de rachats annuels de l'assurance-vie (choix de seb du
    2026-12-14). Le dernier survivant est retenu : l'épargne du couple lui
    reste. Les adultes du foyer ont l'âge de la personne de référence, comme
    dans :func:`draw_household`.

    Raises:
        ValueError: aucun adulte en emploi n'a de départ à la retraite (tirage
            sans règles de retraite), ou sexes des adultes inconnus.
    """
    pairs = [(sex, e.retirement_year) for sex, e in zip(household.earner_sexes,
                                                         household.earners, strict=False)
             if e.retirement_year is not None]
    if not household.earner_sexes or not pairs:
        raise ValueError(
            "Durée de retraite incalculable : tirez le foyer avec draw_household(..., "
            "retirement=load_retirement_rules(), reference_year=...)."
        )
    years = [ap.csp_life_expectancy(household.csp, sex, household.age + int(year), data)
             for sex, year in pairs]
    return max(1, round(max(years)))


def saving_rate(dimension: str, group: str, *, data_dir: Path = ap.DATA_DIR) -> float:
    """
    Taux d'épargne 2022 de l'Insee Focus n° 338, en fraction du revenu disponible.

    Args:
        dimension, group: ligne du fichier ``taux_epargne_2022.csv``, par
            exemple ``("Âge", "65 ans ou plus")``.

    Raises:
        KeyError: ligne absente du fichier.
    """
    _, _, savings = _census(data_dir)
    rows = savings[(savings["dimension"] == dimension) & (savings["group"] == group)]
    if rows.empty:
        known = savings.loc[savings["dimension"] == dimension, "group"].tolist()
        raise KeyError(
            f"Taux d'épargne « {dimension} / {group} » absent de taux_epargne_2022.csv. "
            f"Groupes connus pour cette dimension : {known or 'aucun (dimension inconnue)'}."
        )
    return float(rows["net_saving_rate"].iloc[0]) / 100


def retirement_expenses_ratio(budget: pd.DataFrame, retired_from: int,
                              target_rate: float) -> float:
    """
    Ratio des dépenses à la retraite qui donne, l'année ``retired_from``, une
    épargne libre égale à ``target_rate`` du revenu après impôt.

    ``budget`` est le budget calculé sans ratio (dépenses constantes,
    ``retirement_expenses_ratio=None``). Le ratio se passe ensuite à
    :func:`household_budget.household_budget` : l'impôt ne dépendant pas des
    dépenses, l'épargne de l'année ``retired_from`` vaut alors exactement la
    cible.

    Raises:
        ValueError: année hors du budget, dépenses nulles cette année-là, ou
            ratio négatif (la cible demanderait des dépenses négatives).
    """
    if not 0 <= retired_from < len(budget):
        raise ValueError(
            f"Année de retraite {retired_from} hors du budget (0 à {len(budget) - 1}) : "
            "allongez l'horizon."
        )
    row = budget.iloc[retired_from]
    expenses = float(row["expenses"])
    if expenses <= 0:
        raise ValueError(
            f"Dépenses nulles l'année {retired_from} : aucun ratio ne peut caler l'épargne."
        )
    income = float(row["salaries"] + row["pensions"] - row["income_tax"]
                   + row["rental_income"] - row["property_charges"] - row["rental_social_tax"])
    ratio = 1 - (target_rate * income - float(row["free_savings"])) / expenses
    if ratio < 0:
        raise ValueError(
            f"Épargner {target_rate:.0%} de {income:,.0f} € l'année {retired_from} "
            f"demanderait des dépenses négatives (ratio {ratio:.2f}) : vérifiez la cible."
        )
    return ratio
