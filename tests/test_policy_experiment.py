"""Régimes contrefactuels et réponse d'un agent à une réforme."""

import numpy as np
import pandas as pd
import pytest

from investment_calculator.modules import policy_experiment as pe
from investment_calculator.modules.net_returns import TaxProfile
from investment_calculator.modules.placements import build_gross_placements
from investment_calculator.modules.scenario_generator import ScenarioGenerator
from investment_calculator.placement_catalog import load_placement_catalog

CATALOG = load_placement_catalog("fr-2026")


def _wrapper(catalog, wrapper_id):  # type: ignore[no-untyped-def]
    return next(w for w in catalog.regime.document["wrappers"] if w["id"] == wrapper_id)


@pytest.fixture(scope="module")
def gross():  # type: ignore[no-untyped-def]
    gen = ScenarioGenerator(random_seed=42).generate({
        "num_scenarios": 200, "time_horizon": 30, "timestep": 1.0, "use_stochastic": True,
        "currency": "EUR", "filter_explosive_rates": False,
        "yield_curve_id": "eiopa-fr-2026-09"})
    return build_gross_placements(gen["scenarios"], CATALOG)


def test_contrefactuel_ne_touche_pas_au_regime_valide() -> None:
    reform = pe.counterfactual_catalog(CATALOG, "pea-300k", contribution_limits={"pea": 300_000},
                                       allowance_factors={"assurance_vie": 2.0})
    assert _wrapper(reform, "pea")["contribution_limit"] == 300_000
    assert _wrapper(CATALOG, "pea")["contribution_limit"] == 150_000
    rules = [r for r in _wrapper(reform, "assurance_vie")["withdrawal_rules"] if "allowance" in r]
    assert rules and all(r["allowance"]["amount_single"] == 9200 for r in rules)
    assert reform.regime.id == "fr-2026+reforme:pea-300k"
    assert CATALOG.regime.id == "fr-2026"


def test_plafond_supprime() -> None:
    reform = pe.counterfactual_catalog(CATALOG, "x", contribution_limits={"pea": None})
    assert _wrapper(reform, "pea")["contribution_limit"] is None


@pytest.mark.parametrize("kwargs", [{"contribution_limits": {"inconnue": 1.0}},
                                    {"contribution_limits": {"pea": 0.0}},
                                    {"allowance_factors": {"assurance_vie": -1.0}},
                                    {"allowance_factors": {"pea": 2.0}}])
def test_reformes_invalides(kwargs) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises((KeyError, ValueError)):
        pe.counterfactual_catalog(CATALOG, "x", **kwargs)


def test_reforme_neutre_gain_nul(gross) -> None:  # type: ignore[no-untyped-def]
    same = pe.counterfactual_catalog(CATALOG, "neutre")
    profile = TaxProfile(invested_amount=300_000, marginal_income_tax_rate=0.3)
    e = pe.reform_effect(gross, CATALOG, same, profile, horizon=20,
                         total_contributions=300_000, risk_aversion=3.0)
    assert e.gain == pytest.approx(0.0, abs=1e-12)


def test_relever_le_plafond_ne_coute_rien(gross) -> None:  # type: ignore[no-untyped-def]
    """Plus de place dans le PEA élargit l'ensemble admissible : le gain est ≥ 0."""
    reform = pe.counterfactual_catalog(CATALOG, "sans", contribution_limits={"pea": None})
    for total in (50_000, 600_000):
        profile = TaxProfile(invested_amount=total, marginal_income_tax_rate=0.3)
        e = pe.reform_effect(gross, CATALOG, reform, profile,
                             horizon=20, total_contributions=total, risk_aversion=3.0)
        assert e.gain >= -1e-9
    assert e.gain > 0  # à 600 000 € le plafond de 150 000 € mord


def test_baisser_le_plafond_coute_quand_il_mord(gross) -> None:  # type: ignore[no-untyped-def]
    reform = pe.counterfactual_catalog(CATALOG, "75k", contribution_limits={"pea": 75_000})
    e = pe.reform_effect(gross, CATALOG, reform, TaxProfile(invested_amount=400_000,
                                                                marginal_income_tax_rate=0.3),
                         horizon=20, total_contributions=400_000, risk_aversion=3.0)
    assert e.gain < 0
    assert e.weights_reform["pea_actions"] * 400_000 <= 75_000 + 1.0


