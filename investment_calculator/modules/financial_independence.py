"""
Indépendance financière : à quelles conditions un patrimoine paie les dépenses
du foyer sans revenu d'activité (ADR 0012).

Le foyer est indépendant à l'année ``s`` si, en cessant de travailler cette
année-là, son capital couvre chaque année ce que ses autres revenus (loyers,
puis pensions) ne paient pas, jusqu'à la fin de la projection. La part des
scénarios où c'est vrai est la probabilité de tenir.

Le plan par tranches (:mod:`tranche_simulation`) ne répond pas à cette
question : il compare versements et retraits sans rendement réel, et prélève ce
qui manque comme une position négative dont le gain n'est pas imposé. Sur des
dizaines d'années de retraits, l'écart n'est plus négligeable. Ici, chaque
scénario vit sa propre vie :

1. les placements suivent GSE+ (mêmes rendements, frais et impôt annuel que
   :mod:`wealth_simulation`) ;
2. une année d'épargne est versée selon la répartition de l'année, frais
   d'entrée déduits ;
3. une année de dépenses non couvertes est payée en vendant la même part de
   chaque placement ; l'impôt porte sur la part de gain vendue ;
4. si tout vendre ne suffit pas, le capital est épuisé et le scénario échoue,
   même si une pension arrive ensuite.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from investment_calculator.modules.net_returns import (
    TaxProfile,
    _distributed_yield,
    distributes_rental_income,
)
from investment_calculator.modules.placements import entry_fee_rates
from investment_calculator.modules.wealth_simulation import Holding
from investment_calculator.placement_catalog import PlacementCatalog
from investment_calculator.wrapper_tax import liquidation_tax

logger = logging.getLogger(__name__)

__all__ = [
    "KNOWN_GAPS", "Decumulation", "DecumulationMarket", "budget_draws", "earliest_year",
    "pension_share", "prepare_market", "required_amount", "simulate_decumulation",
    "yearly_weights",
]

KNOWN_GAPS = [
    "Abattement annuel de l'assurance-vie et crédit d'une moins-value non comptés dans "
    "l'impôt des retraits : il est surestimé, jamais sous-estimé, de ce fait.",
    "Chaque retrait vend la même part de tous les placements : ni ordre de retrait "
    "optimisé entre enveloppes, ni rééquilibrage. Les plafonds de versement sont "
    "appliqués à la répartition visée, pas à chaque versement.",
    "Cotisation subsidiaire maladie due par certaines personnes qui vivent de leur capital "
    "avant la retraite, et perte de la mutuelle d'entreprise : non comptées.",
    "Dépenses fixes en euros d'aujourd'hui : le foyer ne les réduit pas quand les marchés "
    "baissent, ce qui ferait tenir le capital plus souvent.",
]


@dataclass(frozen=True)
class DecumulationMarket:
    """
    Ce que les scénarios donnent, une fois pour toutes les simulations d'un foyer.

    Attributes:
        placement_ids: placements liquides, dans l'ordre des colonnes.
        wrappers: enveloppe de chaque placement.
        returns: rendements GSE+, [scénarios, années, placements].
        income_tax_rate: impôt annuel sur les revenus distribués, en part de la
            valeur de début d'année, même forme.
        income_yield: revenu distribué, même forme.
        entry_fees: frais d'entrée de chaque placement.
        gain_tax_rates: enveloppe -> impôt de sortie par euro de gain, années 0
            à l'horizon.
        price_index: indice des prix cumulé, [scénarios, années + 1].
    """

    placement_ids: list[str]
    wrappers: list[str]
    returns: np.ndarray = field(repr=False)
    income_tax_rate: np.ndarray = field(repr=False)
    income_yield: np.ndarray = field(repr=False)
    entry_fees: np.ndarray = field(repr=False)
    gain_tax_rates: dict[str, np.ndarray] = field(repr=False)
    price_index: np.ndarray = field(repr=False)

    @property
    def horizon(self) -> int:
        """Dernière année simulée."""
        return int(self.price_index.shape[1]) - 1


@dataclass(frozen=True)
class Decumulation:
    """
    Vie du capital dans chaque scénario.

    Attributes:
        capital: valeur des placements avant impôt de sortie, après le flux de
            l'année, en euros d'aujourd'hui, [scénarios, années + 1].
        capital_before: la même avant le flux de l'année : ce dont le foyer
            dispose pour la payer.
        exhausted_year: première année non payée en entier, −1 si aucune.
    """

    capital: np.ndarray = field(repr=False)
    capital_before: np.ndarray = field(repr=False)
    exhausted_year: np.ndarray = field(repr=False)

    @property
    def success(self) -> float:
        """Part des scénarios où le capital tient jusqu'à la fin."""
        return float((self.exhausted_year < 0).mean())


