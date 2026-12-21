"""
Projections associées d'une famille : scénarios partagés sur une durée commune,
vue partagée, héritage compté comme richesse de fond.
"""

from __future__ import annotations

import warnings
from datetime import date

import numpy as np
import pandas as pd
import pytest

from investment_calculator.modules.family_view import FORMAT, FamilyView, prudent_inflow
from investment_calculator.modules.net_returns import NetReturns
from investment_calculator.modules.placement_optimizer import (
    optimize_horizon,
    optimize_horizon_with_background,
)
from investment_calculator.modules.scenario_generator import (
    ScenarioGenerator,
    truncate_scenarios,
)
from investment_calculator.wrapper_allocation import WeightConstraints
from web_ui.pipeline import APP_YIELD_CURVE_ID, build_profile_config, run_projection

TODAY = date(2026, 12, 21)


def _generate(years: int) -> dict:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return ScenarioGenerator(random_seed=42).generate({
            'num_scenarios': 20, 'time_horizon': years, 'timestep': 1.0,
            'use_stochastic': True, 'currency': 'EUR', 'yield_curve_id': APP_YIELD_CURVE_ID,
            'macro_scenario': None,
        })


# --- Scénarios sur une durée commune ------------------------------------------------

def test_deux_durees_differentes_n_ont_pas_les_memes_scenarios() -> None:
    """Le constat qui motive la durée commune : même graine, autres tirages."""
    short, long = _generate(5)['scenarios'], _generate(10)['scenarios']
    merged = short.merge(long, on=['scenario_id', 'time_period'], suffixes=('_5', '_10'))
    assert not np.allclose(merged['stock_return_5'], merged['stock_return_10'])


def test_generes_sur_la_meme_duree_les_scenarios_communs_sont_identiques() -> None:
    generated = _generate(10)
    five, eight = truncate_scenarios(generated, 5), truncate_scenarios(generated, 8)
    assert five['scenarios']['time_period'].max() == 5
    assert eight['scenarios']['time_period'].max() == 8
    common = eight['scenarios'][eight['scenarios']['time_period'] <= 5].reset_index(drop=True)
    pd.testing.assert_frame_equal(five['scenarios'], common)
    assert five['valuation']['deflators'].shape == (20, 6)
    assert list(five['deflators'].columns) == ['scenario_id', *[f't_{k}' for k in range(1, 6)]]
    assert five['metadata']['generated_horizon'] == 10


def test_une_duree_plus_longue_que_la_generation_est_refusee() -> None:
    with pytest.raises(ValueError, match="au moins égale"):
        truncate_scenarios(_generate(5), 6)


def test_la_projection_refuse_une_duree_commune_trop_courte() -> None:
    form = {'age': 40, 'retirement_age': 50, 'couple': False, 'annual_income': 40_000.0,
            'max_equity': None, 'min_bond': None, 'holdings': [],
            'monthly_amount': 300.0, 'annual_increase': 0.0}
    with pytest.raises(ValueError, match="durée commune"):
        run_projection(build_profile_config(form), num_scenarios=10, catalog_id='fr-2026',
                       risk_aversion=5.0, scenario_years=5)


def test_la_projection_sur_une_duree_commune_garde_son_horizon() -> None:
    form = {'age': 40, 'retirement_age': 50, 'couple': False, 'annual_income': 40_000.0,
            'max_equity': None, 'min_bond': None, 'holdings': [],
            'monthly_amount': 300.0, 'annual_increase': 0.0}
    results = run_projection(build_profile_config(form), num_scenarios=20,
                             catalog_id='fr-2026', risk_aversion=5.0, scenario_years=15)
    assert results['plan']['horizon'] == 10
    assert results['scenarios']['scenarios']['time_period'].max() == 10
    assert results['scenarios']['metadata']['generated_horizon'] == 15


# --- Vue partagée -------------------------------------------------------------------

