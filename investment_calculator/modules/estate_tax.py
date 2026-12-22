"""
Droits de succession et assurance-vie au décès (ADR 0007).

Ce module calcule ce que chaque enfant reçoit, net de droits, au décès d'un
parent : la part de la succession, taxée au barème en ligne directe après
l'abattement par enfant, et le capital d'assurance-vie, qui suit son propre
régime selon l'âge de l'assuré au versement des primes.

Tous les taux, seuils et abattements viennent de la section ``inheritance``
du régime fiscal (ADR 0001). Cette section se valide à part : tant que
``inheritance.validation.validated_by`` est vide, le calcul est refusé, sauf
``allow_unvalidated=True`` (tests et démonstrations).

Les donations d'un parent à un enfant (:func:`gift_tax`) suivent le même
barème et partagent le même abattement : une donation de moins de
``inheritance.donations.recall_years`` ans consomme l'abattement et les
premières tranches de la transmission suivante (rappel fiscal). Le don familial
de sommes d'argent a en plus sa propre exonération. Ces règles se valident à
part (``inheritance.donations.validation``).

Ce que le calcul suppose est listé dans :data:`KNOWN_GAPS`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from investment_calculator.tax_regime import TaxRegime, TaxRegimeError, apply_brackets, load_regime

logger = logging.getLogger(__name__)

__all__ = [
    "KNOWN_GAPS",
    "ChildInheritance",
    "DeathSocialContributions",
    "DonationRules",
    "GiftTax",
    "InheritanceRules",
    "Inheritance",
    "OtherHeirRules",
    "gift_tax",
    "inheritance_by_child",
    "load_death_social_contributions",
    "load_donation_rules",
    "load_inheritance_rules",
    "load_other_heir_rules",
]

KNOWN_GAPS = [
    "Héritiers : les enfants seuls, à parts égales, aussi bénéficiaires à parts égales de "
    "l'assurance-vie. Pas de conjoint survivant (décès du dernier parent), pas de "
    "testament, pas de représentation par les petits-enfants.",
    "Un seul parent décédé : son abattement par enfant s'applique une fois. Pour un couple, "
    "le patrimoine commun se transmet en deux successions, chacune avec son abattement ; "
    "ce partage n'est pas encore modélisé.",
    "Rappel des donations antérieures (CGI art. 784) : seul le montant taxable des "
    "donations de moins de quinze ans est rappelé (argument prior_gifts) ; zéro par "
    "défaut, l'abattement par enfant est alors entier. Qui donne, quand et combien "
    "n'est pas modélisé ici.",
    "Frais de notaire, d'obsèques et dettes du défunt non déduits : la succession saisie "
    "est supposée nette.",
]


@dataclass(frozen=True)
class DeathSocialContributions:
    """Prélèvements sociaux dus au décès sur les gains de certaines enveloppes."""

    validated_by: str | None
    wrappers: tuple[str, ...]
    rates: dict[str, float]

    def on_gains(self, wrapper: str, value: Any, basis: Any) -> Any:
        """Prélèvements dus sur les gains (valeur moins prix de revient, plancher nul)."""
        if wrapper not in self.wrappers:
            return 0.0 * value
        gain = value - basis
        return self.rates[wrapper] * (gain * (gain > 0))


def load_death_social_contributions(
    regime: TaxRegime | None = None,
) -> DeathSocialContributions | None:
    """
    Prélèvements sociaux dus au décès (``inheritance.social_contributions_at_death``),
    au taux social de chaque enveloppe.

    Returns:
        ``None`` si le régime ne les décrit pas ou s'ils ne sont pas validés :
        ils ne sont alors pas comptés, et la lacune se déclare.
    """
    regime = regime if regime is not None else load_regime("FR")
    section = regime.document.get("inheritance", {}).get("social_contributions_at_death")
    if section is None:
        return None
    validated_by = section["validation"].get("validated_by")
    if not validated_by:
        logger.info("Prélèvements sociaux au décès du régime %s non validés : non comptés",
                    regime.id)
        return None
    return DeathSocialContributions(
        validated_by=str(validated_by),
        wrappers=tuple(str(w) for w in section["wrappers"]),
        rates={str(w): _wrapper_social_rate(regime, str(w)) for w in section["wrappers"]},
    )


def _wrapper_social_rate(regime: TaxRegime, wrapper: str) -> float:
    """
    Taux social d'une enveloppe, lu dans ses règles de retrait : en France, 17,2 %
    sur l'assurance-vie, 18,6 % sur le PEA depuis la LFSS 2026.

    Raises:
        TaxRegimeError: les règles de l'enveloppe ne s'accordent pas sur un taux.
    """
    rates = {regime.resolve_social_rate(rule)
             for rule in regime.wrapper(wrapper).get("withdrawal_rules") or []}
    if len(rates) != 1:
        raise TaxRegimeError(
            f"Prélèvements sociaux au décès : les règles de retrait de {wrapper!r} "
            f"donnent {sorted(rates)} comme taux social, au lieu d'un seul. Donnez à "
            "toutes ses règles le même social_rate dans le régime."
        )
    return rates.pop()


@dataclass(frozen=True)
class InheritanceRules:
    """Règles de transmission lues dans la section ``inheritance`` d'un régime."""

    regime_id: str
    validated_by: str | None
    spouse_exempt: bool
    allowance_per_child: float
    direct_line_brackets: list[dict[str, Any]]
    life_insurance_age_limit: int
    before_limit_allowance: float
    before_limit_brackets: list[dict[str, Any]]
    after_limit_allowance_total: float
    after_limit_gains_exempt: bool
    after_limit_taxed_with_estate: bool