def _gain_tax_rate(
    catalog: PlacementCatalog, wrapper: str, *, premiums: float, holding_years: float,
    couple: bool,
) -> float:
    """
    Impôt de sortie d'un euro de gain de plus, abattement annuel déjà épuisé :
    l'écart d'impôt entre deux gains très supérieurs à tout abattement.
    """
    high = 1e9
    tax = liquidation_tax(
        catalog.regime, wrapper, contributions=premiums,
        final_value=premiums + np.array([high, 2 * high]),
        holding_years=holding_years, couple=couple,
    ).total_tax
    return float((tax[1] - tax[0]) / high)


def prepare_market(
    gross: pd.DataFrame, catalog: PlacementCatalog, profile: TaxProfile,
    price_index: np.ndarray,
) -> DecumulationMarket:
    """
    Rendements, frais et impôts des placements qu'on peut vendre en partie.

    Un placement non liquide ou imposé au barème chaque année (SCPI en direct)
    est écarté : on ne le vend pas pour payer les courses.

    Args:
        gross: GSE+ (:func:`placements.build_gross_placements`).
        profile: ``invested_amount`` fixe le seuil de primes de l'assurance-vie.
        price_index: :func:`purchasing_power.price_index`, dans l'ordre des
            scénarios de GSE+ trié.

    Raises:
        ValueError: aucun placement liquide, ou durées incompatibles.
    """
    regime = catalog.regime
    kept = [
        str(p) for p in gross.columns
        if catalog.placement(str(p))["liquid"]
        and not distributes_rental_income(regime, str(catalog.placement(str(p))["wrapper"]))
    ]
    if not kept:
        raise ValueError(
            "Aucun placement liquide dans le catalogue : l'indépendance financière suppose "
            "des placements qu'on peut vendre en partie. Choisissez un autre catalogue."
        )
    n_scenarios, n_dates = price_index.shape
    horizon = n_dates - 1
    ordered = gross.sort_index()
    if len(ordered) % n_scenarios or len(ordered) // n_scenarios < horizon:
        raise ValueError(
            f"GSE+ et indice des prix incompatibles ({len(ordered)} lignes pour "
            f"{n_scenarios} scénarios sur {horizon} ans) : construisez-les sur les mêmes "
            "scénarios."
        )
    returns = ordered[kept].to_numpy(dtype=float).reshape(n_scenarios, -1, len(kept))[:, :horizon]
    wrappers = [str(catalog.placement(p)["wrapper"]) for p in kept]
    income_yield = np.zeros_like(returns)
    income_tax = np.zeros_like(returns)
    for k, pid in enumerate(kept):
        support = catalog.placement(pid)["support"]
        if (regime.wrapper(wrappers[k]).get("tax_treatment") != "taxable"
                or support.get("income", "distributing") != "distributing"):
            continue
        rule = regime.select_withdrawal_rule(wrappers[k], holding_years=0.0)
        rate = (regime.resolve_income_tax_rate(rule, taxable_amount=1.0)
                + regime.resolve_social_rate(rule))
        series = str(support.get("series") or support.get("reference_series"))
        income_yield[:, :, k] = _distributed_yield(series, returns[:, :, k])
        income_tax[:, :, k] = income_yield[:, :, k] * rate
    fees = entry_fee_rates(catalog, kept)
    rates = {
        w: np.array([
            _gain_tax_rate(catalog, w, premiums=profile.invested_amount,
                           holding_years=profile.wrapper_seniority.get(w, 0.0) + t,
                           couple=profile.couple)
            for t in range(horizon + 1)
        ])
        for w in dict.fromkeys(wrappers)
    }
    return DecumulationMarket(
        kept, wrappers, returns, income_tax, income_yield,
        np.array([fees[p] for p in kept], dtype=float), rates,
        np.asarray(price_index, dtype=float),
    )


