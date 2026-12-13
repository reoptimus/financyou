"""Réduction d'impôt pour frais de dépendance et d'hébergement en Ehpad (CGI 199 quindecies)."""

from __future__ import annotations

import copy
from dataclasses import replace

import numpy as np
import pytest

from investment_calculator.modules.household_budget import Earner, household_budget
from investment_calculator.modules.household_tax import (
    care_home_tax_advantages,
    load_care_home_reduction,
)
from investment_calculator.tax_regime import TaxRegime, load_regime
from web_ui.pipeline import build_projects, care_home_costs

FR = load_regime("FR", 2026)


def _validated(regime: TaxRegime = FR) -> TaxRegime:
    document = copy.deepcopy(regime.document)
    document["income_tax"]["care_home_reduction"]["validation"]["validated_by"] = "Test"
    return replace(regime, document=document)


def _retiree_budget(regime: TaxRegime, pension: float, stays: list, **kwargs) -> object:
    """Un retraité seul, pension imposable constante, horizon de 3 ans."""
    retiree = Earner(pension / 0.5, 0.0, 0, 0.5)
    return household_budget(regime, [retiree], horizon=3, current_expenses=0.0, rent=0.0,
                            expenses_follow_income=False, care_home_costs=stays, **kwargs)


STAY = [0.0, 24_000.0, 24_000.0, 0.0]


def test_validee_par_une_personne() -> None:
    """Valeurs relues et validées par SebG le 2026-12-13."""
    rule = load_care_home_reduction(FR)
    assert rule is not None and rule.validated_by == "SebG"


def test_non_validee_elle_n_est_pas_comptee() -> None:
    document = copy.deepcopy(FR.document)
    document["income_tax"]["care_home_reduction"]["validation"]["validated_by"] = None
    unvalidated = replace(FR, document=document)
    assert load_care_home_reduction(unvalidated) is None
    with_stay = _retiree_budget(unvalidated, 40_000.0, [STAY])
    without = _retiree_budget(unvalidated, 40_000.0, [])
    np.testing.assert_allclose(with_stay["income_tax"], without["income_tax"])
    np.testing.assert_allclose(with_stay["care_home_reduction"], 0.0)


def test_valeurs_du_regime() -> None:
    rule = load_care_home_reduction(_validated())
    assert rule is not None
    assert (rule.rate, rule.expense_cap_per_person, rule.refundable) == (0.25, 10_000.0, False)


def test_a_la_main_25_pour_cent_du_reste_a_charge_plafonne() -> None:
    """2 000 € par mois : 24 000 € plafonnés à 10 000 €, 2 500 € de réduction."""
    regime = _validated()
    with_stay = _retiree_budget(regime, 40_000.0, [STAY])
    without = _retiree_budget(regime, 40_000.0, [])
    assert without["income_tax"].iloc[1] > 2_500.0
    np.testing.assert_allclose(without["income_tax"] - with_stay["income_tax"],
                               [0.0, 2_500.0, 2_500.0, 0.0])
    np.testing.assert_allclose(with_stay["care_home_reduction"], [0.0, 2_500.0, 2_500.0, 0.0])
    np.testing.assert_allclose(with_stay["free_savings"] - without["free_savings"],
                               [0.0, 2_500.0, 2_500.0, 0.0])
    # Sous le plafond : 25 % du reste à charge.
    small = _retiree_budget(regime, 40_000.0, [[0.0, 6_000.0, 0.0, 0.0]])
    assert small["care_home_reduction"].iloc[1] == pytest.approx(1_500.0)


def test_une_reduction_ne_fait_qu_annuler_l_impot() -> None:
    regime = _validated()
    without = _retiree_budget(regime, 20_000.0, [])
    tax = without["income_tax"].iloc[1]
    assert 0 < tax < 2_500.0
    with_stay = _retiree_budget(regime, 20_000.0, [STAY])
    assert with_stay["income_tax"].iloc[1] == pytest.approx(0.0)
    assert with_stay["care_home_reduction"].iloc[1] == pytest.approx(tax)


def test_un_plafond_par_personne_hebergee() -> None:
    regime = _validated()
    without = _retiree_budget(regime, 80_000.0, [])
    two = _retiree_budget(regime, 80_000.0, [STAY, STAY])
    assert (without["income_tax"] - two["income_tax"]).iloc[1] == pytest.approx(5_000.0)


def test_en_euros_de_chaque_annee_avec_l_inflation() -> None:
    """Frais saisis en euros d'aujourd'hui ; plafond revalorisé comme les prix."""
    regime = _validated()
    with_stay = _retiree_budget(regime, 80_000.0, [STAY], inflation=0.02)
    np.testing.assert_allclose(with_stay["care_home_reduction"],
                               [0.0, 2_500.0 * 1.02, 2_500.0 * 1.02**2, 0.0])


def test_frais_mal_formes_refuses() -> None:
    rule = load_care_home_reduction(_validated())
    assert rule is not None
    with pytest.raises(ValueError, match="de 0 à 3"):
        care_home_tax_advantages(rule, [[0.0, 1.0]], horizon=3)
    with pytest.raises(ValueError, match="positif"):
        care_home_tax_advantages(rule, [[0.0, -1.0, 0.0, 0.0]], horizon=3)


def test_les_projets_maison_de_retraite_donnent_les_frais_en_euros_d_aujourd_hui() -> None:
    rows = [
        {'name': 'Ehpad', 'start_year': 1, 'initial_payment': 24_000.0,
         'annual_payment': 24_000.0, 'duration_years': 1, 'resale': 0.0,
         'template': 'care_home'},
        {'name': 'Voyage', 'start_year': 1, 'initial_payment': 5_000.0,
         'annual_payment': 0.0, 'duration_years': 0, 'resale': 0.0, 'template': 'one_off'},
    ]
    projects = [replace(p, inflation=0.02) for p in build_projects(rows)]
    assert [p.care_home for p in projects] == [True, False]
    (costs,) = care_home_costs(projects, 3)
    np.testing.assert_allclose(costs, STAY)
