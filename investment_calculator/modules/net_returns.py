"""
Module GSE++ : les placements nets de frais et d'impôts, pour un utilisateur.

Pour chaque placement de GSE+ (:mod:`investment_calculator.modules.placements`),
chaque scénario et chaque durée de détention H, on suit un versement unique
fait en début de projection, puis liquidé au bout de H ans :

1. le versement, diminué des frais d'entrée, suit les rendements de GSE+ ;
2. dans une enveloppe imposée au fil de l'eau (le CTO), les revenus distribués
   sont imposés chaque année, et leur part nette s'ajoute au prix de revient ;
3. à l'horizon, l'impôt de sortie de l'enveloppe est calculé par
   :func:`investment_calculator.wrapper_tax.liquidation_tax`, qui lit le régime
   fiscal : durée de détention, seuil de primes, abattement selon le foyer.

Les parts de SCPI détenues en direct (enveloppe imposée chaque année au
barème, ``immobilier_direct``) suivent :mod:`~investment_calculator.modules.real_estate_fund` :
revenus fonciers imposés à la tranche marginale du foyer, revenus nets
réinvestis en nouveaux lots, cession lot par lot
(:func:`investment_calculator.wrapper_tax.real_estate_liquidation_tax`).

Le résultat est le **multiple net** (valeur nette par euro versé) et le
**rendement net annualisé** ``multiple ** (1 / H) - 1``. Moyenne et covariance
de ce rendement sur les scénarios, à l'horizon H, sont ce que lit
l'optimisation de Markowitz (:func:`net_return_moments`).

Équivalent R : ``legacy/R_scripts/Earn_Aft_Int_TaxesV3.R`` (``Ra``). Différence
assumée : les frais d'entrée sont prélevés sur le versement (A × (1 − f)), là
où le R divise par (1 + f). Voir ``docs/adr/0002-le-placement-est-l-unite-d-optimisation.md``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from investment_calculator.market_assumptions import load_market_assumptions
from investment_calculator.modules.placements import entry_fee_rates
from investment_calculator.modules.real_estate_fund import project_distributing
from investment_calculator.placement_catalog import PlacementCatalog
from investment_calculator.tax_regime import TaxRegime
from investment_calculator.wrapper_tax import liquidation_tax, real_estate_liquidation_tax

logger = logging.getLogger(__name__)

__all__ = [
    "NetReturns", "TaxProfile", "build_net_returns", "net_return_moments",
    "without_unpriced_placements",
]


@dataclass(frozen=True)
class TaxProfile:
    """
    Ce dont l'impôt des placements dépend chez l'utilisateur.

    Attributes:
        invested_amount: montant versé dans chaque placement, en euros. Il fixe
            la part de la plus-value couverte par l'abattement de l'assurance-vie
            et le seuil de primes (« Investmoy » dans le R).
        couple: foyer soumis à imposition commune (abattement doublé).
        wrapper_seniority: ancienneté, en années, des enveloppes déjà ouvertes
            (``{"pea": 6}``) ; une enveloppe absente est ouverte au versement.
        marginal_income_tax_rate: tranche marginale d'imposition du foyer
            (:func:`~investment_calculator.modules.household_tax.marginal_rate`).
            Elle impose les revenus fonciers des parts de SCPI détenues en direct ;
            sans elle, ces placements ne sont pas projetés.
        wrapper_amounts: montant réellement versé dans une enveloppe, en euros
            (``{"assurance_vie": 30000}``), quand il diffère de
            ``invested_amount`` ; l'abattement et le seuil de primes s'y
            appliquent. Une enveloppe absente est évaluée à ``invested_amount``.
            Voir :func:`~investment_calculator.modules.policy_experiment.reform_effect`
            (``at_wrapper_scale``) pour le montant issu de l'allocation optimale.
        withdrawal_years: nombre de rachats annuels égaux à la sortie, chacun
            avec son abattement annuel
            (:func:`~investment_calculator.wrapper_tax.liquidation_tax`) ;
            1 = sortie en une fois. C'est un comportement du foyer, pas une donnée
            fiscale.
    """

    invested_amount: float
    couple: bool = False
    wrapper_seniority: dict[str, float] = field(default_factory=dict)
    marginal_income_tax_rate: float | None = None
    wrapper_amounts: dict[str, float] = field(default_factory=dict)
    withdrawal_years: int = 1

    def __post_init__(self) -> None:
        if self.invested_amount <= 0:
            raise ValueError(
                f"Le montant versé doit être strictement positif (reçu "
                f"{self.invested_amount}). Indiquez le montant que l'utilisateur place."
            )
        rate = self.marginal_income_tax_rate
        if rate is not None and not 0.0 <= rate <= 1.0:
            raise ValueError(
                f"La tranche marginale doit être entre 0 et 1 (reçu {rate}) : passez "
                "un taux, par exemple 0.30 pour 30 %."
            )
        bad = {w: a for w, a in self.wrapper_amounts.items() if a <= 0}
        if bad:
            raise ValueError(
                f"Montants par enveloppe non positifs : {bad}. Retirez l'enveloppe de "
                "wrapper_amounts ou donnez un montant strictement positif."
            )
        if self.withdrawal_years < 1:
            raise ValueError(
                f"withdrawal_years = {self.withdrawal_years} : au moins 1 rachat "
                "(1 = sortie en une fois)."
            )


@dataclass(frozen=True)
class NetReturns:
    """
    GSE++ : multiples nets par (scénario, horizon, placement).

    ``taxes_paid`` a la même forme : impôt et prélèvements sociaux payés par
    euro versé jusqu'à l'horizon (revenus distribués imposés chaque année, puis
    impôt de sortie), sommés en euros courants sans actualisation. C'est la
    recette publique attachée au placement, utilisée par
    :mod:`~investment_calculator.modules.policy_experiment`.
    """

    multiples: np.ndarray = field(repr=False)
    scenario_ids: list[str]
    horizons: list[int]
    placement_ids: list[str]
    taxes_paid: np.ndarray | None = field(default=None, repr=False)

    def annualized(self, horizon: int) -> pd.DataFrame:
        """Rendement net annualisé à l'horizon donné : une ligne par scénario."""
        h = self._horizon_index(horizon)
        values = np.power(self.multiples[:, h, :], 1.0 / horizon) - 1.0
        return pd.DataFrame(values, index=self.scenario_ids, columns=self.placement_ids)

    def _horizon_index(self, horizon: int) -> int:
        if horizon not in self.horizons:
            raise ValueError(
                f"Horizon {horizon} non calculé. Horizons disponibles : {self.horizons}."
            )
        return self.horizons.index(horizon)


