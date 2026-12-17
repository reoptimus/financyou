"""
Bien acheté à crédit pour être loué nu : apport, annuités, loyers et charges,
année par année.

L'utilisateur saisit tout : le prix, l'apport, le taux et la durée du crédit,
le rendement locatif brut, la part du loyer réellement encaissée, les charges
du propriétaire, l'évolution du loyer et l'année d'achat. Aucune hypothèse de
marché n'a de valeur par défaut.

L'année d'achat, l'apport sort de l'épargne et le crédit commence : sa
première annuité est payée cette année-là. Les loyers sont encaissés dès
cette année et suivent l'évolution saisie, comme les charges. Leur imposition
est celle du micro-foncier (:func:`household_tax.rental_taxable_income`) ou du
régime réel (:func:`household_tax.real_regime_rental_income`), au choix, et
:func:`household_budget.household_budget` ajoute ces flux au budget du foyer.

Équivalent R : ``fct_recalcul_revenu.R`` (loyer d'un bien loué), le calcul de
l'emprunt de ``fct_discret_optim.R`` et la branche « location » de
``modif_chrono_flux_plc.R``. La traduction fidèle est dans
``tests/reference_r/rental.py``. Avec un rendement et une part encaissée
égaux à ceux du R, sans charges ni évolution du loyer, le portage donne les
mêmes loyers et le même crédit. Il s'en écarte sur trois points :

1. **Hypothèses saisies.** Le R code en dur le rendement (4 % pour une
   location, 2,5 % pour un Pinel) et la part retenue du loyer (85 %). Ici,
   ce sont des paramètres sans valeur par défaut.
2. **Achat saisi.** Le R choisit l'année d'achat, l'apport et l'annuité à
   partir de l'optimum de Markowitz (``optim_tang``), avec un apport minimal
   de 10 % et un prix minimal de 200 000 € codés en dur. Ici, l'utilisateur
   décrit l'achat qu'il envisage.
3. **Charges du propriétaire.** Le R n'en compte aucune. Ici, elles sont
   saisies.

Limites déclarées (``KNOWN_GAPS``).
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

import numpy as np
import pandas as pd

from investment_calculator.modules.household_loans import Loan, loan_schedule
from investment_calculator.stochastic_models.leased_property import (
    FixedRentLease,
    leased_property_paths,
)

logger = logging.getLogger(__name__)

__all__ = [
    "KNOWN_GAPS", "RentalProperty", "in_current_euros", "leased_property_values",
    "loan_annuity", "property_flows", "property_values",
]

KNOWN_GAPS = [
    "La valeur du bien suit l'indice national de prix des logements du GSE : l'écart propre au "
    "bien (quartier, état) n'est pas modélisé. Le loyer saisi ne dépend pas du "
    "scénario.",
    "La revente, ses frais et l'impôt sur la plus-value ne sont pas encore portés : la "
    "valeur nette affichée est avant impôt.",
    "Les réductions d'impôt (Pinel, Malraux, Denormandie) ne sont pas portées : "
    "aucun millésime validé ne les décrit.",
    "Statut du bailleur privé : les plafonds de loyers et de ressources des "
    "locataires ne sont pas vérifiés, la réintégration des amortissements à la "
    "revente n'est pas portée, et la part de déduction au-delà du plafond annuel est "
    "perdue.",
    "La location meublée (LMNP) n'est pas portée : seule la location nue l'est.",
    "Régime réel : les charges déductibles sont celles saisies ; le plafond majoré du "
    "déficit pour rénovation énergétique n'est pas appliqué, et l'engagement de louer "
    "trois ans après un déficit imputé n'est pas vérifié. Un déficit qui dépasse le "
    "revenu global de l'année est perdu au lieu d'être reporté.",
    "L'achat de la résidence principale (fin du loyer versé) n'est pas encore porté.",
    "Valeur RN-IMO (leased_property_values, GSE stochastique seulement) : seuls les biens "
    "déjà détenus (achat cette année) sont valorisés par le bail ; un achat futur garde "
    "l'indice de prix des logements. Le rendement de marché à la relocation est celui du "
    "bien à l'achat, constant. Les loyers du scénario après le bail ne remplacent pas "
    "encore ceux du budget et de l'impôt, qui suivent l'évolution saisie.",
]


@dataclass(frozen=True)
class RentalProperty:
    """
    Bien loué nu, acheté à crédit.

    Attributes:
        name: libellé du bien.
        price: coût total de l'achat (prix, frais de notaire et d'agence), en euros.
        down_payment: apport, en euros ; le reste est emprunté.
        loan_rate: taux annuel du crédit (0,035 pour 3,5 %).
        loan_years: durée du crédit, en années.
        gross_yield: loyer annuel hors charges / ``price`` (0,04 pour 4 %).
        collected_share: part du loyer réellement encaissée, après vacance et
            impayés (0,9 pour 90 %). C'est l'assiette de l'impôt.
        annual_charges: charges du propriétaire de l'année d'achat (taxe
            foncière, copropriété non récupérable, assurance), en euros.
        rent_growth: évolution annuelle du loyer et des charges (0,015 pour 1,5 %).
        purchase_year: année de l'achat (0 = cette année).
        market_value: valeur du bien à l'achat, hors frais, en euros. Elle
            évolue ensuite selon les scénarios immobiliers (:func:`property_values`).
        landlord_status: niveau de loyer choisi au titre du statut du bailleur
            privé (``"intermediate"``, ``"social"``, ``"very_social"``), ou
            ``None`` hors de ce statut. Il ouvre une déduction pour amortissement
            au régime réel (:func:`household_tax.private_landlord_amortization`).
        housing_type: ``"new"`` (neuf) ou ``"renovated_old"`` (ancien rénové).
    """

    name: str
    price: float
    down_payment: float
    loan_rate: float
    loan_years: int
    gross_yield: float
    collected_share: float
    annual_charges: float
    rent_growth: float
    purchase_year: int
    market_value: float
    landlord_status: str | None = None
    housing_type: str = "new"

    def __post_init__(self) -> None:
        def fail(what: str, fix: str) -> None:
            raise ValueError(f"Bien « {self.name} » : {what}. {fix}")

        for field, value in (("prix", self.price), ("apport", self.down_payment),
                             ("charges", self.annual_charges),
                             ("valeur du bien", self.market_value)):
            if not math.isfinite(value) or value < 0:
                fail(f"{field} invalide ({value})", "Saisissez un montant positif.")
        if self.price <= 0:
            fail("prix nul", "Saisissez le coût total de l'achat.")
        if self.landlord_status not in (None, "intermediate", "social", "very_social"):
            fail(f"niveau de loyer « {self.landlord_status} » inconnu",
                 "Choisissez intermediate, social ou very_social, ou aucun statut.")
        if self.housing_type not in ("new", "renovated_old"):
            fail(f"type de logement « {self.housing_type} » inconnu",
                 "Choisissez new (neuf) ou renovated_old (ancien rénové).")
        if self.down_payment > self.price:
            fail(f"apport de {self.down_payment:,.0f} € pour un prix de {self.price:,.0f} €",
                 "L'apport ne peut pas dépasser le prix.")
        if not isinstance(self.loan_years, int) or self.loan_years < 0:
            fail(f"durée de crédit de {self.loan_years} an(s)",
                 "Donnez un nombre entier d'années, positif.")
        if self.down_payment < self.price and self.loan_years == 0:
            fail("emprunt sans durée", "Saisissez la durée du crédit, ou un apport égal au prix.")
        if not math.isfinite(self.loan_rate) or self.loan_rate < 0:
            fail(f"taux de crédit invalide ({self.loan_rate})",
                 "Saisissez un taux annuel positif, 0,035 pour 3,5 %.")
        if not math.isfinite(self.gross_yield) or self.gross_yield < 0:
            fail(f"rendement locatif invalide ({self.gross_yield})",
                 "Saisissez un rendement positif, 0,04 pour 4 %.")
        if not 0.0 <= self.collected_share <= 1.0:
            fail(f"part encaissée de {self.collected_share}", "Saisissez une part entre 0 et 1.")
        if not math.isfinite(self.rent_growth) or self.rent_growth <= -1:
            fail(f"évolution du loyer invalide ({self.rent_growth})",
                 "Saisissez un taux supérieur à −100 %, 0,015 pour 1,5 %.")
        if not isinstance(self.purchase_year, int) or self.purchase_year < 0:
            fail(f"achat à l'année {self.purchase_year}",
                 "Donnez une année à venir (0 = cette année).")

    @property
    def borrowed(self) -> float:
        """Montant emprunté, en euros."""
        return self.price - self.down_payment


def in_current_euros(prop: RentalProperty, inflation: float) -> RentalProperty:
    """
    Le bien saisi en euros d'aujourd'hui, exprimé en euros de son année
    d'achat, qui suivent l'inflation ``inflation`` chaque année.

    Prix, apport, valeur et charges de l'année d'achat sont revalorisés de
    l'inflation jusqu'à l'achat ; l'évolution saisie du loyer et des charges
    s'ajoute à l'inflation. Le crédit, calculé ensuite sur l'emprunt de
    l'année d'achat, reste fixe en euros : ses annuités ne suivent pas
    l'inflation.
    """
    if not math.isfinite(inflation) or inflation <= -1:
        raise ValueError(
            f"Inflation de {inflation} : donnez un taux annuel supérieur à −100 %, "
            "0,025 pour 2,5 %."
        )
    factor = (1 + inflation) ** prop.purchase_year
    return replace(
        prop, price=prop.price * factor, down_payment=prop.down_payment * factor,
        market_value=prop.market_value * factor, annual_charges=prop.annual_charges * factor,
        rent_growth=(1 + prop.rent_growth) * (1 + inflation) - 1,
    )


def loan_annuity(amount: float, rate: float, years: int) -> float:
    """
    Annuité constante qui rembourse ``amount`` en ``years`` ans au taux ``rate``.

    C'est l'inverse du calcul de l'emprunt de ``fct_discret_optim.R`` :
    emprunt = annuité × (1 − (1 + taux)^−n) / taux.
    """
    if amount == 0:
        return 0.0
    if years <= 0:
        raise ValueError(f"Emprunt de {amount:,.0f} € sur {years} an(s) : donnez une durée.")
    if rate == 0:
        return amount / years
    return amount * rate / (1 - (1 + rate) ** -years)


def property_flows(prop: RentalProperty, horizon: int) -> pd.DataFrame:
    """
    Flux du bien, années 0 à ``horizon``.

    Returns:
        Colonnes ``down_payment`` (apport, l'année d'achat), ``collected_rent``
        (loyers encaissés), ``charges``, ``interest``, ``principal`` et
        ``outstanding`` (capital restant dû en début d'année). Tous positifs.
    """
    if horizon < 1:
        raise ValueError(f"Horizon de {horizon} an(s) : il faut au moins un an.")
    index = pd.RangeIndex(horizon + 1, name="year")
    flows = pd.DataFrame(0.0, index=index, columns=[
        "down_payment", "collected_rent", "charges", "interest", "principal", "outstanding",
    ])
    start = prop.purchase_year
    if start > horizon:
        logger.info(
            "Bien « %s » acheté après l'horizon de %d ans : aucun flux.", prop.name, horizon
        )
        return flows
    owned = np.arange(horizon + 1 - start, dtype=float)
    growth = (1 + prop.rent_growth) ** owned
    flows.loc[start, "down_payment"] = prop.down_payment
    flows.loc[start:, "collected_rent"] = (
        prop.price * prop.gross_yield * prop.collected_share * growth
    )
    flows.loc[start:, "charges"] = prop.annual_charges * growth
    if prop.borrowed > 0:
        annuity = loan_annuity(prop.borrowed, prop.loan_rate, prop.loan_years)
        loan = Loan(prop.name, annuity, prop.loan_rate, prop.loan_years)
        schedule = loan_schedule(loan, max(horizon - start, 1)).iloc[: horizon + 1 - start]
        for column in ("interest", "principal", "outstanding"):
            flows.loc[start:, column] = schedule[column].to_numpy()
    return flows


def property_values(prop: RentalProperty, house_price_returns: np.ndarray) -> np.ndarray:
    """
    Valeur du bien en début de chaque année, scénario par scénario.

    Le prix suit l'indice de prix des logements du GSE
    (``house_price_return``, :mod:`~investment_calculator.modules.house_prices`),
    distinct du rendement total immobilier : les loyers du bien sont ceux saisis
    (:func:`property_flows`), rien n'est retranché du prix.

    Args:
        house_price_returns: ``house_price_return`` du GSE, [scénarios,
            années] ; la colonne ``k`` couvre l'année ``k`` à ``k + 1``.

    Returns:
        [scénarios, années + 1], nul avant l'achat.
    """
    returns = np.asarray(house_price_returns, dtype=float)
    if returns.ndim != 2:
        raise ValueError(
            "Rendements du prix des logements attendus en [scénarios, années] : "
            "passez la série house_price_return du GSE, une ligne par scénario."
        )
    n_scenarios, horizon = returns.shape
    values = np.zeros((n_scenarios, horizon + 1))
    start = prop.purchase_year
    if start > horizon:
        return values
    growth = np.cumprod(1.0 + returns[:, start:], axis=1)
    values[:, start] = prop.market_value
    values[:, start + 1:] = prop.market_value * growth
    return values


def leased_property_values(
    prop: RentalProperty,
    valuation: Mapping[str, Any],
    lease_years: int,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Valeur et loyers d'un bien loué selon RN-IMO, scénario par scénario.

    Le bail en cours à l'achat fixe ``lease_years`` loyers nets en euros : le
    loyer encaissé de l'année d'achat (vacance déduite) moins les charges du
    propriétaire, qui suivent ensuite l'évolution saisie. L'impôt n'est pas
    retiré : c'est une valeur de marché, l'impôt passe par le budget. Ces
    loyers sont valorisés en zéro-coupons Hull-White ; le reste du bien est la
    valeur libre H, qui suit l'indice immobilier de rendement total du
    scénario (prime de risque immobilière comprise en monde réel) moins le
    rendement de marché y. Après le bail, le bien est reloué au rendement y.
    y est celui du bien à l'achat, y = ln(1 + loyer net / valeur) : aucune
    hypothèse de marché supplémentaire.

    Args:
        prop: le bien, acheté cette année (``purchase_year = 0``).
        valuation: ``ScenarioGenerator.generate(...)['valuation']``, chemin
            stochastique ; grille annuelle, colonne 0 = aujourd'hui.
        lease_years: durée du bail, hypothèse de marché ``rental_lease``.

    Returns:
        ``(values, rents)``, [scénarios, années + 1] chacun : valeur du bien en
        début d'année et loyer net de charges de l'année écoulée.

    Raises:
        NotImplementedError: bien acheté dans le futur (lacune déclarée).
        ValueError: grille non annuelle, bien sans valeur ou sans loyer.
    """
    if prop.purchase_year != 0:
        raise NotImplementedError(
            f"Bien « {prop.name} » acheté dans {prop.purchase_year} an(s) : la valeur "
            "RN-IMO ne porte que sur un bien déjà détenu. Utilisez property_values "
            "(indice de prix des logements) pour un achat futur."
        )
    rates = valuation['hull_white']
    if rates.dt != 1.0:
        raise ValueError(
            f"Pas de temps de {rates.dt} an : la valeur d'un bien loué suit la grille "
            "annuelle du budget. Générez les scénarios avec timestep = 1."
        )
    if prop.market_value <= 0:
        raise ValueError(
            f"Bien « {prop.name} » sans valeur : saisissez sa valeur à l'achat."
        )
    first_rent = prop.price * prop.gross_yield * prop.collected_share - prop.annual_charges
    if first_rent <= 0:
        raise ValueError(
            f"Bien « {prop.name} » sans loyer net : le loyer encaissé ne couvre pas les "
            "charges, ou le bien n'est pas loué. La valeur RN-IMO suppose un loyer net "
            "positif : vérifiez le rendement locatif, la part encaissée et les charges."
        )
    rents = first_rent * (1 + prop.rent_growth) ** np.arange(lease_years)
    lease = FixedRentLease(
        rents=rents, market_yield=float(np.log1p(first_rent / prop.market_value))
    )
    paths = leased_property_paths(
        rates,
        valuation['short_rates'],
        valuation['real_estate_log_returns'],
        lease,
        prop.market_value,
    )
    return paths.value, paths.rent
