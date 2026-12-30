"""
Divorce ou séparation d'un couple marié ou pacsé, à une année choisie.

La projection reste celle d'une seule personne, l'adulte 1 du budget : avant
l'année ``d`` du divorce, le foyer est celui du couple ; à partir de ``d``, il ne
compte plus que l'adulte 1, ses enfants selon leur résidence, sa pension
alimentaire, son logement et sa part du patrimoine (ADR 0013).

**Partage de l'épargne.** Tout ce qui est placé avant ``d`` est linéaire dans les
versements : garder une part ``s`` de l'épargne à la date ``d`` revient, pour la
suite, à n'avoir versé que ``s`` de chaque euro d'avant. Le plan par tranches est
donc calculé sur la part de l'utilisateur (:attr:`Divorce.savings_factor`), sans
approcher les rendements : à répartition des placements donnée, il garde dans chaque
scénario ``s`` de la valeur atteinte, droit de partage déduit.

**Logement.** Sa valeur nette au divorce change d'un scénario à l'autre
(:func:`home_settlement`) : la médiane entre dans la courbe de capital, l'écart de
chaque scénario s'y ajoute scénario par scénario.

Les règles fiscales viennent du régime (section ``divorce``), validée à part :
sans validation, le calcul est refusé.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from investment_calculator.modules.consumption_units import ConsumptionScale, household_units
from investment_calculator.modules.household_budget import Earner, earner_income
from investment_calculator.modules.household_loans import Loan, loans_total
from investment_calculator.modules.household_tax import (
    care_home_tax_advantages,
    child_tax_advantages,
    household_shares,
    load_care_home_reduction,
)
from investment_calculator.tax_regime import TaxRegime

logger = logging.getLogger(__name__)

__all__ = [
    "DIVORCE_GAPS", "RESIDENCES", "Divorce", "DivorceRules", "budget_after_divorce",
    "buyout_loan", "home_settlement", "load_divorce_rules", "parse_divorce", "single_parent_shares",
    "single_parent_tax",
]

RESIDENCES = ("me", "shared", "other")
"""Résidence des enfants : chez l'utilisateur, alternée, chez l'autre parent."""

DIVORCE_GAPS = [
    "Divorce : le partage de l'épargne est supposé se faire sans vendre les placements ; "
    "l'impôt et les frais d'un retrait imposé par le partage (clôture d'un PEA, rachat "
    "d'une assurance-vie) ne sont pas comptés.",
    "Divorce : les frais d'avocat et de notaire, et l'indemnité de remboursement anticipé "
    "d'un crédit, ne sont pas comptés. Ajoutez-les comme un projet à la même date.",
    "Divorce : les projets payés à partir du divorce le sont en entier par vous, études des "
    "enfants comprises. Réduisez leur montant si l'autre parent y participe.",
    "Divorce : vous êtes supposé vivre seul ensuite (parent isolé pour l'impôt) ; une "
    "nouvelle union n'est pas modélisée.",
    "Divorce : vos dépenses courantes suivent les unités de consommation de votre nouveau "
    "foyer. Un enfant en résidence alternée y compte pour moitié, un enfant qui vit chez "
    "l'autre parent pour rien : le coût d'une chambre gardée ou de l'accueil n'y est pas.",
    "Divorce : votre épargne est placée comme si vous saviez déjà que vous n'en garderez "
    "que votre part. Les abattements d'une personne seule s'appliquent dès le début.",
]


@dataclass(frozen=True)
class DivorceRules:
    """Section ``divorce`` d'un régime fiscal (montants en euros d'aujourd'hui)."""

    validated_by: str | None
    partition_duty_rate: float
    shared_residence_factor: float
    extra_share: float
    shared_share_per_child: float
    first_full_share_cap: float
    support_deductible_in_shared_residence: bool
    adult_age: int
    adult_child_cap: float
    compensatory_rate: float
    compensatory_base_cap: float
    compensatory_refundable: bool