def test_reforme_neutre_cout_nul(gross) -> None:  # type: ignore[no-untyped-def]
    same = pe.counterfactual_catalog(CATALOG, "neutre")
    profile = TaxProfile(invested_amount=300_000, marginal_income_tax_rate=0.3)
    e = pe.reform_effect(gross, CATALOG, same, profile, horizon=20,
                         total_contributions=300_000, risk_aversion=3.0)
    assert e.expected_tax_base > 0
    assert e.fiscal_cost == pytest.approx(0.0, abs=1e-6)


def test_supprimer_l_abattement_av_ne_coute_rien_a_l_etat(gross) -> None:  # type: ignore[no-untyped-def]
    """Un agent très averse détient de l'AV : sans abattement, l'État y gagne."""
    reform = pe.counterfactual_catalog(CATALOG, "av0", allowance_factors={"assurance_vie": 0.0})
    profile = TaxProfile(invested_amount=100_000, marginal_income_tax_rate=0.3)
    e = pe.reform_effect(gross, CATALOG, reform, profile, horizon=20,
                         total_contributions=100_000, risk_aversion=30.0)
    assert e.weights_base.filter(like="av_").sum() > 0.1
    assert e.fiscal_cost < 0
    assert e.gain < 0


def test_agregation_par_csp() -> None:
    costs = pd.DataFrame({"csp": ["cadre", "cadre", "ouvrier"], "agent": [0, 1, 0],
                          "horizon": [10, 20, 10], "v": [100.0, 0.0, 50.0]})
    households = pd.Series({"cadre": 1000.0, "ouvrier": 10.0})
    out = pe.aggregate_fiscal_cost(costs, households)
    assert out.loc["cadre", "v"] == pytest.approx(1000 * (10.0 + 0.0) / 2)
    assert out.loc["ouvrier", "v"] == pytest.approx(10 * 5.0)
    assert out.loc["total", "v"] == pytest.approx(5000 + 50)
    with pytest.raises(KeyError):
        pe.aggregate_fiscal_cost(costs, pd.Series({"cadre": 1.0}))


def test_echelle_de_l_assurance_vie(gross) -> None:  # type: ignore[no-untyped-def]
    # Évaluée au montant qu'elle reçoit, l'AV n'est jamais moins présente que si on
    # l'évalue comme si elle recevait tous les versements (abattement dilué).
    same = pe.counterfactual_catalog(CATALOG, "neutre")
    profile = TaxProfile(invested_amount=300_000, marginal_income_tax_rate=0.3)
    kwargs = {"horizon": 25, "total_contributions": 300_000, "risk_aversion": 3.0}
    whole = pe.reform_effect(gross, CATALOG, same, profile, **kwargs)
    scaled = pe.reform_effect(gross, CATALOG, same, profile, at_wrapper_scale=True, **kwargs)
    av = pe.wrapper_weights(CATALOG, scaled.weights_base).get("assurance_vie", 0.0)
    av_whole = pe.wrapper_weights(CATALOG, whole.weights_base).get("assurance_vie", 0.0)
    assert av >= av_whole - 1e-6
    assert scaled.weights_base.sum() == pytest.approx(1.0)
    assert scaled.gain == pytest.approx(0.0, abs=1e-12)


def test_echelle_retient_le_meilleur_point_de_la_grille(gross) -> None:  # type: ignore[no-untyped-def]
    # Le résultat est l'un des points de grille, et sa part d'AV est un multiple de 1 %.
    profile = TaxProfile(invested_amount=200_000, marginal_income_tax_rate=0.3, couple=True)
    w, ce, _ = pe.optimal_allocation(gross, CATALOG, profile, 25, 200_000, 3.0,
                                     at_wrapper_scale=True)
    av = pe.wrapper_weights(CATALOG, w).get("assurance_vie", 0.0)
    assert av * 100 == pytest.approx(round(av * 100), abs=1e-4)
    _, ce_without, _ = pe.optimal_allocation(gross, CATALOG, profile, 25, 200_000, 3.0,
                                             at_wrapper_scale=False)
    assert np.isfinite(ce) and np.isfinite(ce_without)


def test_enveloppes_dont_l_impot_depend_du_montant() -> None:
    assert pe.scale_dependent_wrappers(CATALOG) == ["assurance_vie"]