def yearly_weights(
    weights_by_horizon: pd.DataFrame, real_flows: np.ndarray, placement_ids: Sequence[str],
) -> np.ndarray:
    """
    Répartition des versements de chaque année, selon la date à laquelle le
    capital servira : la moyenne des répartitions optimales des durées qui
    séparent l'année de chaque retrait futur, pondérée par les montants retirés.
    C'est la règle du plan par tranches (chaque euro placé selon le temps qu'il
    restera placé), appliquée à tous les retraits ensemble. Sans retrait à
    venir, la durée est celle qui reste jusqu'à la fin.

    Args:
        weights_by_horizon: poids par placement (lignes) et par durée (colonnes) ;
            entre deux durées calculées, les poids sont interpolés.
        real_flows: flux de chaque année en euros d'aujourd'hui, positifs versés,
            négatifs retirés.
        placement_ids: placements gardés ; les autres sont répartis entre eux.

    Returns:
        [années + 1, placements], chaque ligne de somme 1.

    Raises:
        ValueError: une durée n'est faite que de placements écartés.
    """
    known = sorted(int(h) for h in weights_by_horizon.columns)
    table = weights_by_horizon.reindex(list(placement_ids)).fillna(0.0)[known].clip(lower=0.0)
    totals = table.sum(axis=0)
    if (totals <= 0).any():
        raise ValueError(
            f"Durées {totals.index[totals <= 0].tolist()} : la répartition ne contient aucun "
            "placement liquide. Relâchez les contraintes du profil (page Profil)."
        )
    table = table / totals
    horizon = len(real_flows) - 1
    durations = np.arange(1, horizon + 1)
    by_duration = np.column_stack([
        np.interp(durations, known, table.loc[p].to_numpy(dtype=float)) for p in placement_ids
    ])
    needs = np.clip(-np.asarray(real_flows, dtype=float), 0.0, None)
    weights = np.empty((horizon + 1, len(placement_ids)))
    for year in range(horizon):
        later = needs[year + 1:]
        weights[year] = (later @ by_duration[: later.size] / later.sum() if later.sum() > 0
                         else by_duration[horizon - year - 1])
    weights[horizon] = weights[horizon - 1]
    return weights


def simulate_decumulation(
    market: DecumulationMarket, flows: np.ndarray, weights: np.ndarray,
    holdings: Sequence[Holding] = (), *, capital_at: tuple[int, float] | None = None,
) -> Decumulation:
    """
    Faire vivre le capital année par année, dans chaque scénario.

    Args:
        market: :func:`prepare_market`.
        flows: euros de chaque année et de chaque scénario, [scénarios, années + 1] :
            versés si positifs, retirés (nets d'impôt) si négatifs. L'année 0
            comprend l'épargne disponible.
        weights: :func:`yearly_weights`.
        holdings: épargne déjà placée ; un placement écarté du marché est ignoré.
        capital_at: ``(année, montant)`` : le capital de cette année-là, avant son
            flux, est ramené à ce montant en euros d'aujourd'hui dans tous les
            scénarios (mêmes placements et même part de gain ; les échecs
            antérieurs sont oubliés). Sert à chercher le capital nécessaire.

    Raises:
        ValueError: dimensions incompatibles, ou montant négatif.
    """
    n_scenarios, n_dates = market.price_index.shape
    flows = np.asarray(flows, dtype=float)
    if flows.shape != (n_scenarios, n_dates) or weights.shape != (
            n_dates, len(market.placement_ids)):
        raise ValueError(
            f"Flux {flows.shape} et répartition {weights.shape} : attendu "
            f"{(n_scenarios, n_dates)} et {(n_dates, len(market.placement_ids))}."
        )
    if capital_at is not None and capital_at[1] < 0:
        raise ValueError(f"Capital de {capital_at[1]} € : donnez un montant positif ou nul.")
    value = np.zeros((n_scenarios, len(market.placement_ids)))
    basis = np.zeros_like(value)
    for holding in holdings:
        if holding.placement_id in market.placement_ids:
            k = market.placement_ids.index(holding.placement_id)
            value[:, k] += holding.value
            basis[:, k] += holding.contributions
    groups = {w: [k for k, other in enumerate(market.wrappers) if other == w]
              for w in market.gain_tax_rates}
    exhausted = np.full(n_scenarios, -1)
    capital = np.empty((n_scenarios, n_dates))
    capital_before = np.empty((n_scenarios, n_dates))
    for t in range(n_dates):
        if t > 0:
            start = value
            tax = start * market.income_tax_rate[:, t - 1]
            value = np.clip(start * (1.0 + market.returns[:, t - 1]) - tax, 0.0, None)
            basis = basis + start * market.income_yield[:, t - 1] - tax
        if capital_at is not None and t == capital_at[0]:
            value, basis = _rescale(value, basis, capital_at[1] * market.price_index[:, t],
                                    weights[t])
            exhausted[:] = -1
        capital_before[:, t] = value.sum(axis=1) / market.price_index[:, t]
        flow = flows[:, t]
        paid = np.clip(flow, 0.0, None)[:, None] * weights[t]
        value = value + paid * (1.0 - market.entry_fees)
        basis = basis + paid
        need = np.clip(-flow, 0.0, None)
        net = np.zeros(n_scenarios)
        for wrapper, columns in groups.items():
            total = value[:, columns].sum(axis=1)
            gain = np.clip(total - basis[:, columns].sum(axis=1), 0.0, None)
            net += total - market.gain_tax_rates[wrapper][t] * gain
        # Un centime de tolérance : un retrait exactement égal au capital est payé.
        failed = (need > net + 0.01) & (exhausted < 0)
        exhausted[failed] = t
        sold = np.divide(need, net, out=np.where(need > 0, 1.0, 0.0), where=net > 0)
        left = np.where(exhausted >= 0, 0.0, 1.0 - np.clip(sold, 0.0, 1.0))[:, None]
        value, basis = value * left, basis * left
        capital[:, t] = value.sum(axis=1) / market.price_index[:, t]
    return Decumulation(capital, capital_before, exhausted)