def _distributed_yield(series: str, returns: np.ndarray) -> np.ndarray:
    """Part du rendement annuel distribuée (dividendes, coupons), imposable dans un CTO."""
    if series == "stock_return":
        return np.full_like(returns, load_market_assumptions().dividend_yield)
    if series == "bond_return":
        # Approximation pour un fonds de distribution : toute la part positive
        # du rendement total est traitée comme un coupon distribué, sans report
        # des années de perte, ce qui surimpose un fonds à duration. Un fonds de
        # capitalisation (support.income = accumulating) ne passe pas ici.
        clipped: np.ndarray = np.clip(returns, 0.0, None)
        return clipped
    raise NotImplementedError(
        f"Revenu distribué de la série {series!r} inconnu : seuls stock_return et "
        f"bond_return sont modélisés dans une enveloppe imposée au fil de l'eau."
    )


def distributes_rental_income(regime: TaxRegime, wrapper: str) -> bool:
    """Vrai pour une enveloppe dont les revenus sont imposés au barème chaque année."""
    return bool(regime.wrapper(wrapper).get("growth_taxed_annually"))


def rental_income_tax_rate(regime: TaxRegime, profile: TaxProfile) -> float:
    """
    Impôt sur les revenus fonciers, en fraction des revenus : tranche marginale
    du foyer et prélèvements sociaux du régime.

    Raises:
        NotImplementedError: le profil ne donne pas de tranche marginale.
    """
    if profile.marginal_income_tax_rate is None:
        raise NotImplementedError(
            "Les revenus fonciers des parts détenues en direct sont imposés à la tranche "
            "marginale du foyer, que ce profil ne donne pas : renseignez "
            "TaxProfile.marginal_income_tax_rate, ou retirez ces placements du catalogue."
        )
    return profile.marginal_income_tax_rate + regime.social_rate_for("rental_income")