def load_divorce_rules(regime: TaxRegime, *, allow_unvalidated: bool = False) -> DivorceRules:
    """
    Lire les règles de divorce d'un régime.

    Raises:
        ValueError: le régime ne les décrit pas, ou personne ne les a validées
            et ``allow_unvalidated`` est faux.
    """
    section = regime.document.get("divorce")
    if section is None:
        raise ValueError(
            f"Le régime {regime.id} ne décrit pas le divorce : ajoutez une section "
            "« divorce » (voir tax_regimes/schema.json et l'ADR 0013)."
        )
    validated_by = section["validation"].get("validated_by")
    if not validated_by and not allow_unvalidated:
        raise ValueError(
            f"Les règles fiscales du divorce du régime {regime.id} ne sont pas validées : une "
            "valeur non validée ne doit pas atteindre un utilisateur. Faites relire la "
            "section « divorce » et ses sources, puis renseignez "
            "divorce.validation.validated_by ; d'ici là, retirez le divorce de la saisie."
        )
    parent, support = section["single_parent"], section["child_support"]
    payment = section["compensatory_payment"]
    return DivorceRules(
        validated_by=validated_by,
        partition_duty_rate=float(section["partition_duty_rate"]),
        shared_residence_factor=float(section["shared_residence_factor"]),
        extra_share=float(parent["extra_share"]),
        shared_share_per_child=float(parent["shared_residence_share_per_child"]),
        first_full_share_cap=float(parent["first_full_share_cap"]),
        support_deductible_in_shared_residence=bool(support["deductible_in_shared_residence"]),
        adult_age=int(support["adult_age"]),
        adult_child_cap=float(support["adult_child_cap"]),
        compensatory_rate=float(payment["reduction_rate"]),
        compensatory_base_cap=float(payment["base_cap"]),
        compensatory_refundable=bool(payment["refundable"]),
    )


@dataclass(frozen=True)
class Divorce:
    """
    Ce que l'utilisateur dit de son divorce. Montants en euros d'aujourd'hui.

    Attributes:
        year: première année vécue séparément (1 au plus tôt).
        savings_share: part de l'épargne et des placements qu'il garde.
        home_share: sa part de la valeur nette du logement du couple.
        keeps_home: il garde le logement et rachète la part de l'autre ; sinon
            le logement est vendu ou gardé par l'autre, et il touche sa part.
        rent: loyer annuel de son logement ensuite (0 s'il garde la maison).
        children_residence: une clé de :data:`RESIDENCES`.
        child_support: pension alimentaire annuelle par enfant à charge ; reçue
            si positive, versée si négative.
        compensatory_payment: prestation compensatoire en capital, l'année du
            divorce ; reçue si positive, versée si négative.
        loans_share: part des autres crédits qu'il continue de rembourser.
        buyout_rate, buyout_years: taux et durée du crédit qui finance le rachat
            du logement ; ``None`` : payé sur l'épargne.
    """

    year: int
    savings_share: float
    home_share: float
    keeps_home: bool
    rent: float
    children_residence: str
    child_support: float
    compensatory_payment: float
    loans_share: float
    buyout_rate: float | None = None
    buyout_years: int | None = None

    def __post_init__(self) -> None:
        if self.year < 1:
            raise ValueError(
                f"Divorce à l'année {self.year} : donnez une année à venir, 1 au plus tôt. "
                "Pour un divorce déjà prononcé, saisissez directement votre foyer actuel."
            )
        if not 0 < self.savings_share <= 1:
            raise ValueError(
                f"Part de l'épargne gardée de {self.savings_share:.0%} : saisissez une part "
                "supérieure à 0 %, 100 % au plus."
            )
        for label, value in (("du logement", self.home_share),
                             ("des autres crédits", self.loans_share)):
            if not 0 <= value <= 1:
                raise ValueError(f"Part {label} de {value:.0%} : saisissez une part entre "
                                 "0 et 100 %.")
        if not math.isfinite(self.rent) or self.rent < 0:
            raise ValueError(f"Loyer après le divorce de {self.rent} : saisissez un montant "
                             "positif ou nul.")
        if (self.buyout_rate is None) != (self.buyout_years is None):
            raise ValueError("Crédit de rachat du logement incomplet : donnez son taux et sa "
                             "durée, ou aucun des deux.")
        if self.buyout_rate is not None and self.buyout_years is not None:
            if self.buyout_rate < 0 or self.buyout_years < 1:
                raise ValueError(
                    f"Crédit de rachat à {self.buyout_rate:.1%} sur {self.buyout_years} an(s) : "
                    "saisissez un taux positif ou nul et au moins un an.")
            if not self.keeps_home:
                raise ValueError("Crédit de rachat sans rachat : il ne sert que si vous gardez "
                                 "le logement. Retirez-le.")
        if self.children_residence not in RESIDENCES:
            raise ValueError(f"Résidence des enfants « {self.children_residence} » inconnue : "
                             f"choisissez parmi {', '.join(RESIDENCES)}.")
        if not (math.isfinite(self.child_support) and math.isfinite(self.compensatory_payment)):
            raise ValueError("Pension alimentaire ou prestation compensatoire invalide : "
                             "saisissez un montant.")
        if ((self.children_residence == "me" and self.child_support < 0)
                or (self.children_residence == "other" and self.child_support > 0)):
            raise ValueError(
                "Pension alimentaire dans le mauvais sens : le parent chez qui les enfants "
                "vivent la reçoit, l'autre la verse. Corrigez la résidence ou la pension."
            )

    def savings_factor(self, rules: DivorceRules) -> float:
        """Part de l'épargne d'avant le divorce qui lui reste, droit de partage payé."""
        return self.savings_share * (1.0 - rules.partition_duty_rate)


