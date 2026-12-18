"""Bonification du fonds en euros liée aux UC (variante, choix de seb du 2026-12-18)."""

from __future__ import annotations

import copy
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from investment_calculator.modules import policy_experiment as pe
from investment_calculator.modules.net_returns import TaxProfile
from investment_calculator.modules.placements import (
    build_gross_placements,
    load_uc_linked_bonus,
)
from investment_calculator.modules.scenario_generator import ScenarioGenerator
from investment_calculator.placement_catalog import PlacementCatalog, load_placement_catalog

CATALOG = load_placement_catalog("fr-2026")


def _scenarios(n_scenarios: int = 3, years: int = 4) -> pd.DataFrame:
    rng = np.random.default_rng(0)
    n = n_scenarios * years
    return pd.DataFrame({
        "scenario_id": np.repeat(np.arange(n_scenarios), years),
        "time_period": np.tile(np.arange(1, years + 1, dtype=float), n_scenarios),
        "interest_rate": rng.uniform(0.01, 0.04, n),
        "long_rate_10y": rng.uniform(0.02, 0.05, n),
        "stock_return": rng.normal(0.06, 0.2, n),
        "real_estate_return": rng.normal(0.04, 0.05, n),
        "bond_return": rng.uniform(0.0, 0.05, n),
        "inflation": rng.uniform(0.0, 0.03, n),
    })


def test_valeurs_non_validees_refusees() -> None:
    with pytest.raises(ValueError, match="validated_by"):
        load_uc_linked_bonus(CATALOG)


def test_regle_lue_du_catalogue() -> None:
    rule = load_uc_linked_bonus(CATALOG, allow_unvalidated=True)
    support = CATALOG.placement("av_fonds_euros")["support"]["uc_linked_bonus"]
    assert rule.fund_id == "av_fonds_euros"
    assert set(rule.uc_ids) == {"av_uc_actions", "av_scpi"}
    assert rule.base_rate_offset == support["base_rate_offset"]
    assert rule.bonus_rate == support["bonus_rate"]
    assert rule.min_uc_share == support["min_uc_share"]
    assert rule.bonus_years == support["bonus_years"]


def test_sans_regle_aucune_bonification_decrite() -> None:
    document = copy.deepcopy(CATALOG.document)
    for p in document["placements"]:
        p["support"].pop("uc_linked_bonus", None)
    bare = PlacementCatalog(document=document, source=CATALOG.source, regime=CATALOG.regime)
    with pytest.raises(ValueError, match="exactement une"):
        load_uc_linked_bonus(bare, allow_unvalidated=True)


def test_taux_sans_bonification_puis_bonification_les_premieres_annees() -> None:
    scenarios = _scenarios()
    rule = replace(load_uc_linked_bonus(CATALOG, allow_unvalidated=True), bonus_years=2)
    ids = ["av_fonds_euros", "av_uc_actions"]
    default = build_gross_placements(scenarios, CATALOG, ids)
    without = build_gross_placements(scenarios, CATALOG, ids, uc_bonus=rule)
    with_bonus = build_gross_placements(scenarios, CATALOG, ids, uc_bonus=rule,
                                        bonus_active=True)
    fee = CATALOG.placement("av_fonds_euros")["fees"]["annual_rate"]
    # Les UC ne changent pas ; le fonds perd l'écart (taux servi au-dessus du plancher ici).
    pd.testing.assert_series_equal(without["av_uc_actions"], default["av_uc_actions"])
    gap = (default["av_fonds_euros"] - without["av_fonds_euros"]).to_numpy()
    floor = CATALOG.placement("av_fonds_euros")["support"]["floor_rate"]
    served_default = (default["av_fonds_euros"].to_numpy() + fee) / (1 - fee)
    above = served_default + rule.base_rate_offset >= floor
    np.testing.assert_allclose(gap[above], -rule.base_rate_offset * (1 - fee))
    # La bonification ne porte que sur les bonus_years premières années.
    bonus = (with_bonus["av_fonds_euros"] - without["av_fonds_euros"])
    years = bonus.index.get_level_values("time_period").to_numpy()
    np.testing.assert_allclose(bonus.to_numpy()[years <= 2], rule.bonus_rate * (1 - fee))
    np.testing.assert_allclose(bonus.to_numpy()[years > 2], 0.0, atol=1e-15)


@pytest.fixture(scope="module")
def gross_pair():  # type: ignore[no-untyped-def]
    gen = ScenarioGenerator(random_seed=42).generate({
        "num_scenarios": 200, "time_horizon": 20, "timestep": 1.0, "use_stochastic": True,
        "currency": "EUR", "filter_explosive_rates": False,
        "yield_curve_id": "eiopa-fr-2026-09"})
    rule = replace(load_uc_linked_bonus(CATALOG, allow_unvalidated=True), bonus_years=20)
    ids = ["av_fonds_euros", "av_uc_actions", "cto_obligations", "livret_a"]
    return (rule,
            build_gross_placements(gen["scenarios"], CATALOG, ids, uc_bonus=rule),
            build_gross_placements(gen["scenarios"], CATALOG, ids, uc_bonus=rule,
                                   bonus_active=True))


def test_optimum_bonifie_respecte_la_part_d_uc(gross_pair) -> None:  # type: ignore[no-untyped-def]
    rule, without, with_bonus = gross_pair
    profile = TaxProfile(invested_amount=200_000, marginal_income_tax_rate=0.3)
    w, _, _ = pe.optimal_allocation(with_bonus, CATALOG, profile, 15, 200_000, 3.0,
                                    uc_floor=rule)
    contract = w["av_uc_actions"] + w["av_fonds_euros"]
    assert w["av_uc_actions"] >= rule.min_uc_share * contract - 1e-6


def test_le_meilleur_des_deux_optima(gross_pair) -> None:  # type: ignore[no-untyped-def]
    rule, without, with_bonus = gross_pair
    profile = TaxProfile(invested_amount=200_000, marginal_income_tax_rate=0.3)
    _, ce0, _ = pe.optimal_allocation(without, CATALOG, profile, 15, 200_000, 3.0)
    _, ce1, _ = pe.optimal_allocation(with_bonus, CATALOG, profile, 15, 200_000, 3.0,
                                      uc_floor=rule)
    _, ce, _, taken = pe.optimal_allocation_uc_bonus(without, with_bonus, CATALOG, rule,
                                                     profile, 15, 200_000, 3.0)
    assert ce == pytest.approx(max(ce0, ce1))
    assert taken == (ce1 > ce0)