def load_inheritance_rules(
    regime: TaxRegime | None = None, *, allow_unvalidated: bool = False
) -> InheritanceRules:
    """
    Lire les règles de transmission d'un régime (par défaut, le régime français
    le plus récent).

    Raises:
        ValueError: le régime n'a pas de section ``inheritance``, ou elle n'est
            pas validée et ``allow_unvalidated`` est faux.
    """
    regime = regime if regime is not None else load_regime("FR")
    section = regime.document.get("inheritance")
    if section is None:
        raise ValueError(
            f"Le régime {regime.id} ne décrit pas les successions : ajoutez une section "
            "« inheritance » (voir tax_regimes/schema.json et l'ADR 0007)."
        )
    validated_by = section["validation"].get("validated_by")
    if not validated_by and not allow_unvalidated:
        raise ValueError(
            f"Les règles de succession du régime {regime.id} ne sont pas validées : une "
            "valeur non validée ne doit pas atteindre un utilisateur. Faites relire la "
            "section « inheritance » et ses sources, puis renseignez "
            "inheritance.validation.validated_by."
        )
    life = section["life_insurance"]
    before, after = life["premiums_before_limit"], life["premiums_after_limit"]
    return InheritanceRules(
        regime_id=regime.id,
        validated_by=validated_by,
        spouse_exempt=bool(section["spouse_exempt"]),
        allowance_per_child=float(section["direct_line"]["allowance_per_child"]),
        direct_line_brackets=list(section["direct_line"]["brackets"]),
        life_insurance_age_limit=int(life["age_limit"]),
        before_limit_allowance=float(before["allowance_per_beneficiary"]),
        before_limit_brackets=list(before["brackets"]),
        after_limit_allowance_total=float(after["allowance_total"]),
        after_limit_gains_exempt=bool(after["gains_exempt"]),
        after_limit_taxed_with_estate=bool(after["taxed_with_estate"]),
    )


@dataclass(frozen=True)
class OtherHeirRules:
    """Droits d'un héritier hors ligne directe, pour un lien de parenté."""

    relation: str
    validated_by: str | None
    allowance_per_heir: float
    brackets: list[dict[str, Any]]


def load_other_heir_rules(
    relation: str, regime: TaxRegime | None = None, *, allow_unvalidated: bool = False
) -> OtherHeirRules:
    """
    Lire l'abattement et le barème d'un lien de parenté hors ligne directe
    (``inheritance.other_heirs.relations``), par exemple ``"nephews_nieces"``.

    Raises:
        ValueError: section absente, lien inconnu, ou valeurs non validées et
            ``allow_unvalidated`` faux.
    """
    regime = regime if regime is not None else load_regime("FR")
    section = regime.document.get("inheritance", {}).get("other_heirs")
    if section is None:
        raise ValueError(
            f"Le régime {regime.id} ne décrit pas les héritiers hors ligne directe : ajoutez "
            "inheritance.other_heirs (voir tax_regimes/schema.json)."
        )
    relations = section["relations"]
    if relation not in relations:
        raise ValueError(
            f"Lien {relation!r} absent de inheritance.other_heirs du régime {regime.id} : "
            f"liens décrits {sorted(relations)}."
        )
    validated_by = section["validation"].get("validated_by")
    if not validated_by and not allow_unvalidated:
        raise ValueError(
            f"Les droits hors ligne directe du régime {regime.id} ne sont pas validés : une "
            "valeur non validée ne doit pas atteindre un utilisateur. Faites relire "
            "inheritance.other_heirs et ses sources, puis renseignez "
            "inheritance.other_heirs.validation.validated_by."
        )
    rule = relations[relation]
    return OtherHeirRules(relation=relation, validated_by=validated_by,
                          allowance_per_heir=float(rule["allowance_per_heir"]),
                          brackets=list(rule["brackets"]))