def buyout_loan(divorce: Divorce, amount: float) -> Loan:
    """
    Crédit de ``amount`` euros qui finance le rachat du logement, première
    annuité l'année du divorce.
    """
    if divorce.buyout_rate is None or divorce.buyout_years is None:
        raise ValueError("Aucun crédit de rachat saisi pour ce divorce.")
    rate, years = divorce.buyout_rate, divorce.buyout_years
    payment = amount / years if rate == 0 else amount * rate / (1 - (1 + rate) ** -years)
    return Loan("Rachat de la part du logement", payment, rate, years)


def parse_divorce(row: Mapping[str, Any]) -> Divorce:
    """Divorce saisi dans l'application (rubrique ``divorce`` de la saisie)."""
    loan = row.get("buyout_loan") or {}
    return Divorce(
        year=int(row["year"]), savings_share=float(row["savings_share"]),
        home_share=float(row["home_share"]), keeps_home=bool(row["keeps_home"]),
        rent=float(row["rent"]), children_residence=str(row["children_residence"]),
        child_support=float(row["child_support"]),
        compensatory_payment=float(row["compensatory_payment"]),
        loans_share=float(row["loans_share"]),
        buyout_rate=float(loan["rate"]) if loan else None,
        buyout_years=int(loan["years"]) if loan else None,
    )


def single_parent_shares(
    regime: TaxRegime, rules: DivorceRules, *, children: int, residence: str
) -> float:
    """
    Parts du quotient familial dues aux enfants d'un parent qui vit seul, en
    plus de la sienne : parts de chaque enfant (réduites en résidence alternée)
    et part de plus du parent isolé.
    """
    if children == 0 or residence == "other":
        return 0.0
    ranks = household_shares(regime, adults=1, dependents=children).dependents
    if residence == "me":
        return ranks + rules.extra_share
    return (ranks * rules.shared_residence_factor
            + min(children * rules.shared_share_per_child, rules.extra_share))


