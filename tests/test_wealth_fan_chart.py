"""
Graphique « Patrimoine par niveau de probabilité » : bandes 5–95 % et
10–90 %, médiane, et ce que l'utilisateur a versé.

Sur ``main``, le graphique traçait cinq lignes pointillées pâles et son axe
descendait jusqu'à −400 000 € pour un patrimoine toujours positif : il
suggérait des pertes absentes de la simulation.
"""

from __future__ import annotations

import pandas as pd
import pytest

from web_ui.app_enhanced import wealth_fan_chart
from web_ui.pipeline import run_projection


def _profile() -> dict:
    return {
        'user_profile': {
            'personal_info': {'age': 40, 'retirement_age': 50, 'life_expectancy': 90},
            'financial_situation': {'current_savings': 0, 'annual_income': 60_000,
                                    'annual_expenses': 40_000},
            'investment_preferences': {'time_horizon': 10},
        },
        'contribution_schedule': [{'start_year': 0, 'end_year': 10,
                                   'monthly_amount': 500, 'annual_increase': 0.0}],
        'withdrawal_schedule': [],
    }


@pytest.fixture(scope='module')
def results() -> dict:
    return run_projection(_profile(), num_scenarios=20, catalog_id='fr-2026',
                          risk_aversion=5.0, risk_free_placement=None)


def test_le_verse_cumule_suit_la_convention_du_moteur(results: dict) -> None:
    paid = results['paid_in']
    waterfall = results['optimization']['wealth_waterfall']
    assert paid.index.equals(results['wealth_bands'].index)
    assert paid.iloc[-1] == pytest.approx(waterfall.existing_savings + waterfall.contributions)
    assert paid.is_monotonic_increasing


def test_l_eventail_reprend_les_valeurs_sans_les_recalculer(results: dict) -> None:
    bands, paid = results['wealth_bands'], results['paid_in']
    fig = wealth_fan_chart(bands, paid)
    traces = {trace.hovertemplate.split('<extra>')[1].removesuffix('</extra>'): trace
              for trace in fig.data if trace.hovertemplate}
    assert list(traces['Médiane'].y) == list(bands['p50'])
    assert list(traces['5 %'].y) == list(bands['p5'])
    assert list(traces['Versé'].y) == list(paid)
    assert traces['5 %'].fill == 'tonexty' and traces['10 %'].fill == 'tonexty'


def test_l_axe_part_de_zero_quand_rien_n_est_negatif(results: dict) -> None:
    fig = wealth_fan_chart(results['wealth_bands'], results['paid_in'])
    assert fig.layout.yaxis.rangemode == 'nonnegative'


def test_l_axe_montre_une_valeur_negative() -> None:
    bands = pd.DataFrame({'p5': [-10.0, 5.0], 'p10': [0.0, 6.0], 'p50': [1.0, 8.0],
                          'p90': [2.0, 9.0], 'p95': [3.0, 10.0]})
    fig = wealth_fan_chart(bands)
    assert fig.layout.yaxis.rangemode is None