@dataclass(frozen=True)
class DonationRules:
    """Règles des donations en ligne directe (``inheritance.donations``)."""

    validated_by: str | None
    recall_years: int
    cash_gift_allowance: float
    cash_gift_donor_age_below: int
    cash_gift_beneficiary_min_age: int
    cash_gift_renewal_years: int


def load_donation_rules(
    regime: TaxRegime | None = None, *, allow_unvalidated: bool = False
) -> DonationRules:
    """
    Lire les règles des donations d'un régime (``inheritance.donations``).

    Raises:
        ValueError: section absente, ou valeurs non validées et
            ``allow_unvalidated`` faux.
    """
    regime = regime if regime is not None else load_regime("FR")
    section = regime.document.get("inheritance", {}).get("donations")
    if section is None:
        raise ValueError(
            f"Le régime {regime.id} ne décrit pas les donations : ajoutez "
            "inheritance.donations (voir tax_regimes/schema.json)."
        )
    validated_by = section["validation"].get("validated_by")
    if not validated_by and not allow_unvalidated:
        raise ValueError(
            f"Les règles des donations du régime {regime.id} ne sont pas validées : une "
            "valeur non validée ne doit pas atteindre un utilisateur. Faites relire "
            "inheritance.donations et ses sources, puis renseignez "
            "inheritance.donations.validation.validated_by."
        )
    cash = section["cash_gift"]
    return DonationRules(
        validated_by=validated_by,
        recall_years=int(section["recall_years"]),
        cash_gift_allowance=float(cash["allowance_per_donor_beneficiary"]),
        cash_gift_donor_age_below=int(cash["donor_age_below"]),
        cash_gift_beneficiary_min_age=int(cash["beneficiary_min_age"]),
        cash_gift_renewal_years=int(cash["renewal_years"]),
    )


def _recalled_duties(amount: float, prior: float, rules: InheritanceRules) -> float:
    """
    Droits en ligne directe sur ``amount`` quand ``prior`` (donations rappelées)
    a déjà consommé l'abattement et les premières tranches du barème.
    """
    allowance = rules.allowance_per_child
    brackets = rules.direct_line_brackets
    return apply_brackets(prior + amount - allowance, brackets) - apply_brackets(
        prior - allowance, brackets)


@dataclass(frozen=True)
class GiftTax:
    """Une donation d'un parent à un enfant, en euros."""

    amount: float
    cash_gift_exempt: float
    """Part exonérée au titre du don familial de sommes d'argent."""
    recalled: float
    """Part à rappeler dans les transmissions des ``recall_years`` années suivantes."""
    duties: float

    @property
    def net(self) -> float:
        return self.amount - self.duties


def gift_tax(
    amount: float,
    *,
    rules: InheritanceRules,
    donation_rules: DonationRules,
    prior_gifts: float = 0.0,
    cash: bool = False,
    donor_age: int | None = None,
    beneficiary_age: int | None = None,
    prior_cash_exempt: float = 0.0,
) -> GiftTax:
    """
    Droits d'une donation d'un parent à un enfant.

    Args:
        amount: montant donné.
        rules: barème et abattement en ligne directe, voir :func:`load_inheritance_rules`.
        donation_rules: voir :func:`load_donation_rules`.
        prior_gifts: montant rappelé (``GiftTax.recalled``) des donations du même
            parent au même enfant depuis moins de ``recall_years`` ans.
        cash: don d'une somme d'argent, candidat à l'exonération du don familial.
        donor_age, beneficiary_age: âges au jour du don, exigés si ``cash``.
        prior_cash_exempt: exonération du don familial déjà utilisée entre eux
            depuis moins de ``cash_gift_renewal_years`` ans.

    Raises:
        ValueError: montant négatif, ou âges manquants pour un don d'argent.
    """
    values = {"amount": amount, "prior_gifts": prior_gifts,
              "prior_cash_exempt": prior_cash_exempt}
    negative = [name for name, value in values.items() if value < 0]
    if negative:
        raise ValueError(
            f"Montant négatif pour {', '.join(negative)} : saisissez des montants positifs "
            "ou nuls."
        )
    exempt = 0.0
    if cash:
        if donor_age is None or beneficiary_age is None:
            raise ValueError(
                "Don d'argent sans âge : l'exonération du don familial dépend de l'âge du "
                "donateur et du bénéficiaire. Renseignez donor_age et beneficiary_age."
            )
        eligible = (donor_age < donation_rules.cash_gift_donor_age_below
                    and beneficiary_age >= donation_rules.cash_gift_beneficiary_min_age)
        if eligible:
            room = max(donation_rules.cash_gift_allowance - prior_cash_exempt, 0.0)
            exempt = min(amount, room)
    recalled = amount - exempt
    duties = _recalled_duties(recalled, prior_gifts, rules)
    return GiftTax(amount=amount, cash_gift_exempt=exempt, recalled=recalled, duties=duties)


