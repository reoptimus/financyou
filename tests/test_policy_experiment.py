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


def test_ramener_dans_les_plafonds() -> None:
    """300 000 € de PEA sous un plafond de 150 000 € : la moitié passe en CTO actions."""
    w = pd.Series({"pea_actions": 0.6, "cto_obligations": 0.4})
    out = pe.within_base_limits(w, CATALOG, 500_000)
    assert out["pea_actions"] * 500_000 == pytest.approx(150_000)
    assert out["cto_actions"] == pytest.approx(0.3)
    assert out.sum() == pytest.approx(1.0)
    assert pe.within_base_limits(w, CATALOG, 100_000).equals(w.astype(float))


def test_decomposition_mecanique_et_comportement(gross) -> None:  # type: ignore[no-untyped-def]
    reform = pe.counterfactual_catalog(CATALOG, "sans", contribution_limits={"pea": None})
    profile = TaxProfile(invested_amount=600_000, marginal_income_tax_rate=0.3)
    e = pe.reform_effect(gross, CATALOG, reform, profile, horizon=20,
                         total_contributions=600_000, risk_aversion=3.0)
    assert e.mechanical_cost + e.behavioral_cost == pytest.approx(e.fiscal_cost)
    assert e.fiscal_cost_by_scenario.mean() == pytest.approx(e.fiscal_cost)
    # Plus de PEA à allocation donnée : l'État perd (PEA moins imposé que le CTO).
    assert e.weights_reform["pea_actions"] * 600_000 > 150_000
    assert e.mechanical_cost > 0


def test_intervalle_bootstrap() -> None:
    import numpy as np
    costs = pd.DataFrame({"csp": ["cadre"] * 4 + ["ouvrier"] * 2, "agent": range(6),
                          "horizon": [10] * 6, "v": [100.0, 120.0, 80.0, 100.0, 0.0, 0.0],
                          "nul": [0.0] * 6})
    households = pd.Series({"cadre": 10.0, "ouvrier": 5.0})
    out = pe.bootstrap_fiscal_cost(costs, households, n_boot=200, rng=np.random.default_rng(0))
    assert out.loc["v", "estimate"] == pytest.approx(100.0)
    assert out.loc["v", "low"] <= 100.0 <= out.loc["v", "high"]
    assert bool(out.loc["v", "significant"])
    assert not bool(out.loc["nul", "significant"])


def test_agregation_par_scenario() -> None:
    index = pd.MultiIndex.from_tuples([("cadre", "s0"), ("cadre", "s1"),
                                       ("ouvrier", "s0"), ("ouvrier", "s1")])
    mean = pd.DataFrame({"v": [10.0, -2.0, 1.0, 1.0]}, index=index)
    out = pe.aggregate_by_scenario(mean, pd.Series({"cadre": 100.0, "ouvrier": 10.0}))
    assert out.loc["s0", "v"] == pytest.approx(1010.0)
    assert out.loc["s1", "v"] == pytest.approx(-190.0)


def test_versements_existants_reduisent_la_place_du_pea(gross) -> None:  # type: ignore[no-untyped-def]
    """Sans versement existant, 100 000 € tiennent dans le PEA ; avec 120 000 € déjà
    versés, il ne reste que 30 000 € de place et relever le plafond rapporte."""
    reform = pe.counterfactual_catalog(CATALOG, "sans", contribution_limits={"pea": None})
    profile = TaxProfile(invested_amount=100_000, marginal_income_tax_rate=0.3)
    free = pe.reform_effect(gross, CATALOG, reform, profile, horizon=20,
                            total_contributions=100_000, risk_aversion=3.0)
    full = pe.reform_effect(gross, CATALOG, reform, profile, horizon=20,
                            total_contributions=100_000, risk_aversion=3.0,
                            existing_contributions={"pea": 120_000})
    pea_base = full.weights_base.filter(like="pea").sum() * 100_000
    assert pea_base <= 30_000 + 1.0
    assert full.gain >= free.gain - 1e-9
    if free.weights_base.filter(like="pea").sum() * 100_000 > 30_000 + 1.0:
        assert full.gain > 0


def test_versements_existants_negatifs_refuses(gross) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ValueError, match="positif ou nul"):
        pe.reform_effect(gross, CATALOG, CATALOG, TaxProfile(invested_amount=1000),
                         horizon=10, total_contributions=1000, risk_aversion=3.0,
                         existing_contributions={"pea": -1.0})


def test_pea_existant_nul_sans_valeurs_mobilieres() -> None:
    rng = np.random.default_rng(0)
    assert pe.draw_existing_pea(False, 1e6, CATALOG.regime, rng) == 0.0


def test_pea_existant_suit_la_repartition_bdf() -> None:
    """Sur 20 000 tirages, la part des plans par tranche est celle de la Banque de
    France, et aucun montant ne dépasse le plafond du régime."""
    rng = np.random.default_rng(1)
    table = pe.load_pea_contributions()
    draws = np.array([pe.draw_existing_pea(True, 1e7, CATALOG.regime, rng, table)
                      for _ in range(20_000)])
    limit = _wrapper(CATALOG, "pea")["contribution_limit"]
    assert draws.max() <= limit
    edges = list(table["cumulative_contributions_from"]) + [limit]
    counts, _ = np.histogram(draws, bins=edges)
    np.testing.assert_allclose(counts / len(draws) * 100, table["share_plans"], atol=1.0)


def test_pea_existant_borne_par_le_patrimoine() -> None:
    rng = np.random.default_rng(2)
    draws = [pe.draw_existing_pea(True, 5_000.0, CATALOG.regime, rng) for _ in range(200)]
    assert max(draws) <= 5_000.0
    assert pe.draw_existing_pea(True, -10_000.0, CATALOG.regime, rng) == 0.0


def test_pea_existant_refuse_un_regime_sans_plafond() -> None:
    reform = pe.counterfactual_catalog(CATALOG, "sans", contribution_limits={"pea": None})
    with pytest.raises(ValueError, match="plafond PEA"):
        pe.draw_existing_pea(True, 1e6, reform.regime, np.random.default_rng(0))


def test_ramener_dans_les_plafonds_avec_versements_existants() -> None:
    """120 000 € déjà versés : il ne reste que 30 000 € de place dans le PEA."""
    w = pd.Series({"pea_actions": 0.5, "cto_obligations": 0.5})
    out = pe.within_base_limits(w, CATALOG, 100_000, existing_contributions={"pea": 120_000})
    assert out["pea_actions"] * 100_000 == pytest.approx(30_000)
    assert out["cto_actions"] == pytest.approx(0.2)
