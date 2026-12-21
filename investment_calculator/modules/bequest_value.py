"""
Valeur de la transmission dans l'optimum d'un agent : chaque placement vaut, à
l'horizon, une moyenne pondérée par la mortalité de ce qu'il rapporte au foyer
s'il est racheté et de ce qu'il laisse aux enfants s'il est transmis.

GSE++ (:mod:`net_returns`) suppose que tout est racheté : le décès n'entre pas
dans l'objectif, et l'avantage de l'assurance-vie au décès (art. 990 I du CGI,
abattement par bénéficiaire hors succession) n'y pèse rien. Ici, pour un foyer
dont le dernier survivant meurt l'année D (comptée depuis aujourd'hui) :

- s'il meurt avant l'horizon H, toute la valeur est transmise ;
- sinon, les rachats annuels (``TaxProfile.withdrawal_years`` = N, versés aux
  années H, H+1… H+N−1) en ont retiré (D − H + 1) / N, le reste est transmis.

La part transmise espérée φ (:func:`transmitted_share`) pondère les deux
multiples, placement par placement :

    M = (1 − φ) × M_rachat + φ × w × M_enfants

où ``M_enfants`` vient de :func:`heir_returns.build_heir_returns` (plus-values
purgées, prélèvements sociaux au décès, droits au taux marginal) et ``w`` est
le poids d'un euro reçu par les enfants pour le foyer (poids de legs, choix de
seb du 2026-12-18 : 1). Pour l'assurance-vie, la part transmise sous
l'abattement par bénéficiaire ne paie rien, le reste paie le prélèvement du
990 I (:meth:`BequestValuation.blend`).

Ce que le calcul suppose est listé dans :data:`KNOWN_GAPS`.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from investment_calculator.modules.estate_tax import (
    DeathSocialContributions,
    InheritanceRules,
    OtherHeirRules,
)
from investment_calculator.modules.heir_returns import (
    HeirTaxRates,
    beyond_allowance_id,
    marginal_rate,
)
from investment_calculator.modules.net_returns import NetReturns
from investment_calculator.modules.transmission import LIFE_INSURANCE_WRAPPER
from investment_calculator.placement_catalog import PlacementCatalog

logger = logging.getLogger(__name__)

__all__ = ["KNOWN_GAPS", "BequestValuation", "last_death_distribution", "other_heir_tax_rates",
           "transmitted_share"]

KNOWN_GAPS = [
    "Valeur transmise évaluée à l'horizon H : un décès avant H transmet la valeur de H, "
    "un décès pendant les rachats transmet la part non rachetée de la valeur de H, sans "
    "revalorisation ni actualisation entre H et le décès.",
    "Dernier survivant seul pour la succession : le conjoint survivant garde tout (choix "
    "de seb du 2026-12-13, spouse_takes_all), une seule succession, un seul abattement de "
    "100 000 € par enfant.",
    "Assurance-vie d'un couple (insured = 2) : un contrat sur chaque tête, enfants "
    "bénéficiaires, encours partagé à parts égales ; chaque assuré ouvre son abattement "
    "du 990 I par enfant (choix de seb du 2026-12-18). Le décès du premier assuré est "
    "évalué comme celui du dernier (même φ, valeur à H).",
    "Droits de succession au taux marginal atteint par la part de chaque enfant d'un "
    "patrimoine fourni par l'appelant, en euros d'aujourd'hui ; ce taux ne dépend pas de "
    "l'allocation.",
    "Foyer sans enfant : héritiers d'un seul lien choisi par l'appelant "
    "(:func:`other_heir_tax_rates`, inheritance.other_heirs) ; leur nombre est fixé par "
    "l'appelant ; ni exonération des frères et sœurs, ni représentation, ni Pacs.",
    "Primes d'assurance-vie versées avant 70 ans (agents actifs) : l'art. 757 B n'est "
    "pas appliqué.",
    "Le poids de legs est le même pour tous les foyers ; aucun motif de précaution ni "
    "risque de longévité au-delà de la table de mortalité de la CSP.",
]


def last_death_distribution(quotients: Sequence[np.ndarray], age: int) -> np.ndarray:
    """
    Probabilité que le dernier adulte du foyer meure pendant l'année d (d = 0 :
    l'année qui commence), tous les adultes ayant ``age`` ans aujourd'hui.

    Args:
        quotients: quotients de mortalité par âge révolu de chaque adulte
            (:func:`agent_profiles.csp_survival`), en probabilité.
        age: âge commun des adultes.

    Returns:
        Un tableau de somme 1 ; les survivants au-delà de la table meurent la
        dernière année.

    Raises:
        ValueError: aucun adulte, ou âge hors des tables.
    """
    if not quotients:
        raise ValueError("Aucun adulte : passez les quotients de mortalité de chaque adulte.")
    length = min(len(q) for q in quotients)
    if not 0 <= age < length:
        raise ValueError(f"Âge {age} hors des tables de mortalité (0 à {length - 1} ans).")
    alive_each = [np.concatenate([[1.0], np.cumprod(1.0 - np.asarray(q, dtype=float)
                                                    [age:length])]) for q in quotients]
    all_dead = np.prod([1.0 - s for s in alive_each], axis=0)
    alive_last = 1.0 - all_dead
    deaths = alive_last[:-1] - alive_last[1:]
    deaths[-1] += alive_last[-1]
    result: np.ndarray = deaths
    return result


def other_heir_tax_rates(
    rules: InheritanceRules,
    other: OtherHeirRules,
    social: DeathSocialContributions | None,
    *,
    estate_share: float,
) -> HeirTaxRates:
    """
    Taux marginaux au décès pour un héritier hors ligne directe qui reçoit
    ``estate_share`` de succession : barème de son lien
    (:func:`estate_tax.load_other_heir_rules`) après son abattement ;
    l'assurance-vie suit le 990 I, le même quel que soit le lien.
    """
    return HeirTaxRates(
        estate=marginal_rate(estate_share - other.allowance_per_heir, other.brackets),
        life_insurance_beyond=marginal_rate(0.0, rules.before_limit_brackets),
        social=social,
    )


def transmitted_share(death_probabilities: np.ndarray, horizon: int,
                      withdrawal_years: int) -> float:
    """
    Part espérée φ de la valeur à l'horizon qui est transmise au décès du dernier
    adulte plutôt que rachetée.

    Args:
        death_probabilities: :func:`last_death_distribution`.
        horizon: H, année du premier rachat.
        withdrawal_years: N rachats annuels égaux (1 = sortie en une fois).

    Raises:
        ValueError: horizon négatif ou moins d'un rachat.
    """
    if horizon < 0 or withdrawal_years < 1:
        raise ValueError(
            f"horizon = {horizon}, withdrawal_years = {withdrawal_years} : il faut un horizon "
            "positif ou nul et au moins un rachat."
        )
    years = np.arange(len(death_probabilities))
    remaining = np.where(years < horizon, 1.0,
                         np.clip(1.0 - (years - horizon + 1) / withdrawal_years, 0.0, 1.0))
    return float(np.dot(death_probabilities, remaining))


@dataclass(frozen=True)
class BequestValuation:
    """
    Ce qu'il faut pour valoriser la transmission dans l'optimum d'un foyer.

    Attributes:
        share: φ, :func:`transmitted_share`.
        weight: poids d'un euro reçu par les enfants (poids de legs) ; sans
            valeur par défaut, c'est une hypothèse de l'appelant.
        rates: taux marginaux au décès (:func:`heir_returns.heir_tax_rates`).
        children: héritiers, bénéficiaires à parts égales de l'assurance-vie
            (les enfants, ou, pour un foyer sans enfant, les héritiers du lien
            retenu dans ``rates``).
        allowance_per_beneficiary: abattement de l'assurance-vie par
            bénéficiaire (``InheritanceRules.before_limit_allowance``).
        insured: assurés dont les contrats transmettent l'assurance-vie aux
            enfants ; chacun ouvre l'abattement par bénéficiaire. 1 : un seul
            contrat ; 2 : un contrat sur chaque tête d'un couple.
    """

    share: float
    weight: float
    rates: HeirTaxRates
    children: int
    allowance_per_beneficiary: float
    insured: int = 1

    def __post_init__(self) -> None:
        if not 0.0 <= self.share <= 1.0:
            raise ValueError(f"Part transmise {self.share} hors de [0, 1].")
        if self.weight < 0:
            raise ValueError(f"Poids de legs {self.weight} négatif : donnez un poids ≥ 0.")
        if self.insured < 1:
            raise ValueError(f"{self.insured} assuré(s) : il en faut au moins un.")
        if self.children < 1:
            raise ValueError(
                f"{self.children} héritier(s) : il en faut au moins un. Pour un foyer sans "
                "enfant, passez les héritiers d'un autre lien (other_heir_tax_rates)."
            )

    def allowance_fraction(self, life_insurance_amount: float) -> float:
        """
        Part de l'assurance-vie transmise (φ × montant) couverte par
        l'abattement des enfants, ouvert par chaque assuré ; 1 si rien n'est
        transmis.
        """
        transmitted = self.share * life_insurance_amount
        capacity = self.allowance_per_beneficiary * self.children * self.insured
        return 1.0 if transmitted <= capacity else capacity / transmitted

    def blend(self, net: NetReturns, heirs: NetReturns, catalog: PlacementCatalog,
              life_insurance_amount: float) -> NetReturns:
        """
        GSE++ dont chaque multiple est la moyenne pondérée du rachat et de la
        transmission. Les impôts payés suivent la même pondération (droits et
        prélèvements au décès à la place de l'impôt de sortie), sans le poids de
        legs : c'est une recette publique.

        Args:
            net: GSE++ (:func:`net_returns.build_net_returns`), un seul horizon.
            heirs: :func:`heir_returns.build_heir_returns`, même horizon.
            catalog: pour reconnaître les placements d'assurance-vie.
            life_insurance_amount: montant placé en assurance-vie, en euros.

        Raises:
            ValueError: horizons ou scénarios différents, ou GSE++ sans impôts.
        """
        if net.horizons != heirs.horizons or net.scenario_ids != heirs.scenario_ids:
            raise ValueError("GSE++ et multiples des enfants : construisez-les sur les mêmes "
                             "scénarios et le même horizon.")
        if net.taxes_paid is None:
            raise ValueError("GSE++ sans impôts payés : construisez-le avec build_net_returns.")
        under = self.allowance_fraction(life_insurance_amount)
        heir = np.empty_like(net.multiples)
        for p, pid in enumerate(net.placement_ids):
            column = heirs.multiples[:, :, heirs.placement_ids.index(pid)]
            if catalog.placement(pid)["wrapper"] == LIFE_INSURANCE_WRAPPER:
                beyond = heirs.multiples[:, :, heirs.placement_ids.index(beyond_allowance_id(pid))]
                column = under * column + (1.0 - under) * beyond
            heir[:, :, p] = column
        phi = self.share
        multiples = (1.0 - phi) * net.multiples + phi * self.weight * heir
        # Même valeur avant impôt dans les deux branches : l'impôt au décès est
        # l'impôt de sortie plus l'écart entre le net racheté et le net transmis.
        taxes = net.taxes_paid + phi * (net.multiples - heir)
        logger.debug("Transmission valorisée : φ = %.3f, poids %.2f, AV sous l'abattement %.2f",
                     phi, self.weight, under)
        return NetReturns(multiples, net.scenario_ids, net.horizons, net.placement_ids, taxes)