@dataclass(frozen=True)
class ChildInheritance:
    """Ce qu'un enfant reçoit, en euros."""

    estate_share: float
    """Part de la succession (hors assurance-vie)."""
    life_insurance: float
    """Capital d'assurance-vie reçu, avant prélèvement."""
    estate_duties: float
    """Droits de succession, au barème en ligne directe."""
    life_insurance_levy: float
    """Prélèvement sur l'assurance-vie (primes versées avant l'âge limite)."""

    @property
    def gross(self) -> float:
        return self.estate_share + self.life_insurance

    @property
    def taxes(self) -> float:
        return self.estate_duties + self.life_insurance_levy

    @property
    def net(self) -> float:
        return self.gross - self.taxes


@dataclass(frozen=True)
class Inheritance:
    """Transmission à ``children`` enfants à parts égales."""

    children: int
    per_child: ChildInheritance
    known_gaps: tuple[str, ...]

    @property
    def total_taxes(self) -> float:
        return self.children * self.per_child.taxes

    @property
    def total_net(self) -> float:
        return self.children * self.per_child.net


def inheritance_by_child(
    *,
    estate: float,
    children: int,
    rules: InheritanceRules,
    life_insurance_before_limit: float = 0.0,
    life_insurance_after_limit_premiums: float = 0.0,
    life_insurance_after_limit_gains: float = 0.0,
    prior_gifts: float = 0.0,
) -> Inheritance:
    """
    Droits dus par chaque enfant au décès d'un parent.

    Args:
        estate: succession hors assurance-vie, nette de dettes.
        children: nombre d'enfants, héritiers et bénéficiaires à parts égales.
        rules: voir :func:`load_inheritance_rules`.
        life_insurance_before_limit: capital transmis (primes et produits) au
            titre des primes versées avant l'âge limite.
        life_insurance_after_limit_premiums: primes versées après l'âge limite.
        life_insurance_after_limit_gains: produits de ces primes.
        prior_gifts: par enfant, montant rappelé (``GiftTax.recalled``) des
            donations du défunt depuis moins de ``recall_years`` ans : il consomme
            l'abattement et les premières tranches du barème.

    Raises:
        ValueError: pas d'enfant, ou un montant négatif.
    """
    if children < 1:
        raise ValueError(
            f"{children} enfant(s) : la transmission en ligne directe suppose au moins un "
            "enfant. Renseignez le nombre d'enfants héritiers."
        )
    amounts = {
        "estate": estate,
        "life_insurance_before_limit": life_insurance_before_limit,
        "life_insurance_after_limit_premiums": life_insurance_after_limit_premiums,
        "life_insurance_after_limit_gains": life_insurance_after_limit_gains,
        "prior_gifts": prior_gifts,
    }
    negative = [name for name, value in amounts.items() if value < 0]
    if negative:
        raise ValueError(
            f"Montant négatif pour {', '.join(negative)} : saisissez des montants positifs "
            "ou nuls (une succession déficitaire ne se transmet pas)."
        )

    estate_share = estate / children

    # Primes versées avant l'âge limite : abattement par bénéficiaire, puis
    # prélèvement propre, indépendant de la succession.
    before_share = life_insurance_before_limit / children
    levy = apply_brackets(before_share - rules.before_limit_allowance,
                          rules.before_limit_brackets)

    # Primes versées après l'âge limite : abattement global partagé, la part
    # qui le dépasse rejoint la succession de chaque bénéficiaire.
    after_premiums_share = life_insurance_after_limit_premiums / children
    after_gains_share = life_insurance_after_limit_gains / children
    taxable_after = 0.0
    if rules.after_limit_taxed_with_estate:
        excess = max(life_insurance_after_limit_premiums - rules.after_limit_allowance_total,
                     0.0)
        taxable_after = excess / children
        if not rules.after_limit_gains_exempt:
            taxable_after += after_gains_share

    duties = _recalled_duties(estate_share + taxable_after, prior_gifts, rules)

    per_child = ChildInheritance(
        estate_share=estate_share,
        life_insurance=before_share + after_premiums_share + after_gains_share,
        estate_duties=duties,
        life_insurance_levy=levy,
    )
    logger.debug(
        "Transmission (%s) : %d enfant(s), droits %.0f € et prélèvement %.0f € par enfant",
        rules.regime_id, children, duties, levy,
    )
    return Inheritance(children=children, per_child=per_child,
                       known_gaps=tuple(KNOWN_GAPS))