def _rescale(
    value: np.ndarray, basis: np.ndarray, target: np.ndarray, weights: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Ramener chaque portefeuille à ``target`` ; un portefeuille vide est acheté neuf."""
    total = value.sum(axis=1)
    held = total > 0
    ratio = np.divide(target, total, out=np.zeros_like(total), where=held)[:, None]
    bought = target[:, None] * weights
    return (np.where(held[:, None], value * ratio, bought),
            np.where(held[:, None], basis * ratio, bought))


def budget_draws(
    table: pd.DataFrame, project_costs: Sequence[tuple[np.ndarray, bool]], *,
    inflation: float, price_index: np.ndarray, available_savings: float,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Flux du foyer dans chaque scénario, à partir de son budget.

    Le budget suit une inflation unique (ADR 0005) ; ici, chaque montant suit
    les prix de son scénario, sauf les annuités de crédit, fixes en euros. Vivre
    de son capital pendant des décennies expose à l'inflation : elle ne peut pas
    être la même partout.

    Args:
        table: :func:`household_budget.household_budget`.
        project_costs: pour chaque projet, ses sorties annuelles en euros de
            chaque année et si elles sont fixes en euros.
        inflation: inflation avec laquelle ``table`` et les projets sont exprimés.
        price_index: indice de chaque scénario.
        available_savings: épargne déjà disponible, versée l'année 0.

    Returns:
        Les flux par scénario en euros de l'époque, et le flux de chaque année en
        euros d'aujourd'hui à l'inflation moyenne.
    """
    fixed = -table["loan_payments"].to_numpy(dtype=float)
    indexed = table["free_savings"].to_numpy(dtype=float) - fixed
    for costs, is_fixed in project_costs:
        if is_fixed:
            fixed = fixed - costs
        else:
            indexed = indexed - costs
    mean_index = (1.0 + inflation) ** np.arange(len(table))
    flows = indexed / mean_index * price_index + fixed
    flows[:, 0] += available_savings
    real = (indexed + fixed) / mean_index
    real[0] += available_savings
    return flows, real


def pension_share(*, years_worked: float, stop_year: int, pension_year: int,
                  annual_growth: float) -> float:
    """
    Part de la pension d'une carrière complète gardée en s'arrêtant plus tôt.

    La pension saisie suppose de travailler jusqu'à ``pension_year``. En
    s'arrêtant à ``stop_year``, on la réduit deux fois : au prorata des années
    travaillées, et au niveau du dernier salaire réellement perçu.

    Raises:
        ValueError: années négatives.
    """
    if years_worked < 0 or stop_year < 0 or pension_year < 0:
        raise ValueError(
            f"Années travaillées {years_worked}, arrêt {stop_year}, retraite {pension_year} : "
            "donnez des nombres positifs ou nuls."
        )
    if stop_year >= pension_year:
        return 1.0
    prorata = (years_worked + stop_year) / (years_worked + pension_year)
    return float(prorata * (1.0 + annual_growth) ** (stop_year - pension_year))


def earliest_year(success: Sequence[float], level: float) -> int | None:
    """
    Première année à partir de laquelle la probabilité atteint ``level`` et ne
    repasse plus dessous ; ``None`` si la dernière ne l'atteint pas.
    """
    first = None
    for year in reversed(range(len(success))):
        if success[year] < level:
            break
        first = year
    return first


def required_amount(
    success_with: Callable[[float], float], *, level: float, maximum: float, step: float,
) -> float | None:
    """
    Plus petit multiple de ``step``, jusqu'à ``maximum``, qui porte la
    probabilité à ``level`` ; ``None`` si même le plus grand n'y suffit pas.

    ``success_with`` doit croître avec le montant (dichotomie).
    """
    high = int(maximum // step)
    if success_with(0.0) >= level:
        return 0.0
    if high < 1 or success_with(high * step) < level:
        return None
    low = 0
    while high - low > 1:
        middle = (low + high) // 2
        if success_with(middle * step) >= level:
            high = middle
        else:
            low = middle
    return high * step
