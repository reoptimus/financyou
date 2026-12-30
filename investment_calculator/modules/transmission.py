"""
Ce que chaque enfant reçoit au décès, scénario par scénario (ADR 0007).

Au dernier âge de la projection, le patrimoine se partage en deux :

- l'assurance-vie, transmise hors succession. Sa valeur se répartit entre
  primes versées avant et après l'âge limite du régime (70 ans en France), au
  prorata des primes nettes de chaque période (:func:`split_life_insurance`) ;
- le reste, qui forme la succession, à sa valeur avant impôt de sortie :
  au décès, aucun impôt sur le revenu n'est dû sur les plus-values latentes.

Les droits se calculent en euros d'aujourd'hui (chaque scénario divisé par
son indice des prix), comme si les seuils suivaient les prix : c'est la
convention de l'impôt sur le revenu dans l'application (ADR 0005).

Pour un couple, chaque parent transmet la moitié du patrimoine : les droits
se calculent sur chaque moitié, avec les abattements de chaque parent.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass

import numpy as np

from investment_calculator.modules.estate_tax import (
    KNOWN_GAPS as ESTATE_GAPS,
)
from investment_calculator.modules.estate_tax import (
    DeathSocialContributions,
    InheritanceRules,
    inheritance_by_child,
)
from investment_calculator.modules.tranche_simulation import WrapperState

logger = logging.getLogger(__name__)

__all__ = ["DeathYearTransmission", "KNOWN_GAPS", "LIFE_INSURANCE_WRAPPER", "Transmission",
           "split_life_insurance", "transmission", "transmission_at_death_years"]

LIFE_INSURANCE_WRAPPER = "assurance_vie"
"""Enveloppe transmise hors succession (régime de l'assurance-vie au décès)."""

# Le partage d'un couple en deux successions est modélisé ici (``parents``).
KNOWN_GAPS = [
    *(gap for gap in ESTATE_GAPS if not gap.startswith("Un seul parent")),
    "Résidence principale et biens loués comptés dans la succession pour leur valeur nette "
    "(valeur selon les scénarios immobiliers, moins le capital restant dû), sans "
    "l'abattement réservé à une résidence principale occupée au décès par le conjoint ou "
    "un enfant mineur, ni frais de partage ou de notaire.",
    "Reste à charge : ce que le patrimoine ne couvre plus est mesuré au décès, porté "
    "jusque-là avec les rendements du plan ; les enfants l'auraient en réalité payé plus "
    "tôt, année après année.",
    "Plan d'épargne retraite compté dans la succession : un PER assurantiel suit en "
    "réalité les règles de l'assurance-vie au décès.",
    "Couple : le patrimoine est supposé commun pour moitié à chaque parent, les deux "
    "parents décédés à l'âge de fin de projection et les enfants héritiers directs à chaque "
    "décès (deux abattements par enfant) ; l'usufruit ou la donation au dernier vivant ne "
    "sont pas modélisés.",
    "Valeur de l'assurance-vie répartie entre primes d'avant et d'après 70 ans au prorata "
    "des primes nettes ; l'épargne existante saisie est supposée versée aujourd'hui.",
]


SOCIAL_GAP = ("Prélèvements sociaux dus au décès (gains de l'assurance-vie et du PEA) non "
              "comptés : leur règle n'est pas encore validée dans le régime fiscal.")
SOCIAL_COUNTED = ("Prélèvements sociaux dus au décès comptés sur les gains de {rates} ; "
                  "un PER suit en réalité ses propres règles.")


@dataclass(frozen=True)
class Transmission:
    """Montants par enfant et par scénario, en euros d'aujourd'hui."""

    children: int
    parents: int
    gross_per_child: np.ndarray
    taxes_per_child: np.ndarray
    life_insurance_per_child: np.ndarray
    social_contributions_per_child: np.ndarray
    known_gaps: tuple[str, ...]
    real_estate_per_child: np.ndarray | None = None
    """Part de la succession faite de la résidence principale et des biens loués,
    valeur nette, avant droits ; ``None`` sans bien saisi."""
    exhausted: np.ndarray | None = None
    """Scénarios où les placements sont épuisés au décès : retraits et projets
    ont coûté plus qu'ils ne valaient, et seul l'immobilier peut rester."""
    shortfall: np.ndarray | None = None
    """Reste à charge du foyer, par scénario, en euros d'aujourd'hui : ce que ni
    les placements ni l'immobilier ne couvrent au décès (total pour le couple,
    à partager entre les enfants) ; 0 quand le patrimoine suffit."""

    @property
    def net_per_child(self) -> np.ndarray:
        return np.asarray(self.gross_per_child - self.taxes_per_child, dtype=float)


def split_life_insurance(
    value: np.ndarray, premiums_by_year: np.ndarray, first_late_year: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Partager la valeur d'une assurance-vie entre primes d'avant et d'après
    ``first_late_year`` (année des 70 ans), au prorata des primes nettes.

    Returns:
        ``(capital des primes d'avant, primes d'après, produits des primes
        d'après)``, chacun par scénario. Sans prime nette positive, tout
        compte comme versé avant.
    """
    first = max(first_late_year, 0)
    early = np.clip(premiums_by_year[:, :first].sum(axis=1), 0.0, None)
    late = np.clip(premiums_by_year[:, first:].sum(axis=1), 0.0, None)
    total = early + late
    late_share = np.divide(late, total, out=np.zeros_like(total), where=total > 0)
    late_value = value * late_share
    late_gains = np.clip(late_value - late, 0.0, None)
    late_premiums = late_value - late_gains
    return value - late_value, late_premiums, late_gains


def transmission(
    *,
    terminal_value: Mapping[str, np.ndarray],
    exit_tax: Mapping[str, np.ndarray],
    net_terminal: np.ndarray,
    premiums_by_year: Mapping[str, np.ndarray],
    existing_premiums: Mapping[str, float],
    price_index: np.ndarray,
    age: int,
    children: int,
    rules: InheritanceRules,
    parents: int = 1,
    terminal_basis: Mapping[str, np.ndarray] | None = None,
    social: DeathSocialContributions | None = None,
    real_estate: np.ndarray | None = None,
    shortfall_paid: bool = False,
) -> Transmission:
    """
    Transmission au dernier âge de la projection, scénario par scénario.

    Args:
        terminal_value, exit_tax, net_terminal, premiums_by_year: sorties du
            plan par tranches (:func:`tranche_plan.plan_tranches`).
        existing_premiums: versements de l'épargne existante par enveloppe,
            comptés à l'année 0.
        price_index: indice des prix cumulé de chaque scénario à l'horizon.
        age: âge aujourd'hui.
        children: nombre d'enfants héritiers.
        rules: :func:`estate_tax.load_inheritance_rules`.
        parents: 2 pour un couple (une succession par moitié), 1 sinon.
        terminal_basis: prix de revient de chaque enveloppe à l'horizon, requis
            avec ``social``.
        social: prélèvements sociaux dus au décès
            (:func:`estate_tax.load_death_social_contributions`) ; ``None`` les
            laisse de côté, et la lacune se déclare. Ceux de l'assurance-vie
            réduisent le capital versé ; les autres sont une dette de la
            succession.
        real_estate: valeur nette de la résidence principale et des biens
            loués à l'horizon, par scénario, en euros de l'époque : elle entre
            dans la succession, sans impôt de plus-value ni prélèvements
            sociaux (plus-value purgée au décès).
        shortfall_paid: le déficit des placements a été payé au fil des ans par
            un proche (reste à charge d'une vue partagée, ADR 0009) : il n'est
            pas une dette de la succession, et la maison revient entière aux
            enfants.

    Raises:
        ValueError: ``parents`` hors de 1 ou 2, ou aucun enfant.
    """
    if social is not None and terminal_basis is None:
        raise ValueError("Prélèvements sociaux au décès sans prix de revient : donnez "
                         "terminal_basis (sortie du plan par tranches).")
    if parents not in (1, 2) or children < 1:
        raise ValueError(f"{parents} parent(s) et {children} enfant(s) : la transmission se "
                         "calcule pour 1 ou 2 parents et au moins un enfant.")
    # Chaque parent transmet sa moitié : on divise l'indice, ce qui divise tous
    # les montants, puis on multiplie le résultat par enfant.
    index = np.asarray(price_index, dtype=float) * parents
    life = np.asarray(terminal_value.get(LIFE_INSURANCE_WRAPPER, np.zeros_like(index)))
    # Succession : tout le reste, avant impôt de sortie (plus-values purgées au décès).
    estate = net_terminal + sum(exit_tax.values(), np.zeros_like(index)) - life
    if real_estate is not None:
        estate = estate + np.asarray(real_estate, dtype=float)
    levies = np.zeros_like(index)
    if social is not None and terminal_basis is not None:
        for wrapper, value in terminal_value.items():
            due = social.on_gains(wrapper, np.asarray(value), np.asarray(terminal_basis[wrapper]))
            levies = levies + due
            if wrapper == LIFE_INSURANCE_WRAPPER:
                life = life - due
            else:
                estate = estate - due
    # Une enveloppe vidée par les retraits peut finir négative : ce déficit est une
    # dette de la succession, payée sur les autres biens. Une succession
    # déficitaire ne se transmet pas (les enfants y renoncent) : rien n'est reçu.
    financial = net_terminal + sum(exit_tax.values(), np.zeros_like(index))
    exhausted = financial < 0
    # Ce que même l'immobilier ne couvre pas : les dépenses (Ehpad compris) que le
    # foyer n'a pas pu payer, total du couple en euros d'aujourd'hui.
    uncovered = financial + (0.0 if real_estate is None else np.asarray(real_estate, dtype=float))
    shortfall = np.maximum(-uncovered, 0.0) / np.asarray(price_index, dtype=float)
    if shortfall_paid:
        # Placements épuisés, déficit payé par le proche : rien d'autre que
        # l'immobilier ne reste à transmettre.
        homes = np.zeros_like(index) if real_estate is None else np.asarray(real_estate)
        estate = np.where(exhausted, homes, estate)
        life = np.where(exhausted, 0.0, life)
        levies = np.where(exhausted, 0.0, levies)
        shortfall = np.zeros_like(shortfall)
    deficit = np.minimum(life, 0.0)
    estate = estate + deficit
    life = life - deficit
    premiums = premiums_by_year.get(LIFE_INSURANCE_WRAPPER)
    if premiums is None:
        premiums = np.zeros((index.size, 1))
    premiums = premiums.copy()
    premiums[:, 0] += existing_premiums.get(LIFE_INSURANCE_WRAPPER, 0.0)
    early, late_premiums, late_gains = split_life_insurance(
        life, premiums, rules.life_insurance_age_limit - age,
    )
    gross = np.empty(index.size)
    taxes = np.empty(index.size)
    insurance = np.empty(index.size)
    for k in range(index.size):
        result = inheritance_by_child(
            estate=max(float(estate[k] / index[k]), 0.0), children=children, rules=rules,
            life_insurance_before_limit=float(early[k] / index[k]),
            life_insurance_after_limit_premiums=float(late_premiums[k] / index[k]),
            life_insurance_after_limit_gains=float(late_gains[k] / index[k]),
        )
        gross[k] = result.per_child.gross
        taxes[k] = result.per_child.taxes
        insurance[k] = result.per_child.life_insurance
    gross, taxes, insurance = gross * parents, taxes * parents, insurance * parents
    # Un patrimoine entier (assurance-vie et immobilier compris) déficitaire au
    # décès : l'assurance-vie aurait servi à payer les dépenses, rien n'est
    # transmis. Le modèle prélève les dépenses selon la répartition du plan, pas
    # d'abord sur l'assurance-vie : sans cette règle, des enfants recevraient
    # l'assurance-vie d'un foyer qui n'a plus de quoi payer ses dépenses.
    insolvent = shortfall > 0
    gross[insolvent] = 0.0
    taxes[insolvent] = 0.0
    insurance[insolvent] = 0.0
    levies = np.where(insolvent, 0.0, levies)
    gaps = [*KNOWN_GAPS, SOCIAL_GAP if social is None else SOCIAL_COUNTED.format(rates=", ".join(
        f"{w} ({social.rates[w] * 100:.1f} %)".replace(".", ",") for w in social.wrappers))]
    logger.info("Transmission à %d enfant(s) : net médian %.0f € d'aujourd'hui par enfant",
                children, float(np.median(gross - taxes)))
    if exhausted.any():
        logger.warning("Placements épuisés au décès dans %d scénario(s) sur %d",
                       int(exhausted.sum()), exhausted.size)
    return Transmission(children=children, parents=parents, gross_per_child=gross,
                        taxes_per_child=taxes, life_insurance_per_child=insurance,
                        social_contributions_per_child=levies / index * parents / children,
                        known_gaps=tuple(gaps),
                        real_estate_per_child=(None if real_estate is None else
                                               np.asarray(real_estate) / index * parents
                                               / children),
                        exhausted=exhausted, shortfall=shortfall)


@dataclass(frozen=True)
class DeathYearTransmission:
    """
    Transmission à un âge de décès tiré dans chaque scénario (ADR 0007, avenant
    du 2026-12-13) : les enfants reçoivent le patrimoine de l'année du décès.
    """

    death_years: np.ndarray  # [scénarios], années à partir d'aujourd'hui
    outlived: np.ndarray  # [scénarios], décès après l'horizon : le plan ne finance plus
    transmission: Transmission | None
    """Scénarios où le décès survient dans le plan (``~outlived``), dans leur
    ordre ; ``None`` s'il n'y en a aucun."""

    @property
    def outlived_share(self) -> float:
        """Part des scénarios où l'on vit plus longtemps que le plan."""
        return float(self.outlived.mean())


def transmission_at_death_years(
    *,
    state_at: Callable[[int], WrapperState],
    death_years: np.ndarray,
    price_index: np.ndarray,
    existing_premiums: Mapping[str, float],
    age: int,
    children: int,
    rules: InheritanceRules,
    parents: int = 1,
    social: DeathSocialContributions | None = None,
    real_estate: np.ndarray | None = None,
    net_terminal: np.ndarray | None = None,
    exit_tax: Mapping[str, np.ndarray] | None = None,
) -> DeathYearTransmission:
    """
    Transmission scénario par scénario, chacun à sa propre année de décès.

    Args:
        state_at: enveloppes à une date du plan
            (:meth:`tranche_simulation.TranchePlanSimulation.state_at`).
        death_years: année du décès de chaque scénario, à partir d'aujourd'hui ;
            au-delà de l'horizon, le scénario est compté dans ``outlived`` et
            ne transmet rien ici.
        price_index: indice des prix cumulé, [scénarios, années + 1].
        real_estate: valeur nette de l'immobilier, [scénarios, années + 1], en
            euros de l'époque ; ``None`` sans bien.
        net_terminal, exit_tax: sorties du plan à l'horizon ; un décès cette
            année-là compte aussi l'argent arrivé trop tard pour être placé,
            comme :func:`transmission`. Sans elles, seules les enveloppes comptent.
        Les autres arguments : voir :func:`transmission`.

    Raises:
        ValueError: ``death_years`` n'a pas un élément par scénario, ou une
            année est négative.
    """
    years = np.asarray(death_years, dtype=int)
    index = np.asarray(price_index, dtype=float)
    if years.shape != (index.shape[0],):
        raise ValueError(f"{years.size} année(s) de décès pour {index.shape[0]} scénarios : "
                         "il en faut une par scénario.")
    if (years < 0).any():
        raise ValueError("Année de décès négative : l'âge de décès précède l'âge actuel.")
    horizon = index.shape[1] - 1
    outlived = years > horizon
    parts: list[tuple[np.ndarray, Transmission]] = []
    for year in np.unique(years[~outlived]):
        rows = np.flatnonzero(years == year)
        state = state_at(int(year))
        final = year == horizon and net_terminal is not None
        taxes = (exit_tax or {}) if final else {}
        parts.append((rows, transmission(
            terminal_value={w: v[rows] for w, v in state.value.items()},
            exit_tax={w: t[rows] for w, t in taxes.items()},
            net_terminal=(np.asarray(net_terminal)[rows] if final and net_terminal is not None
                          else state.total[rows]),
            premiums_by_year={w: p[rows] for w, p in state.premiums_by_year.items()},
            terminal_basis={w: b[rows] for w, b in state.basis.items()},
            existing_premiums=existing_premiums, price_index=index[rows, year], age=age,
            children=children, rules=rules, parents=parents, social=social,
            real_estate=None if real_estate is None else real_estate[rows, year],
        )))
    return DeathYearTransmission(death_years=years, outlived=outlived,
                                 transmission=_concatenate(parts))


def _concatenate(parts: list[tuple[np.ndarray, Transmission]]) -> Transmission | None:
    """Rassembler les transmissions de chaque année, dans l'ordre des scénarios."""
    if not parts:
        return None
    rows = np.concatenate([r for r, _ in parts])
    order = np.argsort(rows, kind="stable")
    first = parts[0][1]

    def stack(name: str) -> np.ndarray:
        stacked = np.concatenate([np.asarray(getattr(t, name)) for _, t in parts])
        return np.asarray(stacked[order])

    with_estate = first.real_estate_per_child is not None
    gaps = tuple(dict.fromkeys(g for _, t in parts for g in t.known_gaps))
    return Transmission(
        children=first.children, parents=first.parents, gross_per_child=stack("gross_per_child"),
        taxes_per_child=stack("taxes_per_child"),
        life_insurance_per_child=stack("life_insurance_per_child"),
        social_contributions_per_child=stack("social_contributions_per_child"),
        known_gaps=gaps,
        real_estate_per_child=stack("real_estate_per_child") if with_estate else None,
        exhausted=stack("exhausted"),
        shortfall=stack("shortfall") if first.shortfall is not None else None,
    )