def without_unpriced_placements(
    gross: pd.DataFrame, catalog: PlacementCatalog, marginal_income_tax_rate: float | None
) -> tuple[pd.DataFrame, dict[str, str]]:
    """
    Écarter de GSE+ les placements dont l'impôt ne peut pas être calculé.

    Sans tranche marginale du foyer, les revenus fonciers des parts détenues en
    direct ne peuvent pas être imposés : ces placements sont retirés, plutôt
    qu'imposés à un taux supposé.

    Returns:
        GSE+ sans ces placements, et pour chacun la raison de son retrait.
    """
    if marginal_income_tax_rate is not None:
        return gross, {}
    excluded = {
        str(pid): (
            "écarté : ses revenus fonciers sont imposés à la tranche marginale du foyer, "
            "inconnue sans le budget du foyer (revenus imposables et personnes à charge)."
        )
        for pid in gross.columns
        if distributes_rental_income(catalog.regime, str(catalog.placement(str(pid))["wrapper"]))
    }
    if excluded:
        logger.info("Placements écartés faute de tranche marginale : %s", sorted(excluded))
    return gross.drop(columns=list(excluded)), excluded


def fund_distribution_rate(series: str) -> float:
    """Revenus distribués chaque année par des parts de SCPI, en fraction de leur valeur."""
    if series == "real_estate_return":
        return load_market_assumptions().real_estate_fund_distribution_rate
    raise NotImplementedError(
        f"Revenu distribué de la série {series!r} inconnu pour des parts détenues en direct : "
        "seule real_estate_return est modélisée."
    )


