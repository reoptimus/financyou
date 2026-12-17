"""
Budget du foyer année par année : revenus, retraite, impôt, charges, dépenses
et épargne libre.

L'épargne libre d'une année est ce qui reste des revenus après l'impôt sur le
revenu, le loyer, les annuités de crédit et les dépenses courantes. C'est elle
qui alimente la courbe de capital (:mod:`household_cash_flow`).

Toutes les hypothèses sont saisies par l'utilisateur : évolution de chaque
salaire, année de départ à la retraite, taux de remplacement, épargne actuelle.
Les dépenses courantes ne sont pas demandées : comme dans le R, elles se
déduisent de l'épargne actuelle. Ce sont les revenus de l'année 0, moins
l'impôt, le loyer, les annuités et l'épargne déclarée. Elles restent ensuite
constantes, ou suivent les revenus d'activité et de pension si l'utilisateur
le choisit.

Équivalent R : les blocs revenus, dépenses et « Epargne libre hors projets »
de ``fct_chrono_flux.R``. La traduction fidèle est dans
``tests/reference_r/chrono_flux.py``. Pour un foyer sans enfant, le portage
donne les mêmes revenus, dépenses et épargne libre que le R. Il s'en écarte
sur deux points :

1. **Taux de remplacement saisi.** Le R le lit dans ``tab_retraite`` (par
   métier, avec une pente et un coefficient selon l'évolution du salaire). Ici,
   l'utilisateur saisit directement le taux de remplacement de chaque adulte.
2. **Impôt avec plafonnement.** L'impôt est celui de :mod:`household_tax`
   (plafonnement du quotient familial compris, absent du R).

Les biens loués nus (:mod:`rental_property`) ajoutent leurs loyers, leurs
charges, leurs annuités, leur apport et leur impôt (barème et prélèvements
sociaux sur le revenu foncier). Les dépenses courantes restent celles de la
situation actuelle, sans ces biens.

Les dépenses suivent la composition du foyer par les unités de consommation
(:mod:`consumption_units`), comme dans le R : un enfant qui naît, passe
14 ans ou quitte la charge du foyer les fait varier. Une naissance ou une
adoption à venir (:class:`FutureChild`) ajoute aussi une part fiscale pendant
ses années à charge.

Un temps partiel ou un congé (:class:`WorkChange`, projets « travail » des
prototypes R) réduit le salaire d'un adulte pendant une période, à la part
travaillée saisie par l'utilisateur. Les dépenses courantes restent déduites
de la situation déclarée, sans ces changements.

Dépenses qui suivent revenus et patrimoine (:class:`WealthDrivenExpenses`) :
au choix de l'utilisateur, les dépenses courantes suivent la règle du papier
FinancYou, ``C = a·Y + b·W`` (:mod:`benchmark_consumption`) : Y est le revenu
disponible de l'année (salaires et pensions moins impôt), W le capital
financier en début d'année, b la propension à consommer le patrimoine
(Arrondel, Lamarche et Savignac 2015) et a est calé pour redonner les
dépenses de l'année 0. W suit l'épargne libre du budget lui-même, d'où un
calcul année après année.

Limites déclarées (``KNOWN_GAPS``) : les prestations familiales ne sont pas
comptées. Les pensions alimentaires ne sont pas portées. Un temps partiel ou
un congé ne change ni la pension de retraite ni les allocations.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd

from investment_calculator.modules.benchmark_consumption import calibrate_income_propensity
from investment_calculator.modules.household_loans import Loan, loans_total
from investment_calculator.modules.household_tax import (
    care_home_tax_advantages,
    child_tax_advantages,
    income_tax_by_year,
    load_care_home_reduction,
    private_landlord_amortization,
    real_regime_rental_income,
    rental_social_tax,
    rental_taxable_income,
    shares_by_year,
)
from investment_calculator.modules.rental_property import (
    RentalProperty,
    in_current_euros,
    property_flows,
)
from investment_calculator.tax_regime import TaxRegime

logger = logging.getLogger(__name__)

__all__ = ["KNOWN_GAPS", "WEALTH_DRIVEN_GAPS", "Earner", "FutureChild",
           "WealthDrivenExpenses", "WorkChange", "earner_income", "household_budget"]

KNOWN_GAPS = [
    "Les prestations familiales (allocations, aides à la garde) ne sont pas comptées.",
    "Les pensions alimentaires versées ou reçues ne sont pas portées.",
    "Un temps partiel ou un congé réduit le salaire seulement : la pension de retraite "
    "reste calculée sur un salaire à temps plein, et les allocations (congé parental, "
    "chômage) ne sont pas comptées.",
]

WEALTH_DRIVEN_GAPS = [
    "Dépenses qui suivent revenus et patrimoine : le patrimoine W de la règle est le "
    "capital financier de la courbe du plan (épargne disponible, épargne libre cumulée, "
    "projets payés), revalorisé à l'inflation sans rendement réel. Le rendement réel des "
    "placements n'y entre pas : W, donc les dépenses, sont sous-estimés quand les "
    "placements battent l'inflation.",
    "Dépenses qui suivent revenus et patrimoine : la résidence principale et les biens "
    "loués ne comptent que pour le rang de patrimoine qui fixe b ; b ne s'applique ensuite "
    "qu'au capital financier, alors qu'Arrondel et al. (2015) l'estiment sur le patrimoine "
    "net total.",
    "Dépenses qui suivent revenus et patrimoine : b est lu une fois, au rang du patrimoine "
    "net d'aujourd'hui parmi les ménages (enquête Patrimoine 2021, euros de 2021), puis "
    "gardé constant ; l'estimation porte sur l'enquête 2010 et la consommation non durable.",
]


@dataclass(frozen=True)
class WealthDrivenExpenses:
    """
    Dépenses courantes qui suivent revenus et patrimoine : ``C = a·Y + b·W``.

    Attributes:
        wealth_propensity: b, propension à consommer le patrimoine
            (:func:`benchmark_consumption.wealth_propensity_by_rank`).
        initial_wealth: W de l'année 0, capital financier déjà disponible, en
            euros.
        wealth_outflows: sorties du capital de chaque année 0 à ``horizon``
            (projets payés), en euros de chaque année ; aucune si vide.
    """

    wealth_propensity: float
    initial_wealth: float
    wealth_outflows: tuple[float, ...] = ()

    def __post_init__(self) -> None:
        if not math.isfinite(self.wealth_propensity) or not 0 <= self.wealth_propensity <= 1:
            raise ValueError(
                f"Propension à consommer le patrimoine de {self.wealth_propensity} : donnez "
                "une valeur entre 0 et 1 (0,01 pour 1 % du patrimoine par an)."
            )
        if not math.isfinite(self.initial_wealth):
            raise ValueError(
                f"Patrimoine de départ invalide ({self.initial_wealth}) : saisissez un montant."
            )


@dataclass(frozen=True)
class WorkChange:
    """
    Temps partiel ou congé d'un adulte.

    Attributes:
        start_year: première année concernée (0 = cette année).
        years: nombre d'années concernées.
        worked_share: part du salaire perçue, saisie par l'utilisateur (0,8 pour
            un temps partiel à 80 %, 0 pour un congé sans solde).
    """

    start_year: int
    years: int
    worked_share: float

    def __post_init__(self) -> None:
        if self.start_year < 0 or self.years < 1:
            raise ValueError(
                f"Temps partiel ou congé à l'année {self.start_year} sur {self.years} an(s) : "
                "donnez une année à venir (0 = cette année) et au moins un an."
            )
        if not math.isfinite(self.worked_share) or not 0 <= self.worked_share <= 1:
            raise ValueError(
                f"Part travaillée de {self.worked_share} : saisissez une part entre 0 "
                "(congé sans solde) et 1 (temps plein), 0,8 pour 80 %."
            )


@dataclass(frozen=True)
class FutureChild:
    """
    Naissance ou adoption à venir (« agrandir la famille » des prototypes R).

    Son coût ne se saisit pas : il vient des unités de consommation du foyer
    (``consumption_units`` de :func:`household_budget`), qui suivent son âge.

    Attributes:
        arrival_year: année de l'arrivée, 1 au plus tôt ; un enfant déjà né se
            saisit par son âge.
        dependent_years: nombre d'années à charge, à partir de l'arrivée.
    """

    arrival_year: int
    dependent_years: int

    def __post_init__(self) -> None:
        if self.arrival_year < 1 or self.dependent_years < 1:
            raise ValueError(
                f"Enfant à venir à l'année {self.arrival_year}, à charge {self.dependent_years} "
                "an(s) : donnez une arrivée dans un an au moins (un enfant déjà né se saisit "
                "par son âge) et au moins un an à charge."
            )


@dataclass(frozen=True)
class Earner:
    """
    Un adulte du foyer et ses revenus.

    Attributes:
        taxable_income: revenu imposable annuel d'aujourd'hui, en euros.
        annual_growth: évolution annuelle de ce revenu (0,01 pour 1 %).
        retirement_year: année du départ à la retraite (0 = cette année), ou
            ``None`` s'il n'a pas lieu avant l'horizon.
        replacement_rate: pension / dernier revenu d'activité, saisi par
            l'utilisateur. Requis si ``retirement_year`` est donné.
        work_changes: temps partiels et congés à venir.
    """

    taxable_income: float
    annual_growth: float
    retirement_year: int | None = None
    replacement_rate: float | None = None
    work_changes: tuple[WorkChange, ...] = ()

    def __post_init__(self) -> None:
        if not math.isfinite(self.taxable_income) or self.taxable_income < 0:
            raise ValueError(
                f"Revenu imposable invalide ({self.taxable_income}) : saisissez un montant "
                "positif."
            )
        if not math.isfinite(self.annual_growth) or self.annual_growth <= -1:
            raise ValueError(
                f"Évolution annuelle invalide ({self.annual_growth}) : saisissez un taux "
                "supérieur à −100 %, 0,01 pour 1 %."
            )
        if self.retirement_year is not None:
            if self.retirement_year < 0:
                raise ValueError(
                    f"Retraite à l'année {self.retirement_year} : donnez une année à venir "
                    "(0 = cette année)."
                )
            if self.replacement_rate is None or not 0 <= self.replacement_rate:
                raise ValueError(
                    "Départ à la retraite sans taux de remplacement : saisissez la pension "
                    "attendue en part du dernier revenu (0,6 pour 60 %)."
                )


def earner_income(
    earner: Earner, horizon: int, *, with_changes: bool = True
) -> tuple[np.ndarray, np.ndarray]:
    """
    Revenus d'activité et pensions d'un adulte, années 0 à ``horizon``.

    La pension est fixée à la retraite : taux de remplacement × revenu
    d'activité qu'aurait eu l'adulte cette année-là à temps plein, puis
    constante. Avec ``with_changes``, le salaire de chaque année de temps
    partiel ou de congé est multiplié par la part travaillée.
    """
    years = np.arange(horizon + 1)
    salary = earner.taxable_income * (1 + earner.annual_growth) ** years
    pension = np.zeros(horizon + 1)
    retire = earner.retirement_year
    if retire is not None and retire <= horizon:
        assert earner.replacement_rate is not None
        pension[retire:] = salary[retire] * earner.replacement_rate
        salary[retire:] = 0.0
    if with_changes:
        for change in earner.work_changes:
            salary[change.start_year:change.start_year + change.years] *= change.worked_share
    return salary, pension


def household_budget(
    regime: TaxRegime,
    earners: Sequence[Earner],
    *,
    horizon: int,
    current_savings: float | None = None,
    current_expenses: float | None = None,
    rent: float,
    loans: Sequence[Loan] = (),
    dependent_years: Sequence[int] = (),
    future_children: Sequence[FutureChild] = (),
    consumption_units: Sequence[float] | None = None,
    child_ages: Sequence[int] = (),
    child_end_age: int | None = None,
    childcare_cost: float = 0.0,
    expenses_follow_income: bool,
    retirement_expenses_ratio: float | None = None,
    properties: Sequence[RentalProperty] = (),
    rental_regime: str = "micro_foncier",
    inflation: float = 0.0,
    care_home_costs: Sequence[Sequence[float] | np.ndarray] = (),
    wealth_driven: WealthDrivenExpenses | None = None,
) -> pd.DataFrame:
    """
    Budget du foyer, une ligne par année de 0 à ``horizon``.

    Args:
        regime: régime fiscal (barème, parts).
        earners: un ou deux adultes.
        current_expenses: dépenses courantes de l'année 0, en euros par an,
            hors impôt, loyer et crédits. L'épargne en découle.
        current_savings: à la place de ``current_expenses``, l'épargne de
            l'année 0, en euros par an : les dépenses courantes s'en déduisent.
            Il faut l'une ou l'autre, pas les deux.
        rent: loyer annuel versé, constant.
        loans: crédits en cours.
        dependent_years: pour chaque personne à charge, nombre d'années à charge.
        future_children: naissances ou adoptions à venir : une part fiscale de
            plus pendant leurs années à charge.
        consumption_units: unités de consommation du foyer, années 0 à
            ``horizon`` (:func:`consumption_units.household_units`) ; les
            dépenses de l'année 0 sont ramenées à une unité, puis multipliées
            par les unités de chaque année. Constantes si omises.
        child_ages, child_end_age, childcare_cost: âge de chaque enfant
            aujourd'hui (négatif s'il est à venir), âge de fin de charge et
            frais de garde annuels d'un jeune enfant : ils donnent les
            avantages fiscaux liés à l'âge
            (:func:`household_tax.child_tax_advantages`), déduits de l'impôt.
        expenses_follow_income: les dépenses suivent les revenus d'activité et
            de pension (sinon elles restent constantes).
        retirement_expenses_ratio: dépenses à la retraite rapportées aux
            dépenses d'avant, saisies par l'utilisateur (``None`` : inchangées).
            Elles s'appliquent dès que tous les adultes sont à la retraite ;
            chacun doit donc avoir une année de départ. Incompatible avec
            ``expenses_follow_income``, qui les fait déjà baisser avec la pension.
        properties: biens achetés à crédit pour être loués nus.
        care_home_costs: pour chaque personne du foyer hébergée en
            établissement, ses frais annuels de dépendance et d'hébergement,
            aides déduites, années 0 à ``horizon``, en euros d'aujourd'hui. Ils
            sont payés par un projet ; ici, ils n'ouvrent que la réduction
            d'impôt du régime (:func:`household_tax.care_home_tax_advantages`),
            comptée seulement si elle est validée.
        rental_regime: imposition de leurs loyers, ``"micro_foncier"``
            (:func:`household_tax.rental_taxable_income`) ou ``"real_regime"``
            (:func:`household_tax.real_regime_rental_income`, déficit foncier
            compris), au choix de l'utilisateur.
        inflation: inflation annuelle (hypothèses de marché). Les montants
            saisis sont alors en euros d'aujourd'hui et le budget est rendu en
            euros de chaque année (ADR 0005) : revenus, pensions, loyer,
            dépenses et biens suivent l'inflation, et l'évolution saisie de
            chaque revenu s'y ajoute ; les crédits restent fixes en euros ;
            barème, seuils et plafonds du régime sont revalorisés comme les prix.
            0 : aucun montant ne suit l'inflation.
        wealth_driven: les dépenses courantes suivent revenus et patrimoine
            (:class:`WealthDrivenExpenses`), à la place de dépenses constantes.
            Incompatible avec ``expenses_follow_income`` et
            ``retirement_expenses_ratio``. Les dépenses de l'année 0 restent
            celles de la situation déclarée ; ensuite
            ``dépenses_t = (a·Y_t + b·max(W_t, 0)) × unités_t / unités_0``, où
            Y_t = salaires + pensions − impôt et
            ``W_{t+1} = W_t·(1 + inflation) + épargne libre_t − sorties_t``.

    Returns:
        Colonnes ``salaries``, ``pensions``, ``income_tax`` (loyers compris),
        ``rent``, ``loan_payments`` (biens loués compris), ``expenses``,
        ``rental_income`` (loyers encaissés), ``property_charges``,
        ``rental_social_tax``, ``down_payments``, ``free_savings`` et
        ``care_home_reduction`` (part de l'impôt effacée par la réduction
        pour frais d'Ehpad, dans la limite de l'impôt dû ; déjà déduite de
        ``income_tax``). Avec ``wealth_driven``, aussi ``expense_wealth`` (W
        de chaque année, en début d'année).

    Raises:
        ValueError: nombre d'adultes autre que 1 ou 2, ni ou à la fois dépenses
            et épargne actuelles, dépenses négatives, ou épargne actuelle
            supérieure à ce qui reste des revenus.
    """
    if len(earners) not in (1, 2):
        raise ValueError(f"{len(earners)} adulte(s) : un foyer fiscal en compte 1 ou 2.")
    if horizon < 1:
        raise ValueError(f"Horizon de {horizon} an(s) : il faut au moins un an.")
    if (current_savings is None) == (current_expenses is None):
        raise ValueError(
            "Donnez soit les dépenses courantes actuelles (current_expenses), soit "
            "l'épargne actuelle (current_savings), dont les dépenses se déduisent."
        )
    retired_from = None
    if retirement_expenses_ratio is not None:
        if retirement_expenses_ratio < 0:
            raise ValueError(
                f"Dépenses à la retraite de {retirement_expenses_ratio:.0%} des dépenses "
                "actuelles : saisissez un pourcentage positif."
            )
        if expenses_follow_income:
            raise ValueError(
                "Dépenses à la retraite saisies alors que les dépenses suivent déjà les "
                "revenus (elles baissent avec la pension) : gardez l'un ou l'autre."
            )
        if any(e.retirement_year is None for e in earners):
            raise ValueError(
                "Dépenses à la retraite saisies sans année de départ pour chaque adulte : "
                "indiquez quand chacun part à la retraite."
            )
        retired_from = max(int(e.retirement_year or 0) for e in earners)
    if wealth_driven is not None:
        if expenses_follow_income or retirement_expenses_ratio is not None:
            raise ValueError(
                "Dépenses qui suivent revenus et patrimoine, avec des dépenses qui suivent "
                "les revenus ou des dépenses à la retraite saisies : gardez un seul choix."
            )
        if wealth_driven.wealth_outflows and len(wealth_driven.wealth_outflows) != horizon + 1:
            raise ValueError(
                f"{len(wealth_driven.wealth_outflows)} sorties du capital pour {horizon + 1} "
                "années : donnez une valeur par année, de 0 à l'horizon."
            )
    if current_expenses is not None and current_expenses < 0:
        raise ValueError(
            f"Dépenses courantes de {current_expenses:,.0f} € par an : saisissez un "
            "montant positif ou nul."
        )
    if not math.isfinite(inflation) or inflation <= -1:
        raise ValueError(
            f"Inflation de {inflation} : donnez un taux annuel supérieur à −100 %, "
            "0,025 pour 2,5 %."
        )
    # Indice des prix de chaque année : un montant d'aujourd'hui vaut
    # ``level[t]`` euros de l'année t. Les seuils du régime s'appliquent aux
    # montants ramenés en euros d'aujourd'hui (divisés par ``level``).
    level = (1 + inflation) ** np.arange(horizon + 1, dtype=float)
    incomes = [earner_income(e, horizon) for e in earners]
    salaries = np.asarray(sum(s for s, _ in incomes), dtype=float) * level
    pensions = np.asarray(sum(p for _, p in incomes), dtype=float) * level
    taxable = salaries + pensions
    # Situation déclarée, sans temps partiel ni congé : elle fixe les dépenses.
    declared = [earner_income(e, horizon, with_changes=False) for e in earners]
    declared_taxable = np.asarray(sum(s + p for s, p in declared), dtype=float) * level
    shares = shares_by_year(
        regime, adults=len(earners),
        dependent_years=[*dependent_years, *(c.dependent_years for c in future_children)],
        dependent_from=[0] * len(dependent_years) + [c.arrival_year for c in future_children],
        horizon=horizon,
    )
    tax = income_tax_by_year(regime, (taxable / level).tolist(), shares) * level
    schedule = loans_total(loans, horizon)
    payments = (schedule["interest"] + schedule["principal"]).to_numpy()
    rent_paid = float(rent) * level

    # Les dépenses viennent de la situation déclarée, sans les biens à acheter,
    # les temps partiels et congés, ni les enfants à venir.
    declared_shares = shares_by_year(
        regime, adults=len(earners), dependent_years=dependent_years, horizon=0
    )
    reduction, credit = child_tax_advantages(
        regime, child_ages, end_age=child_end_age, horizon=horizon,
        childcare_cost=childcare_cost,
    )
    reduction, credit = reduction * level, credit * level
    declared_tax_0 = income_tax_by_year(regime, [float(declared_taxable[0])], declared_shares)[0]
    # Les enfants déjà nés ouvrent leurs avantages dès l'année 0.
    declared_tax_0 = max(declared_tax_0 - reduction[0], 0.0) - credit[0]
    if current_expenses is not None:
        expenses_0 = float(current_expenses)
    else:
        expenses_0 = (declared_taxable[0] - declared_tax_0 - rent_paid[0] - payments[0]
                      - current_savings)
        if expenses_0 < 0:
            raise ValueError(
                f"Épargne de {current_savings:,.0f} € par an pour "
                f"{declared_taxable[0] - declared_tax_0:,.0f} € de "
                f"revenus après impôt, {rent_paid[0] + payments[0]:,.0f} € de loyer et "
                "d'annuités : les dépenses seraient négatives. Vérifiez l'épargne et les revenus."
            )
    if expenses_follow_income:
        if declared_taxable[0] <= 0:
            raise ValueError(
                "Aucun revenu à l'année 0 : les dépenses ne peuvent pas suivre les revenus. "
                "Choisissez des dépenses constantes."
            )
        expenses = expenses_0 * taxable / declared_taxable[0]
    else:
        expenses = expenses_0 * level
    unit_ratio = np.ones(horizon + 1)
    if consumption_units is not None:
        units = np.asarray(consumption_units, dtype=float)
        if units.shape != (horizon + 1,) or not (units > 0).all():
            raise ValueError(
                f"{units.size} unités de consommation pour {horizon + 1} années : donnez "
                "une valeur positive par année, de 0 à l'horizon."
            )
        unit_ratio = units / units[0]
        expenses = expenses * unit_ratio
    if retired_from is not None and retired_from <= horizon:
        expenses = np.asarray(expenses, dtype=float).copy()
        expenses[retired_from:] *= retirement_expenses_ratio
    if inflation:
        properties = [in_current_euros(p, inflation) for p in properties]
    flows = [property_flows(p, horizon) for p in properties]
    zero = np.zeros(horizon + 1)
    rental = sum((f["collected_rent"].to_numpy() for f in flows), zero)
    charges = sum((f["charges"].to_numpy() for f in flows), zero)
    down = sum((f["down_payment"].to_numpy() for f in flows), zero)
    social = zero
    if flows:
        if rental_regime == "micro_foncier" and any(p.landlord_status for p in properties):
            raise ValueError(
                "Statut du bailleur privé au micro-foncier : l'amortissement ne se déduit "
                "qu'au régime réel. Choisissez le régime réel, ou retirez le statut du bien."
            )
        if rental_regime == "micro_foncier":
            rental_taxable = rental_taxable_income(
                regime, [(f["collected_rent"].to_numpy() / level).tolist() for f in flows]
            ) * level
            rental_social_base = rental_taxable
        elif rental_regime == "real_regime":
            interest = sum((f["interest"].to_numpy() for f in flows), zero)
            amortization = private_landlord_amortization(
                regime, properties, [f["collected_rent"].tolist() for f in flows],
                price_level=level,
            )
            real_taxable, real_social_base = real_regime_rental_income(
                regime, (rental / level).tolist(), (charges / level).tolist(),
                (interest / level).tolist(), (amortization / level).tolist(),
            )
            rental_taxable = np.asarray(real_taxable) * level
            rental_social_base = np.asarray(real_social_base) * level
        else:
            raise ValueError(
                f"Régime des loyers « {rental_regime} » inconnu : choisissez "
                "micro_foncier ou real_regime."
            )
        # Un déficit foncier ne rend pas le revenu imposable négatif.
        base = np.maximum(taxable + rental_taxable, 0.0)
        tax = income_tax_by_year(regime, (base / level).tolist(), shares) * level
        social = rental_social_tax(regime, rental_social_base.tolist())
        payments = payments + sum(
            (f["interest"].to_numpy() + f["principal"].to_numpy() for f in flows), zero
        )
    care_reduction = care_credit = zero
    rule = load_care_home_reduction(regime) if care_home_costs else None
    if rule is not None:
        care_reduction, care_credit = care_home_tax_advantages(
            rule, care_home_costs, horizon=horizon
        )
        care_reduction, care_credit = care_reduction * level, care_credit * level
    # Une réduction ne fait qu'annuler l'impôt ; un crédit est restitué au-delà.
    # Les avantages liés aux enfants passent avant la réduction pour l'Ehpad.
    care_used = np.minimum(care_reduction, np.maximum(tax - reduction, 0.0)) + care_credit
    tax = np.maximum(tax - reduction - care_reduction, 0.0) - credit - care_credit
    before_expenses = taxable - tax - rent_paid - payments + rental - charges - social - down
    wealth = None
    if wealth_driven is not None:
        expenses, wealth = _wealth_driven_expenses(
            wealth_driven, expenses_0=expenses_0,
            declared_income_0=float(declared_taxable[0] - declared_tax_0),
            disposable=taxable - tax, before_expenses=before_expenses,
            unit_ratio=unit_ratio, inflation=inflation,
        )
    free = before_expenses - expenses
    if (free < 0).any():
        logger.warning(
            "Épargne libre négative aux années %s : le foyer puise dans son capital.",
            np.flatnonzero(free < 0).tolist(),
        )
    columns = {
        "salaries": salaries, "pensions": pensions, "income_tax": tax,
        "rent": rent_paid, "loan_payments": payments, "expenses": expenses,
        "rental_income": rental, "property_charges": charges,
        "rental_social_tax": social, "down_payments": down, "free_savings": free,
        "care_home_reduction": care_used,
    }
    if wealth is not None:
        columns["expense_wealth"] = wealth
    return pd.DataFrame(columns, index=pd.RangeIndex(horizon + 1, name="year"))


def _wealth_driven_expenses(
    rule: WealthDrivenExpenses, *, expenses_0: float, declared_income_0: float,
    disposable: np.ndarray, before_expenses: np.ndarray, unit_ratio: np.ndarray,
    inflation: float,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Dépenses ``(a·Y_t + b·max(W_t, 0)) × unités_t / unités_0`` et patrimoine W.

    a est calé sur la situation déclarée de l'année 0 : a·Y_0 + b·W_0 redonne
    ses dépenses courantes. W avance avec l'épargne libre qu'il produit lui-même.

    Raises:
        ValueError: revenu de l'année 0 nul, ou a hors de [0, 1] (le patrimoine
            seul justifierait plus que les dépenses déclarées).
    """
    b = rule.wealth_propensity
    try:
        a = calibrate_income_propensity(declared_income_0, declared_income_0 - expenses_0,
                                        rule.initial_wealth, b)
    except ValueError as error:
        raise ValueError(
            f"Dépenses qui suivent revenus et patrimoine impossibles à caler : {error} "
            "Choisissez plutôt des dépenses constantes ou qui suivent les revenus."
        ) from error
    n = len(disposable)
    outflows = (np.asarray(rule.wealth_outflows, dtype=float) if rule.wealth_outflows
                else np.zeros(n))
    expenses = np.empty(n)
    wealth = np.empty(n)
    w = float(rule.initial_wealth)
    for t in range(n):
        wealth[t] = w
        expenses[t] = (a * disposable[t] + b * max(w, 0.0)) * unit_ratio[t]
        w = w * (1 + inflation) + before_expenses[t] - expenses[t] - outflows[t]
    return expenses, wealth