def single_parent_tax(
    regime: TaxRegime, rules: DivorceRules, income: float, extra_shares: float
) -> float:
    """
    Impôt d'une personne seule avec ``extra_shares`` parts dues à ses enfants.

    L'avantage de ces parts est plafonné : jusqu'à une part entière par le
    plafond du parent isolé, en proportion ; au-delà par le plafond général du
    régime, par demi-part.
    """
    alone = regime.income_tax_due(income, shares=1.0)
    if extra_shares <= 0:
        return alone
    full = regime.income_tax_due(income, shares=1.0 + extra_shares)
    general = regime.document["income_tax"]["household_quotient"].get("cap_per_half_share")
    if general is None:
        return full
    cap = (min(extra_shares, 1.0) * rules.first_full_share_cap
           + max(extra_shares - 1.0, 0.0) * 2 * float(general))
    return max(full, alone - cap)


def _support_by_year(
    divorce: Divorce, rules: DivorceRules, regime: TaxRegime, ages: Sequence[int],
    end_age: int | None, horizon: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Pension alimentaire de chaque année (signée) et son effet sur le revenu imposable."""
    paid = np.zeros(horizon + 1)
    taxable = np.zeros(horizon + 1)
    if not divorce.child_support or end_age is None:
        return paid, taxable
    counted = (divorce.children_residence != "shared"
               or rules.support_deductible_in_shared_residence)
    for year in range(horizon + 1):
        for age_now in ages:
            age = age_now + year
            if not 0 <= age < end_age:
                continue
            paid[year] += divorce.child_support
            if counted:
                limit = (rules.adult_child_cap if age >= rules.adult_age
                         else abs(divorce.child_support))
                taxable[year] += math.copysign(min(abs(divorce.child_support), limit),
                                               divorce.child_support)
        if taxable[year] > 0:
            taxable[year] -= regime.pension_allowance(float(taxable[year]))
    return paid, taxable


def budget_after_divorce(
    couple: pd.DataFrame, regime: TaxRegime, rules: DivorceRules, divorce: Divorce,
    earner: Earner, *, scale: ConsumptionScale, couple_units_0: float,
    child_ages: Sequence[int], child_end_age: int | None, childcare_cost: float,
    home_loan: Loan | None, other_loans: Sequence[Loan], expenses_follow_income: bool,
    retirement_expenses_ratio: float | None, inflation: float,
    care_home_costs: Sequence[Sequence[float] | np.ndarray] = (),
) -> pd.DataFrame:
    """
    Budget année par année : celui du couple avant le divorce, puis celui de
    l'utilisateur seul.

    Args:
        couple: budget du couple sans divorce (:func:`household_budget.household_budget`),
            en euros de chaque année.
        earner: l'utilisateur, adulte 1 du budget.
        couple_units_0: unités de consommation du couple l'année 0, auxquelles
            correspondent les dépenses saisies.
        child_ages: âge de chaque enfant aujourd'hui, négatif s'il est à venir.
        care_home_costs: comme dans :func:`household_budget.household_budget`.

    Returns:
        Le tableau du couple, ses lignes remplacées à partir du divorce, avec une
        colonne ``child_support`` (pension alimentaire, versée si négative) déjà
        comptée dans ``free_savings``.

    Raises:
        ValueError: divorce hors de la projection, ou dépenses qui suivent un
            revenu nul.
    """
    horizon = len(couple) - 1
    if divorce.year >= horizon:
        raise ValueError(
            f"Divorce dans {divorce.year} ans pour une projection de {horizon} ans : "
            "choisissez une date antérieure à la fin de la projection, ou reculez l'âge "
            "« Projeter jusqu'à » de la page Profil."
        )
    level = (1 + inflation) ** np.arange(horizon + 1, dtype=float)
    real_salary, real_pension = earner_income(earner, horizon)
    support, support_taxable = _support_by_year(
        divorce, rules, regime, child_ages, child_end_age, horizon)
    # Impôt, seuils et avantages en euros d'aujourd'hui, comme dans household_budget.
    income = np.maximum(real_salary + real_pension + support_taxable, 0.0)
    at_home = [sum(1 for age in child_ages
                   if child_end_age is not None and 0 <= age + year < child_end_age)
               for year in range(horizon + 1)]
    tax = np.array([
        single_parent_tax(regime, rules, float(income[t]), single_parent_shares(
            regime, rules, children=at_home[t], residence=divorce.children_residence))
        for t in range(horizon + 1)
    ])
    presence = {"me": 1.0, "shared": rules.shared_residence_factor, "other": 0.0}[
        divorce.children_residence]
    reduction, credit = child_tax_advantages(
        regime, child_ages, end_age=child_end_age, horizon=horizon,
        childcare_cost=childcare_cost,
    )
    if presence < 1.0:
        # Plafonds et réductions partagés entre les parents ; frais supposés partagés.
        reduction, credit = reduction * presence, credit * presence
    paid = -min(divorce.compensatory_payment, 0.0)
    advantage = rules.compensatory_rate * min(paid, rules.compensatory_base_cap)
    (credit if rules.compensatory_refundable else reduction)[divorce.year] += advantage
    care_reduction = care_credit = np.zeros(horizon + 1)
    care_rule = load_care_home_reduction(regime) if care_home_costs else None
    if care_rule is not None:
        care_reduction, care_credit = care_home_tax_advantages(
            care_rule, care_home_costs, horizon=horizon)
    care_used = np.minimum(care_reduction, np.maximum(tax - reduction, 0.0)) + care_credit
    tax = np.maximum(tax - reduction - care_reduction, 0.0) - credit - care_credit

    schedule = loans_total(other_loans, horizon)
    payments = (schedule["interest"] + schedule["principal"]).to_numpy() * divorce.loans_share
    if divorce.keeps_home and home_loan is not None:
        own = loans_total([home_loan], horizon)
        payments = payments + (own["interest"] + own["principal"]).to_numpy()

    alone = household_units(scale, adults=1, child_ages=[], end_age=None, horizon=horizon)
    with_children = household_units(
        scale, adults=1, child_ages=child_ages, end_age=child_end_age, horizon=horizon)
    units = alone + presence * (with_children - alone)
    expenses = float(couple["expenses"].iloc[0]) * units / couple_units_0
    if expenses_follow_income:
        first = float(earner.taxable_income)
        if first <= 0:
            raise ValueError(
                "Dépenses qui suivent les revenus, avec un revenu nul aujourd'hui pour "
                "l'adulte 1 : après le divorce elles ne peuvent pas suivre les siens. "
                "Choisissez des dépenses constantes à la page Budget."
            )
        expenses = expenses * (real_salary + real_pension) / first
    retired = earner.retirement_year
    if retirement_expenses_ratio is not None and retired is not None:
        expenses[retired:] *= retirement_expenses_ratio

    rent = np.full(horizon + 1, divorce.rent)
    after = pd.DataFrame(0.0, index=couple.index, columns=[*couple.columns, "child_support"])
    after["salaries"] = real_salary * level
    after["pensions"] = real_pension * level
    after["income_tax"] = tax * level
    after["rent"] = rent * level
    after["loan_payments"] = payments
    after["expenses"] = expenses * level
    after["child_support"] = support * level
    after["care_home_reduction"] = care_used * level
    after["free_savings"] = (after["salaries"] + after["pensions"] + after["child_support"]
                             - after["income_tax"] - after["rent"] - after["loan_payments"]
                             - after["expenses"])
    table = couple.assign(child_support=0.0)
    table.loc[divorce.year:] = after.loc[divorce.year:, table.columns]
    return table


def home_settlement(
    net_values: np.ndarray, divorce: Divorce, rules: DivorceRules
) -> np.ndarray:
    """
    Somme que le partage du logement apporte (positive) ou coûte (négative) à
    l'utilisateur dans chaque scénario, droit de partage sur sa part compris.

    Args:
        net_values: valeur du logement moins capital restant dû l'année du
            divorce, par scénario.
    """
    values = np.asarray(net_values, dtype=float)
    duty = rules.partition_duty_rate * divorce.home_share * np.maximum(values, 0.0)
    if divorce.keeps_home:
        return np.asarray(-(1.0 - divorce.home_share) * values - duty)
    return np.asarray(divorce.home_share * values - duty)