def _view(**changes: object) -> FamilyView:
    values: dict[str, object] = dict(
        created_on=TODAY, author_age=66, end_age=100, children=2, scenario_years=34,
        random_seed=42, market_assumptions_id='default-2026',
        yield_curve_id=APP_YIELD_CURVE_ID, tax_regime_id='fr-2026',
        scenario_ids=('s1', 's2', 's3', 's4', 's5'),
        transmission_years=np.array([20, 25, -1, 30, 26]),
        net_per_child=np.array([100.0, 200.0, 0.0, 400.0, 300.0]),
        exhausted=np.array([False, False, False, True, False]),
    )
    values.update(changes)
    return FamilyView(**values)  # type: ignore[arg-type]


def _check(view: FamilyView, **changes: object) -> None:
    landmarks: dict[str, object] = dict(
        scenario_years=34, num_scenarios=5, random_seed=42,
        market_assumptions_id='default-2026', yield_curve_id=APP_YIELD_CURVE_ID,
        tax_regime_id='fr-2026', today=TODAY,
    )
    landmarks.update(changes)
    view.check_compatible(**landmarks)  # type: ignore[arg-type]


def test_la_vue_se_relit_a_l_identique() -> None:
    view = _view()
    again = FamilyView.from_json(view.to_json())
    assert again.scenario_ids == view.scenario_ids
    np.testing.assert_array_equal(again.transmission_years, view.transmission_years)
    np.testing.assert_allclose(again.net_per_child, view.net_per_child)
    np.testing.assert_array_equal(again.exhausted, view.exhausted)
    assert again.created_on == TODAY
    assert not again.couple
    assert FamilyView.from_json(_view(couple=True).to_json()).couple
    np.testing.assert_allclose(again.shortfall, np.zeros(5))
    by_year = np.zeros((5, 35))
    by_year[3, 20:23] = 10_000.0
    by_year[1, 30] = 2_500.0
    text = _view(shortfall_by_year=by_year).to_json()
    assert '"shortfall_flows": [[1, 30, 2500.0], [3, 20, 10000.0]' in text
    reread = FamilyView.from_json(text)
    np.testing.assert_allclose(reread.shortfall_by_year, by_year)
    np.testing.assert_allclose(reread.shortfall, [0, 2_500, 0, 30_000, 0])
    np.testing.assert_allclose(
        reread.aligned(list(reversed(view.scenario_ids))).shortfall_by_year, by_year[::-1])


def test_un_reste_a_charge_negatif_ou_mal_dimensionne_est_refuse() -> None:
    with pytest.raises(ValueError, match="reste à charge"):
        _view(shortfall_by_year=np.zeros((5, 10)))
    with pytest.raises(ValueError, match="reste à charge"):
        _view(shortfall_by_year=np.full((5, 35), -1.0))


def test_le_reste_a_charge_d_une_annee_est_la_hausse_du_deficit() -> None:
    from investment_calculator.modules.family_view import uncovered_by_year

    # Placements : 100, 20, −30, −80, −50, −90 ; prix doublés à partir de l'année 2.
    values = np.array([[100.0, 20.0, -30.0, -80.0, -50.0, -90.0]])
    prices = np.array([[1.0, 1.0, 2.0, 2.0, 2.0, 2.0]])
    np.testing.assert_allclose(uncovered_by_year(values, prices),
                               [[0, 0, 15, 25, 0, 20]])
    # Une maison de 60 couvre jusqu'à 60 de déficit.
    homes = np.full((1, 6), 60.0)
    np.testing.assert_allclose(uncovered_by_year(values, prices, homes),
                               [[0, 0, 0, 10, 0, 15]])


