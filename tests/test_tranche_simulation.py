"""
Projection d'un plan par tranches : cohérence avec la projection à allocation
unique, retraits et impôt à la date du retrait, réinvestissement du surplus.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from investment_calculator.modules.capital_tranches import split_into_tranches
from investment_calculator.modules.net_returns import TaxProfile
from investment_calculator.modules.tranche_simulation import (
    plan_horizons,
    simulate_tranche_plan,
)
from investment_calculator.modules.wealth_simulation import Holding, simulate_wealth
from investment_calculator.placement_catalog import load_placement_catalog
from investment_calculator.wrapper_tax import liquidation_tax

FR_2026 = load_placement_catalog("fr-2026")
PROFILE = TaxProfile(invested_amount=1.0)
PLACEMENTS = ["pea_actions", "av_uc_actions", "cto_actions", "cto_obligations", "livret_a",
              "av_fonds_euros"]


def _gross(n_scenarios: int = 40, n_periods: int = 10, seed: int = 7) -> pd.DataFrame:
    """GSE+ synthétique, sans SCPI : rendements aléatoires, Livret A fixe."""
    rng = np.random.default_rng(seed)
    index = pd.MultiIndex.from_product(
        [[f"s{i:02d}" for i in range(n_scenarios)], [float(t + 1) for t in range(n_periods)]],
        names=["scenario_id", "time_period"],
    )
    columns = {pid: 0.04 + 0.12 * rng.standard_normal(len(index)) for pid in PLACEMENTS}
    columns["livret_a"] = np.full(len(index), 0.02)
    return pd.DataFrame(columns, index=index)


def _same_weights(horizons: list[int], **w: float) -> pd.DataFrame:
    weights = pd.Series(w, dtype=float)
    return pd.DataFrame({h: weights for h in horizons})


def test_sans_retrait_et_avec_une_seule_repartition_on_retrouve_simulate_wealth() -> None:
    # Une courbe qui ne fait que monter : toutes les tranches restent placées à
    # l'horizon. Avec la même répartition à toutes les durées, le plan doit
    # redonner, scénario par scénario, la projection à allocation unique.
    gross = _gross()
    # Rien n'arrive à l'horizon : simulate_wealth y prélèverait des frais d'entrée
    # sur un versement aussitôt liquidé, le plan le garde en liquide (voir plus bas).
    flows = np.array([5_000.0, 3_000.0, 3_000.0, 0.0, 4_000.0, 3_000.0, 0.0])
    curve = np.cumsum(flows)
    tranches = split_into_tranches(curve)
    weights = {"pea_actions": 0.5, "av_uc_actions": 0.3, "cto_actions": 0.2}
    holding = Holding("pea_actions", value=12_000.0, contributions=9_000.0, years_held=3.0)
    plan = simulate_tranche_plan(
        gross, FR_2026, PROFILE, tranches, _same_weights(plan_horizons(tranches), **weights),
        (holding,),
    )
    single = simulate_wealth(
        gross, FR_2026, PROFILE, pd.Series(weights), flows, 6, (holding,)
    )
    np.testing.assert_allclose(plan.net_terminal, single.net_terminal, rtol=1e-12)
    np.testing.assert_allclose(plan.value_paths, single.value_paths, rtol=1e-12)
    assert plan.contributions == pytest.approx(flows.sum())
    assert plan.withdrawals == []


def test_l_epargne_qui_arrive_a_l_horizon_n_est_pas_placee() -> None:
    gross = _gross()
    tranches = split_into_tranches([5_000.0, 5_000.0, 8_000.0])
    plan = simulate_tranche_plan(gross, FR_2026, PROFILE, tranches,
                                 _same_weights(plan_horizons(tranches), livret_a=1.0))
    assert plan.unplaced == 3_000.0
    np.testing.assert_allclose(plan.net_terminal, 5_000.0 * 1.02 ** 2 + 3_000.0)


def test_une_tranche_retiree_est_liquidee_a_sa_date() -> None:
    # 10 000 € placés en PEA de l'année 0 à 3, retirés pour un projet de 10 000 €.
    gross = _gross()
    tranches = split_into_tranches([20_000.0, 20_000.0, 20_000.0, 10_000.0, 10_000.0, 10_000.0])
    weights = _same_weights(plan_horizons(tranches), pea_actions=1.0)
    plan = simulate_tranche_plan(gross, FR_2026, PROFILE, tranches, weights)
    [withdrawal] = plan.withdrawals
    assert (withdrawal.year, withdrawal.amount) == (3, 10_000.0)
    alone = simulate_wealth(gross, FR_2026, PROFILE, pd.Series({"pea_actions": 1.0}),
                            np.array([10_000.0, 0.0, 0.0, 0.0]), 3)
    np.testing.assert_allclose(withdrawal.net_value, alone.net_terminal, rtol=1e-12)
    assert 0.0 < withdrawal.funded_share < 1.0


def test_le_surplus_est_reinvesti_jusqu_a_l_horizon() -> None:
    # Livret A à 2 % sans impôt : la tranche retirée rapporte un surplus certain,
    # réinvesti à l'année du retrait jusqu'à l'horizon.
    gross = _gross()
    tranches = split_into_tranches([10_000.0, 10_000.0, 0.0, 0.0, 0.0])
    weights = _same_weights(plan_horizons(tranches), livret_a=1.0)
    plan = simulate_tranche_plan(gross, FR_2026, PROFILE, tranches, weights)
    surplus = 10_000.0 * (1.02 ** 2 - 1.0)
    np.testing.assert_allclose(plan.withdrawals[0].surplus, surplus)
    np.testing.assert_allclose(plan.net_terminal, surplus * 1.02 ** 2)
    np.testing.assert_allclose(
        plan.value_paths[:, 2:], np.tile(surplus * 1.02 ** np.arange(3), (40, 1))
    )


def test_un_deficit_est_preleve_sur_le_capital_place() -> None:
    gross = _gross()
    # Le capital long reste en Livret A ; la tranche courte est en actions de PEA.
    tranches = split_into_tranches([30_000.0, 30_000.0, 30_000.0, 20_000.0, 20_000.0])
    weights = pd.DataFrame({
        3: pd.Series({"pea_actions": 1.0}),
        1: pd.Series({"livret_a": 1.0}),
        4: pd.Series({"livret_a": 1.0}),
    }).fillna(0.0)
    plan = simulate_tranche_plan(gross, FR_2026, PROFILE, tranches, weights)
    surplus = plan.withdrawals[0].surplus
    assert (surplus < 0).any() and (surplus > 0).any()
    # Livret A sans frais ni impôt : patrimoine = 20 000 € et surplus capitalisés.
    expected = 20_000.0 * 1.02 ** 4 + surplus * 1.02
    np.testing.assert_allclose(plan.net_terminal, expected, rtol=1e-12)


def test_les_retraits_d_une_annee_partagent_l_abattement() -> None:
    # Deux tranches retirées la même année dans la même assurance-vie : une
    # seule liquidation, donc un seul abattement.
    gross = _gross()
    tranches = split_into_tranches([20_000.0, 30_000.0, 30_000.0, 30_000.0, 30_000.0,
                                    30_000.0, 30_000.0, 30_000.0, 30_000.0, 0.0, 0.0])
    assert len([t for t in tranches if t.withdrawal_year == 9]) == 2
    weights = _same_weights(plan_horizons(tranches), av_uc_actions=1.0)
    couple = TaxProfile(invested_amount=1.0, couple=True)
    plan = simulate_tranche_plan(gross, FR_2026, couple, tranches, weights)
    [withdrawal] = plan.withdrawals
    pooled = simulate_wealth(gross, FR_2026, couple, pd.Series({"av_uc_actions": 1.0}),
                             np.array([20_000.0, 10_000.0] + [0.0] * 8), 9)
    np.testing.assert_allclose(withdrawal.net_value, pooled.net_terminal, rtol=1e-12)
    value = pooled.value_paths[:, -1]
    separate = sum(
        liquidation_tax(FR_2026.regime, "assurance_vie", contributions=amount,
                        final_value=value * share, holding_years=9.0, couple=True).net_value
        for amount, share in ((20_000.0, 2 / 3), (10_000.0, 1 / 3))
    )
    assert (withdrawal.net_value <= separate + 1e-6).all()


def test_une_repartition_manquante_est_refusee() -> None:
    tranches = split_into_tranches([10_000.0, 10_000.0, 0.0, 0.0])
    with pytest.raises(ValueError, match="Pas de répartition pour les durées"):
        simulate_tranche_plan(_gross(), FR_2026, PROFILE, tranches,
                              _same_weights([2], livret_a=1.0))


# --- Enveloppes à chaque date (âge de décès tiré au hasard, ADR 0007) -----------

def _plan_with_withdrawals():
    gross = _gross()
    tranches = split_into_tranches([30_000.0, 30_000.0, 30_000.0, 20_000.0, 25_000.0, 25_000.0])
    weights = _same_weights(plan_horizons(tranches), pea_actions=0.4, av_uc_actions=0.4,
                            cto_obligations=0.2)
    holding = Holding("av_fonds_euros", value=8_000.0, contributions=7_000.0, years_held=2.0)
    return simulate_tranche_plan(gross, FR_2026, PROFILE, tranches, weights, (holding,))


def test_les_enveloppes_de_chaque_date_somment_au_capital_place() -> None:
    plan = _plan_with_withdrawals()
    assert plan.withdrawals
    horizon = plan.value_paths.shape[1] - 1
    total = sum(plan.value_by_year.values())
    # Avant l'horizon, le capital placé est la somme des enveloppes ; à l'horizon,
    # s'y ajoutent l'argent arrivé trop tard pour être placé et le surplus en liquide.
    np.testing.assert_allclose(total[:, :horizon], plan.value_paths[:, :horizon], rtol=1e-10)
    for wrapper, value in plan.terminal_value.items():
        np.testing.assert_allclose(plan.value_by_year[wrapper][:, horizon], value, rtol=1e-10)
        np.testing.assert_allclose(plan.basis_by_year[wrapper][:, horizon],
                                   plan.terminal_basis[wrapper], rtol=1e-10)


def test_etat_a_une_date_avec_les_tranches_pas_encore_retirees() -> None:
    plan = _plan_with_withdrawals()
    horizon = plan.value_paths.shape[1] - 1
    first = min(w.year for w in plan.withdrawals)
    before = plan.state_at(first - 1)
    np.testing.assert_allclose(before.total, plan.value_paths[:, first - 1], rtol=1e-10)
    # Les versements en assurance-vie des tranches pas encore retirées comptent.
    paid = sum(p["assurance_vie"][: first].sum() for y, p in plan.withdrawn_premiums
               if y > first - 1 and "assurance_vie" in p)
    assert paid > 0
    np.testing.assert_allclose(
        before.premiums_by_year["assurance_vie"][:, : first].sum(axis=1),
        plan.premiums_by_year["assurance_vie"][:, : first].sum(axis=1) + paid,
    )
    at_end = plan.state_at(horizon)
    for wrapper, value in plan.terminal_value.items():
        np.testing.assert_allclose(at_end.value[wrapper], value)
    with pytest.raises(ValueError, match="hors du plan"):
        plan.state_at(horizon + 1)


def test_un_apport_nul_ne_change_rien() -> None:
    gross = _gross()
    tranches = split_into_tranches([10_000.0, 10_000.0, 10_000.0, 10_000.0, 10_000.0])
    weights = _same_weights([*plan_horizons(tranches), 2], pea_actions=1.0)
    alone = simulate_tranche_plan(gross, FR_2026, PROFILE, tranches, weights)
    zero = simulate_tranche_plan(gross, FR_2026, PROFILE, tranches, weights,
                                 scenario_inflows={2: np.zeros(40)})
    np.testing.assert_allclose(zero.net_terminal, alone.net_terminal, rtol=1e-12)


def test_un_apport_par_scenario_est_place_de_sa_date_a_l_horizon() -> None:
    # Livret A à 2 % sans impôt : l'apport de 1 000 € à l'année 2 vaut
    # 1 000 × 1,02² à l'horizon 4, dans les seuls scénarios qui le reçoivent.
    gross = _gross()
    tranches = split_into_tranches([10_000.0, 10_000.0, 10_000.0, 10_000.0, 10_000.0])
    weights = _same_weights([*plan_horizons(tranches), 2], livret_a=1.0)
    alone = simulate_tranche_plan(gross, FR_2026, PROFILE, tranches, weights)
    amounts = np.where(np.arange(40) % 2 == 0, 1_000.0, 0.0)
    plan = simulate_tranche_plan(gross, FR_2026, PROFILE, tranches, weights,
                                 scenario_inflows={2: amounts})
    np.testing.assert_allclose(plan.net_terminal - alone.net_terminal,
                               amounts * 1.02 ** 2)
    np.testing.assert_allclose(plan.value_paths[:, :2], alone.value_paths[:, :2])
    assert set(plan.inflows) == {2}


def test_un_apport_a_l_horizon_reste_liquide() -> None:
    gross = _gross()
    tranches = split_into_tranches([10_000.0, 10_000.0, 10_000.0])
    weights = _same_weights(plan_horizons(tranches), livret_a=1.0)
    alone = simulate_tranche_plan(gross, FR_2026, PROFILE, tranches, weights)
    plan = simulate_tranche_plan(gross, FR_2026, PROFILE, tranches, weights,
                                 scenario_inflows={2: np.full(40, 500.0)})
    np.testing.assert_allclose(plan.net_terminal - alone.net_terminal, 500.0)


def test_un_reste_a_charge_est_preleve_sur_le_capital_place() -> None:
    # Livret A à 2 % sans impôt : 1 000 € payés à l'année 2 coûtent 1 000 × 1,02²
    # à l'horizon 4, dans les seuls scénarios qui les paient.
    gross = _gross()
    tranches = split_into_tranches([10_000.0, 10_000.0, 10_000.0, 10_000.0, 10_000.0])
    weights = _same_weights([*plan_horizons(tranches), 2], livret_a=1.0)
    alone = simulate_tranche_plan(gross, FR_2026, PROFILE, tranches, weights)
    amounts = np.where(np.arange(40) % 4 == 0, -1_000.0, 0.0)
    plan = simulate_tranche_plan(gross, FR_2026, PROFILE, tranches, weights,
                                 scenario_inflows={2: amounts})
    np.testing.assert_allclose(plan.net_terminal - alone.net_terminal,
                               amounts * 1.02 ** 2)


def _drawn_pea(drawn: float) -> tuple[np.ndarray, float, float]:
    """
    PEA de 100 000 € (40 000 € versés) à 5 % par an, dont ``drawn`` € sont prélevés
    l'année 1 : patrimoine net à 5 ans, valeur et gain total calculés à la main.
    """
    gross = _gross()
    gross["pea_actions"] = 0.05
    tranches = split_into_tranches([1_000.0] * 6)  # il faut une tranche ; elle est au Livret A
    weights = _same_weights([4, 5], pea_actions=1.0)
    plan = simulate_tranche_plan(
        gross, FR_2026, PROFILE, tranches, weights,
        (Holding("pea_actions", 100_000.0, 40_000.0, 6.0),),
        weights_by_withdrawal={None: _same_weights([5], livret_a=1.0)},
        scenario_inflows={1: np.full(40, -drawn)},
    )
    value = 100_000.0 * 1.05 ** 5 - drawn * 1.05 ** 4
    net = plan.net_terminal - 1_000.0 * 1.02 ** 5
    np.testing.assert_allclose(plan.terminal_value["pea"], value)
    return net, value, value - (40_000.0 - drawn)


@pytest.mark.parametrize("drawn", [30_000.0, 60_000.0, 110_000.0])
def test_retirer_plus_que_les_versements_n_efface_pas_l_impot_sur_le_gain(drawn: float) -> None:
    """À 60 000 € retirés les versements nets sont négatifs, à 110 000 € le PEA est vidé."""
    net, value, gain = _drawn_pea(drawn)
    rate = float(liquidation_tax(FR_2026.regime, "pea", contributions=1.0, final_value=2.0,
                                 holding_years=11.0).total_tax[0])
    assert gain > 0 and rate > 0.1
    np.testing.assert_allclose(net, value - rate * gain)


def test_l_impot_ne_saute_pas_quand_les_retraits_depassent_les_versements() -> None:
    below, above = (_drawn_pea(d)[0][0] for d in (39_999.0, 40_001.0))
    assert abs(below - above) < 5.0