def _paths(
    returns: np.ndarray, entry_fee: float, income_yield: np.ndarray | None, income_rate: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Valeur, prix de revient et impôt cumulé sur les revenus distribués, par euro
    versé, à chaque fin d'année (scénarios × T+1).
    """
    n_scenarios, n_periods = returns.shape
    value = np.empty((n_scenarios, n_periods + 1))
    basis = np.ones((n_scenarios, n_periods + 1))
    paid = np.zeros((n_scenarios, n_periods + 1))
    value[:, 0] = 1.0 - entry_fee
    for t in range(n_periods):
        grown = value[:, t] * (1.0 + returns[:, t])
        basis[:, t + 1] = basis[:, t]
        if income_yield is not None:
            tax = value[:, t] * income_yield[:, t] * income_rate
            grown = grown - tax
            basis[:, t + 1] += value[:, t] * income_yield[:, t] - tax
            paid[:, t + 1] = paid[:, t] + tax
        else:
            paid[:, t + 1] = paid[:, t]
        value[:, t + 1] = np.clip(grown, 0.0, None)
    return value, basis, paid


def build_net_returns(
    gross: pd.DataFrame,
    catalog: PlacementCatalog,
    profile: TaxProfile,
    horizons: list[int],
) -> NetReturns:
    """
    Construire GSE++ à partir de GSE+, pour un utilisateur.

    Args:
        gross: sortie de :func:`~investment_calculator.modules.placements.build_gross_placements`,
            indexée par (``scenario_id``, ``time_period``), une colonne par placement.
        catalog: catalogue des placements (et, par lui, le régime fiscal).
        profile: situation fiscale de l'utilisateur.
        horizons: durées de détention, en années entières, de 1 au nombre d'années
            des scénarios.

    Raises:
        ValueError: horizons hors des scénarios, ou scénarios de longueurs inégales.
        UnsourcedValueError: un frais d'entrée n'est pas sourcé dans le catalogue.
        NotImplementedError: impôt d'une enveloppe non modélisé (PER, immobilier).
    """
    ordered = gross.sort_index()
    scenario_ids = list(dict.fromkeys(ordered.index.get_level_values(0)))
    n_scenarios = len(scenario_ids)
    n_periods = len(ordered) // n_scenarios
    if n_scenarios * n_periods != len(ordered):
        raise ValueError("Les scénarios de GSE+ n'ont pas tous le même nombre d'années.")
    bad = [h for h in horizons if not 1 <= h <= n_periods]
    if bad or not horizons:
        raise ValueError(
            f"Horizons {bad or horizons} invalides : ils doivent être des entiers entre 1 "
            f"et {n_periods}, la durée des scénarios."
        )

    placement_ids = list(ordered.columns)
    tensor = ordered.to_numpy(dtype=float).reshape(n_scenarios, n_periods, len(placement_ids))
    entry_fees = entry_fee_rates(catalog, placement_ids)
    regime = catalog.regime
    amount = profile.invested_amount
    multiples = np.empty((n_scenarios, len(horizons), len(placement_ids)))
    taxes = np.empty_like(multiples)

    for p, pid in enumerate(placement_ids):
        placement = catalog.placement(pid)
        wrapper = placement["wrapper"]
        spec = regime.wrapper(wrapper)
        returns = tensor[:, :, p]
        series = placement["support"].get("series") or placement["support"].get(
            "reference_series"
        )
        if distributes_rental_income(regime, wrapper):
            unit = np.zeros(n_periods + 1)
            unit[0] = 1.0
            position = project_distributing(
                returns, unit, entry_fee=entry_fees[pid],
                distribution_yield=fund_distribution_rate(str(series)),
                income_tax_rate=rental_income_tax_rate(regime, profile),
            )
            for h_index, horizon in enumerate(horizons):
                sale = real_estate_liquidation_tax(
                    regime, wrapper, position.lots(horizon, scale=amount), couple=profile.couple
                )
                multiples[:, h_index, p] = sale.net_value / amount
                taxes[:, h_index, p] = (position.income_tax[:, 1 : horizon + 1].sum(axis=1)
                                        + sale.total_tax / amount)
            continue
        income_yield = None
        income_rate = 0.0
        if spec.get("tax_treatment") == "taxable":
            rule = regime.select_withdrawal_rule(wrapper, holding_years=0.0)
            income_rate = regime.resolve_income_tax_rate(
                rule, taxable_amount=1.0
            ) + regime.resolve_social_rate(rule)
            if placement["support"].get("income", "distributing") == "distributing":
                income_yield = _distributed_yield(str(series), returns)
        value, basis, paid = _paths(returns, entry_fees[pid], income_yield, income_rate)

        seniority = float(profile.wrapper_seniority.get(wrapper, 0.0))
        scale = float(profile.wrapper_amounts.get(wrapper, amount))
        for h_index, horizon in enumerate(horizons):
            result = liquidation_tax(
                regime,
                wrapper,
                contributions=scale,
                final_value=value[:, horizon] * scale,
                holding_years=seniority + horizon,
                couple=profile.couple,
                cost_basis=basis[:, horizon] * scale if income_yield is not None else None,
                withdrawal_years=profile.withdrawal_years,
            )
            multiples[:, h_index, p] = result.net_value / scale
            taxes[:, h_index, p] = paid[:, horizon] + result.total_tax / scale

    logger.info(
        "GSE++ construit : %d placement(s), %d scénario(s), horizons %s, versement %.0f",
        len(placement_ids), n_scenarios, horizons, amount,
    )
    return NetReturns(multiples, scenario_ids, list(horizons), placement_ids, taxes)


def net_return_moments(net: NetReturns, horizon: int) -> tuple[pd.Series, pd.DataFrame]:
    """
    Espérance et covariance du rendement net annualisé à l'horizon H, sur les scénarios.

    C'est l'entrée de Markowitz : aucune correction fiscale n'est faite ensuite.
    """
    annualized = net.annualized(horizon)
    return annualized.mean(), annualized.cov()