@pytest.mark.parametrize('text, match', [
    ('pas du json', 'illisible'),
    ('{"format": "financyou-saisie/1"}', 'Format de vue'),
    (f'{{"format": "{FORMAT}"}}', 'incomplète'),
])
def test_une_vue_mal_formee_est_refusee(text: str, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        FamilyView.from_json(text)


def test_une_vue_aux_tableaux_incoherents_est_refusee() -> None:
    with pytest.raises(ValueError, match="forme"):
        _view(net_per_child=np.zeros(4))
    with pytest.raises(ValueError, match="hors de -1"):
        _view(transmission_years=np.array([20, 25, -1, 35, 26]))


@pytest.mark.parametrize('changes, match', [
    ({'scenario_years': 40}, 'durée des scénarios'),
    ({'market_assumptions_id': 'autre'}, 'hypothèses de marché'),
    ({'tax_regime_id': 'fr-2027'}, 'régime fiscal'),
    ({'today': date(2027, 1, 2)}, 'nouvelle vue'),
])
def test_une_projection_sous_d_autres_scenarios_est_refusee(changes: dict, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        _check(_view(), **changes)


def test_la_meme_projection_est_acceptee() -> None:
    _check(_view())


def test_la_vue_se_range_dans_l_ordre_d_une_autre_projection() -> None:
    aligned = _view().aligned(['s3', 's1'])
    assert aligned.scenario_ids == ('s3', 's1')
    np.testing.assert_array_equal(aligned.transmission_years, [-1, 20])
    with pytest.raises(ValueError, match="absent"):
        _view().aligned(['s9'])


def test_le_montant_prudent_est_un_quantile_a_l_annee_mediane() -> None:
    year, amount = prudent_inflow(_view(), 0.8)
    # Années des scénarios avec transmission : 20, 25, 30, 26 → médiane 25,5 → 25.
    assert year == 25
    # Reçu dans 8 scénarios sur 10 : quantile 20 % de [100, 200, 0, 400, 300].
    assert amount == pytest.approx(np.quantile([100.0, 200.0, 0.0, 400.0, 300.0], 0.2))
    with pytest.raises(ValueError, match="strictement"):
        prudent_inflow(_view(), 1.0)
    with pytest.raises(ValueError, match="aucune transmission"):
        prudent_inflow(_view(transmission_years=np.full(5, -1)), 0.9)


# --- Richesse de fond -----------------------------------------------------------------

def _two_placements() -> tuple[NetReturns, WeightConstraints, np.ndarray]:
    rng = np.random.default_rng(0)
    size, horizon = 2_000, 10
    stock = rng.normal(0.06, 0.15, size)
    bond = 0.02 + rng.normal(0.0, 0.02, size)
    multiples = np.stack([(1 + stock) ** horizon, (1 + bond) ** horizon], axis=1)[:, None, :]
    net = NetReturns(multiples=multiples, scenario_ids=[f's{k}' for k in range(size)],
                     horizons=[horizon], placement_ids=['actions', 'obligations'])
    constraints = WeightConstraints(
        asset_names=('actions', 'obligations'), lower=np.zeros(2), upper=np.ones(2),
        a_ub=np.zeros((0, 2)), b_ub=np.zeros(0),
    )
    return net, constraints, stock


def test_une_richesse_de_fond_sans_lien_avec_les_marches_ne_change_rien() -> None:
    net, constraints, _ = _two_placements()
    alone = optimize_horizon(net, 10, constraints, risk_aversion=3.0)
    flat = optimize_horizon_with_background(net, 10, constraints, risk_aversion=3.0,
                                            background=np.full(2_000, 0.8))
    np.testing.assert_allclose(flat.weights, alone.weights, atol=1e-6)


def test_un_heritage_qui_suit_les_actions_reduit_la_part_d_actions() -> None:
    net, constraints, stock = _two_placements()
    alone = optimize_horizon(net, 10, constraints, risk_aversion=3.0)
    linked = optimize_horizon_with_background(net, 10, constraints, risk_aversion=3.0,
                                              background=0.5 + 2.0 * stock)
    assert 0.05 < alone.weights['actions'] < 0.95
    assert linked.weights['actions'] < alone.weights['actions'] - 0.05


def test_une_richesse_de_fond_mal_dimensionnee_est_refusee() -> None:
    net, constraints, _ = _two_placements()
    with pytest.raises(ValueError, match="une valeur par scénario"):
        optimize_horizon_with_background(net, 10, constraints, risk_aversion=3.0,
                                         background=np.zeros(3))
