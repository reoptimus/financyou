"""
Calcul de l'interface web : il passe par GSE++ et le catalogue choisi, sans
allocation fiscale figée.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from investment_calculator.market_assumptions import load_market_assumptions
from investment_calculator.modules.household_tax import household_shares, marginal_rate
from investment_calculator.modules.rental_property import KNOWN_GAPS as RENTAL_GAPS
from investment_calculator.placement_catalog import load_placement_catalog
from web_ui.pipeline import (
    budget_marginal_rate,
    budget_units,
    build_budget,
    build_profile_config,
    build_projects,
    dependent_years_from_ages,
    future_children,
    run_projection,
    work_changes_by_earner,
)


def _profile(age: int = 40, retirement_age: int = 50) -> dict:
    return {
        'user_profile': {
            'personal_info': {'age': age, 'retirement_age': retirement_age,
                              'life_expectancy': 90},
            'financial_situation': {'current_savings': 0, 'annual_income': 60_000,
                                    'annual_expenses': 40_000},
            'investment_preferences': {'time_horizon': retirement_age - age},
        },
        'contribution_schedule': [{'start_year': 0, 'end_year': retirement_age - age,
                                   'monthly_amount': 500, 'annual_increase': 0.0}],
        'withdrawal_schedule': [],
    }


def test_projection_par_placement() -> None:
    results = run_projection(_profile(), num_scenarios=50, catalog_id='fr-2026',
                             risk_aversion=5.0)
    plan = results['plan']
    assert results['catalog'] == 'fr-2026'
    assert plan['horizon'] == 10
    weights = plan['weights_by_horizon']
    assert set(weights.index) == {
        'cto_actions', 'cto_obligations', 'pea_actions', 'av_fonds_euros',
        'av_uc_actions', 'livret_a', 'av_scpi',
    }
    # Sans projet, chaque versement est placé jusqu'à l'horizon : une durée par année.
    assert list(weights.columns) == list(range(1, 11))
    np.testing.assert_allclose(weights.sum(), 1.0)
    # Sans budget du foyer, la tranche marginale est inconnue : la SCPI en direct est écartée.
    assert list(plan['excluded_placements']) == ['scpi_direct']
    assert plan['statistics']['withdrawals'] == []


def test_le_profil_retraite_releve_l_aversion_des_courtes_durees(monkeypatch) -> None:
    # Scénarios du GSE simple (PR B3) : sur la courbe 2018 du GSE stochastique,
    # rien n'est risqué à un an même avec une aversion de 0,5 (taux courts
    # négatifs), et le plancher n'a rien à relever. Ce test porte sur le relèvement.
    import web_ui.pipeline as pipeline

    monkeypatch.setattr(pipeline, 'USE_STOCHASTIC_GSE', False)
    plan = run_projection(_profile(), num_scenarios=50, catalog_id='fr-2026',
                          risk_aversion=0.5, retirement_profile='prudent')['plan']
    floors = plan['risk_aversion_by_horizon']
    assert set(floors) == set(range(1, 11))
    assert floors[1].raised and floors[1].risk_aversion > 0.5
    assert all(f.low_risk_share >= f.required_share - 1e-4 for f in floors.values())
    assert plan['waterfall'].net_wealth == pytest.approx(
        plan['statistics']['mean_terminal_wealth'])
    assert 0.0 < plan['internal_rate_of_return']['median'] < 0.2


def test_horizon_nul_refuse() -> None:
    with pytest.raises(ValueError, match="retraite"):
        run_projection(_profile(age=60, retirement_age=60), num_scenarios=10,
                       catalog_id='fr-2026', risk_aversion=5.0)


FORM = {
    'age': 40, 'retirement_age': 60, 'couple': True, 'annual_income': 50_000.0,
    'annual_expenses': None, 'monthly_amount': 300.0, 'annual_increase': 0.0,
    'max_equity': None, 'min_bond': None,
    'holdings': [{'placement': 'pea_actions', 'value': 30_000.0,
                  'contributions': 20_000.0, 'years_held': 6.0}],
}


def test_le_formulaire_ne_suppose_rien() -> None:
    # Le versement est celui saisi, sans hausse ni contrainte ajoutée ;
    # l'épargne existante est transmise telle quelle.
    config = build_profile_config(FORM)
    schedule = config['contribution_schedule']
    assert schedule == [{'start_year': 0, 'end_year': 20, 'monthly_amount': 300.0,
                         'annual_increase': 0.0}]
    financial = config['user_profile']['financial_situation']
    assert financial == {'current_savings': 30_000.0, 'annual_income': 50_000.0,
                         'existing_holdings': FORM['holdings']}
    assert config['user_profile']['constraints'] == {}
    constrained = build_profile_config({**FORM, 'max_equity': 0.6, 'min_bond': 0.2})
    assert constrained['user_profile']['constraints'] == {
        'max_equity_allocation': 0.6, 'min_bond_allocation': 0.2,
    }


def test_l_epargne_existante_saisie_est_projetee() -> None:
    config = build_profile_config({**FORM, 'retirement_age': 50})
    results = run_projection(config, num_scenarios=20, catalog_id='fr-2026',
                             risk_aversion=5.0, couple=True)
    held = results['plan']['existing_holdings']
    assert held == [{'placement': 'pea_actions', 'value': 30_000.0,
                     'contributions': 20_000.0, 'years_held': 6.0}]
    # L'épargne existante reste dans ses placements, à part des versements du plan.
    assert results['plan']['statistics']['total_contributions'] == pytest.approx(3_600.0 * 11)
    assert results['plan']['waterfall'].existing_savings == 30_000.0
    assert results['paid_in'].iloc[0] == pytest.approx(30_000.0 + 3_600.0)


def test_l_application_s_affiche_sans_saisie() -> None:
    # Chaque page s'ouvre sans valeur préremplie ni erreur.
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_file('../web_ui/app_enhanced.py', default_timeout=30).run()
    assert not app.exception
    for page in ('Profile', 'Holdings', 'Projects', 'Budget', 'Projection'):
        app.session_state['page'] = page
        app.run()
        assert not app.exception
    app.session_state['page'] = 'Profile'
    app.run()
    assert all(field.value is None for field in app.number_input)


def _number(app, label: str):
    return next(f for f in app.number_input if f.label.startswith(label))


def _click(app, label: str) -> None:
    next(b for b in app.button if label in b.label).click().run()


def test_parcours_complet_dans_l_application() -> None:
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_file('../web_ui/app_enhanced.py', default_timeout=60).run()
    app.session_state['page'] = 'Profile'
    app.run()
    _number(app, 'Âge actuel').set_value(40)
    _number(app, 'Âge de départ à la retraite').set_value(50)
    _click(app, 'Enregistrer')
    # Sans âge de fin, la projection s'arrête à la retraite.
    assert app.session_state['form']['death_age'] is None
    # Le profil ne demande plus d'épargne : elle découle du budget.
    assert 'monthly_amount' not in app.session_state['form']
    app.session_state['page'] = 'Holdings'
    app.run()
    next(s for s in app.selectbox if s.label == 'Placement').set_value('pea_actions')
    for field, value in zip(app.number_input, (30_000.0, 20_000.0, 6.0), strict=True):
        field.set_value(value)
    _click(app, 'Ajouter')
    assert app.session_state['holdings'] == [{'placement': 'pea_actions', 'value': 30_000.0,
                                              'contributions': 20_000.0, 'years_held': 6.0}]
    app.session_state['page'] = 'Projection'
    app.run()
    assert any('Saisissez le budget du foyer' in w.value for w in app.warning)
    assert not any('Lancer' in b.label for b in app.button)
    app.session_state['budget'] = APP_BUDGET
    app.run()
    _click(app, 'Lancer')
    assert not app.exception and not app.error
    assert app.session_state['results']['contributions_source'] == 'budget'
    assert app.session_state['results']['plan']['existing_holdings']
    assert any('votre patrimoine net serait' in m.value for m in app.markdown)
    assert any("D'où vient ce résultat" in m.value for m in app.markdown)


def test_l_ecran_ne_montre_plus_les_indicateurs_d_une_repartition_unique() -> None:
    """Dispersion à H ans et ratio de Sharpe supposent une seule répartition
    jusqu'à l'horizon : le plan par tranches en a une par durée (ADR 0003)."""
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_file('../web_ui/app_enhanced.py', default_timeout=60).run()
    app.session_state['page'] = 'Profile'
    app.run()
    _number(app, 'Âge actuel').set_value(40)
    _number(app, 'Âge de départ à la retraite').set_value(50)
    _click(app, 'Enregistrer')
    app.session_state['budget'] = APP_BUDGET
    app.session_state['page'] = 'Projection'
    app.run()
    _click(app, 'Lancer')
    assert not app.exception and not app.error
    labels = [m.label for m in app.metric]
    assert not any(label.startswith(('Dispersion', 'Ratio de Sharpe', 'Valeur des'))
                   for label in labels)
    assert any('Rendement net de votre épargne' in m.value for m in app.markdown)
    assert not any('Sharpe' in s.label for s in app.selectbox)
    assert not any('Frontière' in m.value for m in app.markdown)


# --- Projets du foyer et plan par tranches ---------------------------------------

PROJECT_ROWS = [
    {'name': 'voiture', 'start_year': 3, 'initial_payment': 15_000.0,
     'annual_payment': 0.0, 'duration_years': 0, 'resale': 0.0},
    {'name': 'études', 'start_year': 6, 'initial_payment': 2_000.0,
     'annual_payment': 4_000.0, 'duration_years': 3, 'resale': 1_000.0},
]


def _indexed_outflows() -> dict[int, float]:
    """Sorties de PROJECT_ROWS en euros de chaque année : 4 000 − 1 000 l'année 9."""
    prices = 1 + load_market_assumptions().inflation_mean
    today = {3: 15_000.0, 6: 2_000.0, 7: 4_000.0, 8: 4_000.0, 9: 3_000.0}
    return {year: amount * prices ** year for year, amount in today.items()}


def test_la_revente_saisie_s_ajoute_au_dernier_versement() -> None:
    voiture, etudes = build_projects(PROJECT_ROWS)
    assert voiture.exit_amount == 0.0
    # Saisie positive, flux sortant négatif : 4 000 − 1 000 l'année 9.
    assert etudes.exit_amount == -1_000.0
    with pytest.raises(ValueError, match="Projet « bateau »"):
        build_projects([{**PROJECT_ROWS[0], 'name': 'bateau', 'duration_years': -1}])


def _tranche_results(available_savings: float | None = 20_000.0, rows=PROJECT_ROWS) -> dict:
    config = build_profile_config({**FORM, 'retirement_age': 55, 'holdings': []})
    return run_projection(config, num_scenarios=30, catalog_id='fr-2026', risk_aversion=5.0,
                          projects=build_projects(rows),
                          available_savings=available_savings)


def test_le_plan_par_tranches_place_tout_le_capital() -> None:
    plan = _tranche_results()['plan']
    # 20 000 € disponibles, 3 600 € par an dès l'année 0 (premier versement du
    # profil), moins les projets, saisis en euros d'aujourd'hui et revalorisés
    # de l'inflation des hypothèses (ADR 0005) : calcul à la main.
    outflows = _indexed_outflows()
    expected, capital = [], 20_000.0
    for year in range(16):
        capital += 3_600.0 - outflows.get(year, 0.0)
        expected.append(capital)
    assert plan['capital'] == pytest.approx(expected)
    placed = plan['amounts'].sum(axis=1) + plan['unplaced']
    assert placed.tolist() == pytest.approx(expected)
    # La voiture est financée par une tranche retirée l'année 3.
    assert any(t['withdrawal_year'] == 3 and t['start_year'] == 0 for t in plan['tranches'])
    assert plan['known_gaps']
    # Un projet est payé d'abord par l'épargne de son année, puis par la
    # liquidation des tranches qui lui sont réservées : la baisse de la courbe.
    paid = {w['year']: w['amount'] for w in plan['statistics']['withdrawals']}
    assert paid == pytest.approx({year: amount - 3_600.0 for year, amount in outflows.items()
                                  if amount > 3_600.0})
    assert plan['waterfall'].projects == pytest.approx(sum(paid.values()))


def test_chaque_retrait_nomme_son_projet() -> None:
    results = _tranche_results()
    funding = results['funding']
    outflows = _indexed_outflows()
    # Retrait les seules années où la sortie revalorisée dépasse l'épargne de
    # l'année (3 600 €) : l'année 9 (3 000 € d'aujourd'hui) en dépend.
    years = [year for year, amount in sorted(outflows.items()) if amount > 3_600.0]
    assert years[:3] == [3, 7, 8]
    assert funding['year'].tolist() == years
    assert funding['reason'].tolist() == ['voiture'] + ['études'] * (len(years) - 1)
    assert funding['amount'].tolist() == pytest.approx(
        [outflows[year] - 3_600.0 for year in years])
    assert funding['funded_share'].between(0.0, 1.0).all()


def test_un_retrait_du_budget_dit_son_motif() -> None:
    from web_ui.pipeline import withdrawal_funding

    withdrawals = [{'year': 1, 'amount': 500.0, 'funded_share': 1.0, 'median_surplus': 3.0}]
    funding = withdrawal_funding(withdrawals, [], [1_000.0, -500.0, 200.0])
    assert funding['reason'].tolist() == ['épargne négative du budget']


def test_un_projet_non_finance_est_refuse() -> None:
    with pytest.raises(ValueError, match="pas financés"):
        _tranche_results(available_savings=0.0)


def test_des_projets_sans_epargne_disponible_sont_refuses() -> None:
    with pytest.raises(ValueError, match="épargne déjà disponible"):
        _tranche_results(available_savings=None)


def test_projets_saisis_dans_l_application() -> None:
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_file('../web_ui/app_enhanced.py', default_timeout=60).run()
    app.session_state['form'] = {**{k: v for k, v in FORM.items() if k != 'holdings'},
                                 'retirement_age': 55}
    app.session_state['page'] = 'Projects'
    app.run()
    app.text_input[0].set_value('voiture')
    available, *fields = app.number_input
    available.set_value(20_000.0)
    for field, value in zip(fields, (3, 15_000.0, 0.0, 0, 0.0), strict=True):
        field.set_value(value)
    _click(app, 'Ajouter le projet')
    (row,) = app.session_state['projects']
    assert {k: row[k] for k in PROJECT_ROWS[0]} == PROJECT_ROWS[0]
    assert row['template'] == 'custom'
    assert app.session_state['available_savings'] == 20_000.0
    app.session_state['budget'] = APP_BUDGET
    app.session_state['page'] = 'Projection'
    app.run()
    _click(app, 'Lancer')
    assert not app.exception and not app.error
    assert 'plan' in app.session_state['results']
    assert any('Plan par tranches' in m.value for m in app.markdown)
    assert any('Financement de vos projets' in m.value for m in app.markdown)


# --- Budget du foyer ------------------------------------------------------------

BUDGET = {
    'earners': [
        {'taxable_income': 40_000.0, 'annual_growth': 0.01, 'retirement_year': 12,
         'replacement_rate': 0.6},
        {'taxable_income': 25_000.0, 'annual_growth': 0.0, 'retirement_year': None,
         'replacement_rate': None},
    ],
    'rent': 0.0, 'dependent_years': [5],
    'loans': [{'name': 'résidence', 'annual_payment': 9_000.0, 'rate': 0.015, 'years_left': 10}],
    'expenses_follow_income': False,
}


def _budget_results(projects=(), available_savings=None) -> dict:
    config = build_profile_config({**FORM, 'retirement_age': 55, 'holdings': []})
    return run_projection(config, num_scenarios=20, catalog_id='fr-2026', risk_aversion=5.0,
                          couple=True, budget=BUDGET, projects=projects,
                          available_savings=available_savings)


def test_le_budget_part_de_l_epargne_du_profil() -> None:
    table = _budget_results()['budget']['table']
    assert len(table) == 16
    # L'épargne de l'année 0 est celle du profil : 300 € par mois.
    assert table['free_savings'].iloc[0] == pytest.approx(3_600.0)
    # Fin du crédit à l'année 10 : l'épargne libre monte de l'annuité.
    assert table['loan_payments'].iloc[9] == pytest.approx(9_000.0)
    assert table['loan_payments'].iloc[10] == 0.0
    # Dépenses et loyer suivent l'inflation (ADR 0005) : leur hausse se retranche.
    d = table.iloc[10] - table.iloc[9]
    jump = (d['salaries'] + d['pensions'] - d['income_tax'] - d['expenses'] - d['rent']
            + 9_000.0)
    assert d['free_savings'] == pytest.approx(jump)


def test_avec_les_depenses_saisies_l_epargne_en_decoule() -> None:
    # L'épargne du profil ne sert plus : le budget part des dépenses saisies.
    config = build_profile_config({**FORM, 'retirement_age': 55, 'holdings': []})
    results = run_projection(config, num_scenarios=10, catalog_id='fr-2026',
                             risk_aversion=5.0, couple=True,
                             budget={**BUDGET, 'current_expenses': 35_000.0})
    table = results['budget']['table']
    assert table['expenses'].iloc[0] == pytest.approx(35_000.0)
    first = table.iloc[0]
    assert first['free_savings'] == pytest.approx(
        first['salaries'] - first['income_tax'] - 9_000.0 - 35_000.0)
    assert first['free_savings'] != pytest.approx(3_600.0)


def test_depenses_qui_suivent_revenus_et_patrimoine() -> None:
    # Même foyer, mêmes dépenses de l'année 0 ; avec la règle C = a·Y + b·W, le
    # patrimoine W est le capital de la courbe revalorisé à l'inflation.
    from investment_calculator.modules.household_budget import WEALTH_DRIVEN_GAPS
    from investment_calculator.modules.household_cash_flow import Project
    config = build_profile_config({**FORM, 'retirement_age': 55, 'holdings': []})
    project = Project("Voiture", start_year=6, initial_payment=20_000.0, annual_payment=0.0,
                      duration_years=0)
    budget = {**BUDGET, 'current_expenses': 35_000.0}
    constant = run_projection(config, num_scenarios=10, catalog_id='fr-2026',
                              risk_aversion=5.0, couple=True, budget=budget,
                              projects=[project], available_savings=30_000.0)
    driven = run_projection(config, num_scenarios=10, catalog_id='fr-2026',
                            risk_aversion=5.0, couple=True, projects=[project],
                            budget={**budget, 'expenses_follow_wealth': True},
                            available_savings=30_000.0)
    table = driven['budget']['table']
    assert table['expenses'].iloc[0] == pytest.approx(35_000.0)
    assert table['free_savings'].iloc[0] == pytest.approx(
        constant['budget']['table']['free_savings'].iloc[0])
    # 30 000 € de capital, aucun logement : premier groupe d'Arrondel et al., b = 3,7 %.
    assert driven['budget']['wealth_propensity'] == pytest.approx(0.037)
    assert table['expense_wealth'].iloc[0] == pytest.approx(30_000.0)
    # W suit l'épargne libre et le projet payé, au rythme de l'inflation.
    inflation = load_market_assumptions().inflation_mean
    outflow = np.zeros(len(table))
    outflow[6] = 20_000.0 * (1 + inflation) ** 6
    w = table['expense_wealth'].to_numpy()
    np.testing.assert_allclose(
        w[1:], w[:-1] * (1 + inflation) + table['free_savings'].to_numpy()[:-1] - outflow[:-1])
    # La courbe du plan utilise bien l'épargne libre de la règle.
    np.testing.assert_allclose(driven['capital_timeline']['capital'].diff().iloc[1:],
                               (table['free_savings'] - outflow).iloc[1:])
    assert set(WEALTH_DRIVEN_GAPS) <= set(driven['budget']['known_gaps'])
    assert not set(WEALTH_DRIVEN_GAPS) & set(constant['budget']['known_gaps'])
    assert constant['budget']['wealth_propensity'] is None


def test_la_tranche_marginale_vient_du_budget() -> None:
    catalog = load_placement_catalog('fr-2026')
    expected = marginal_rate(
        catalog.regime, 65_000.0, household_shares(catalog.regime, adults=2, dependents=1)
    )
    assert budget_marginal_rate(BUDGET, catalog=catalog) == pytest.approx(expected)
    assert expected > 0


def test_avec_le_budget_la_scpi_en_direct_est_proposee() -> None:
    results = _budget_results()
    assert 'scpi_direct' in results['plan']['weights_by_horizon'].index
    assert results['plan']['excluded_placements'] == {}


def test_l_epargne_libre_alimente_le_plan_par_tranches() -> None:
    results = _budget_results(build_projects(PROJECT_ROWS[:1]), available_savings=20_000.0)
    savings = results['budget']['table']['free_savings'].to_numpy()
    capital = np.asarray(results['plan']['capital'])
    expected = 20_000.0 + np.cumsum(savings)
    expected[3:] -= _indexed_outflows()[3]
    np.testing.assert_allclose(capital, expected)


def test_l_epargne_libre_alimente_le_resultat_principal() -> None:
    # Avec un budget, les versements du calcul principal sont l'épargne libre du
    # foyer, année par année, et non l'épargne mensuelle du profil.
    results = _budget_results()
    savings = results['budget']['table']['free_savings'].to_numpy()
    statistics = results['plan']['statistics']
    assert statistics['total_contributions'] == pytest.approx(savings.sum())
    assert results['contributions_source'] == 'budget'
    # La courbe « versé » de l'éventail suit les mêmes versements.
    assert results['paid_in'].iloc[-1] == pytest.approx(savings.sum())


def test_sans_budget_les_versements_viennent_du_profil() -> None:
    results = run_projection(_profile(), num_scenarios=20, catalog_id='fr-2026',
                             risk_aversion=5.0)
    assert results['contributions_source'] == 'profile'
    statistics = results['plan']['statistics']
    assert statistics['total_contributions'] == pytest.approx(500 * 12 * 11)


LEAVE = {'name': 'congé sans solde', 'earner': 0, 'start_year': 2, 'years': 2,
         'worked_share': 0.0}


def test_une_epargne_libre_negative_est_retiree_du_capital() -> None:
    # Un congé sans solde rend l'épargne libre négative pendant deux ans : le
    # foyer puise dans son capital, comme pour un projet. Le plan liquide les
    # tranches correspondantes au lieu de garder l'épargne du profil.
    config = build_profile_config({**FORM, 'retirement_age': 55, 'holdings': []})
    results = run_projection(config, num_scenarios=10, catalog_id='fr-2026',
                             risk_aversion=5.0, couple=True, available_savings=70_000.0,
                             budget={**BUDGET, 'work_changes': [LEAVE]})
    savings = results['budget']['table']['free_savings'].to_numpy()
    negative = np.flatnonzero(savings < 0).tolist()
    assert negative
    assert results['contributions_source'] == 'budget'
    plan = results['plan']
    np.testing.assert_allclose(plan['capital'], 70_000.0 + np.cumsum(savings))
    withdrawals = plan['statistics']['withdrawals']
    assert [w['year'] for w in withdrawals] == negative
    assert [w['amount'] for w in withdrawals] == pytest.approx(-savings[negative])


def test_une_epargne_negative_non_financee_est_refusee() -> None:
    # Sans épargne disponible, le congé n'est pas financé : le calcul le dit au
    # lieu de compter l'épargne négative pour zéro ou de reprendre celle du profil.
    config = build_profile_config({**FORM, 'retirement_age': 55, 'holdings': []})
    with pytest.raises(ValueError, match=r"négatif aux années \[2, 3, .*épargne déjà disponible"):
        run_projection(config, num_scenarios=10, catalog_id='fr-2026', risk_aversion=5.0,
                       couple=True, budget={**BUDGET, 'work_changes': [LEAVE]})


def test_un_budget_incoherent_est_refuse() -> None:
    config = build_profile_config({**FORM, 'monthly_amount': 10_000.0, 'holdings': []})
    with pytest.raises(ValueError, match="dépenses seraient négatives"):
        run_projection(config, num_scenarios=10, catalog_id='fr-2026', risk_aversion=5.0,
                       couple=True, budget=BUDGET)


# Budget tel que la page Budget l'enregistre : les crédits viennent à part.
APP_BUDGET = {**{k: v for k, v in BUDGET.items() if k != 'loans'},
              'current_expenses': 52_000.0}


def test_budget_saisi_dans_l_application() -> None:
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_file('../web_ui/app_enhanced.py', default_timeout=60).run()
    app.session_state['form'] = {**{k: v for k, v in FORM.items() if k != 'holdings'},
                                 'retirement_age': 55}
    app.session_state['page'] = 'Budget'
    app.run()
    assert not app.exception
    app.text_input(key='loan_name').set_value('résidence')
    for key, value in (('loan_payment', 9_000.0), ('loan_rate', 1.5), ('loan_years', 10)):
        app.number_input(key=key).set_value(value)
    _click(app, 'Ajouter le crédit')
    assert app.session_state['loans'] == BUDGET['loans']
    app.radio(key='home_status').set_value('tenant').run()
    app.number_input(key='home_rent').set_value(0.0)
    # Un champ par enfant : leur nombre se choisit d'abord.
    app.number_input(key='n_children').set_value(1)
    app.number_input(key='n_coming').set_value(1).run()
    values = {'inc0': 40_000.0, 'gro0': 1.0, 'ret0': 12, 'rep0': 60.0,
              'inc1': 25_000.0, 'gro1': 0.0, 'ret1': None, 'rep1': None,
              'child_age0': 10, 'arrival0': 3, 'expenses': 40_000.0}
    for key, value in values.items():
        app.number_input(key=key).set_value(value)
    by_label = {f.label: f for f in app.number_input}
    by_label["Âge auquel ils cesseront d'être à votre charge"].set_value(15)
    next(f for label, f in by_label.items() if label.startswith("Frais de garde")).set_value(
        2_000.0)
    _click(app, 'Enregistrer le budget')
    assert not app.error
    assert app.session_state['budget']['childcare_cost'] == pytest.approx(2_000.0)
    assert app.session_state['budget']['current_expenses'] == pytest.approx(40_000.0)
    # Une naissance dans 3 ans, à charge jusqu'à 15 ans.
    assert app.session_state['budget']['future_children'] == [
        {'arrival_year': 3, 'dependent_years': 15}
    ]
    assert app.session_state['budget']['earners'][0]['replacement_rate'] == pytest.approx(0.6)
    # Un enfant de 10 ans, à charge jusqu'à 15 ans : 5 années, comme BUDGET.
    assert app.session_state['budget']['dependent_years'] == BUDGET['dependent_years']
    app.session_state['page'] = 'Projection'
    app.run()
    _click(app, 'Lancer')
    assert not app.exception and not app.error
    assert any('Budget du foyer' in m.value for m in app.markdown)


def test_un_conge_reduit_l_epargne_libre_du_budget() -> None:
    leave = {'name': 'congé parental', 'earner': 1, 'start_year': 2, 'years': 1,
             'worked_share': 0.0}
    catalog = load_placement_catalog('fr-2026')
    base = build_budget(BUDGET, catalog=catalog, horizon=15, annual_savings_now=3_600.0)
    ours = build_budget({**BUDGET, 'work_changes': [leave]}, catalog=catalog, horizon=15,
                        annual_savings_now=3_600.0)
    assert ours['salaries'].iloc[2] == pytest.approx(base['salaries'].iloc[2] - 25_000.0)
    assert ours['free_savings'].iloc[2] < base['free_savings'].iloc[2]
    np.testing.assert_allclose(ours['free_savings'].drop(2), base['free_savings'].drop(2))


def test_un_conge_d_un_adulte_absent_est_refuse() -> None:
    with pytest.raises(ValueError, match="le foyer compte 1 adulte"):
        work_changes_by_earner([{'name': 'congé', 'earner': 1, 'start_year': 0, 'years': 1,
                                 'worked_share': 0.0}], 1)


def test_temps_partiel_saisi_dans_l_application() -> None:
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_file('../web_ui/app_enhanced.py', default_timeout=60).run()
    app.session_state['form'] = {**{k: v for k, v in FORM.items() if k != 'holdings'},
                                 'retirement_age': 55}
    app.session_state['budget'] = {k: v for k, v in BUDGET.items() if k != 'loans'}
    app.session_state['page'] = 'Projects'
    app.run()
    assert not app.exception
    app.text_input(key='work_name').set_value('temps partiel')
    app.number_input(key='work_start').set_value(1)
    app.number_input(key='work_years').set_value(3)
    app.number_input(key='work_share').set_value(80.0)
    _click(app, 'Ajouter le temps partiel')
    assert not app.error
    assert app.session_state['work_changes'] == [
        {'name': 'temps partiel', 'earner': 0, 'start_year': 1, 'years': 3,
         'worked_share': 0.8}
    ]


def test_enfants_a_venir_sans_fin_de_charge_refuses() -> None:
    with pytest.raises(ValueError, match="sans âge de fin de charge"):
        future_children([2], None)
    with pytest.raises(ValueError, match="dans un an au moins"):
        future_children([0], 18)
    assert future_children([], None) == []


def test_les_depenses_suivent_l_age_des_enfants() -> None:
    budget = {**BUDGET, 'children_ages': [12], 'children_end_age': 17,
              'future_children': future_children([3], 17)}
    units = budget_units(budget, 15)
    # Couple 1,5 ; enfant de 12 ans 0,3 puis 0,5 à 14 ans, sorti à 17 ans ;
    # naissance à l'année 3 : 0,3.
    assert units[:7] == pytest.approx([1.8, 1.8, 2.0, 2.3, 2.3, 1.8, 1.8])
    catalog = load_placement_catalog('fr-2026')
    table = build_budget({**budget, 'dependent_years': [5]}, catalog=catalog, horizon=15,
                         annual_savings_now=3_600.0)
    np.testing.assert_allclose(table['expenses'] / table['expenses'].iloc[0],
                               np.array(units) / 1.8)


# --- Investissement locatif -----------------------------------------------------

FLAT = {
    'name': 'studio', 'price': 160_000.0, 'down_payment': 30_000.0, 'loan_rate': 0.035,
    'loan_years': 20, 'gross_yield': 0.045, 'collected_share': 0.9, 'annual_charges': 1_500.0,
    'rent_growth': 0.01, 'purchase_year': 2, 'market_value': 145_000.0,
}


def test_un_bien_loue_entre_dans_le_budget() -> None:
    config = build_profile_config({**FORM, 'retirement_age': 55, 'holdings': []})
    # L'apport et les années d'épargne négative sont pris sur l'épargne disponible.
    kwargs = dict(num_scenarios=20, catalog_id='fr-2026', risk_aversion=5.0, couple=True,
                  available_savings=100_000.0)
    without = run_projection(config, budget=BUDGET, **kwargs)['budget']
    with_flat = run_projection(config, budget={**BUDGET, 'properties': [FLAT]}, **kwargs)['budget']
    table = with_flat['table']
    # Avant l'achat, rien ne change ; l'année d'achat, l'apport sort de l'épargne.
    np.testing.assert_allclose(table['free_savings'][:2], without['table']['free_savings'][:2])
    # Saisis en euros d'aujourd'hui, apport et valeur suivent l'inflation des
    # hypothèses jusqu'à l'achat (ADR 0005) ; l'emprunt est fixé à l'achat.
    prices = (1 + load_market_assumptions().inflation_mean) ** 2
    assert table['down_payments'][2] == pytest.approx(30_000.0 * prices)
    assert table['free_savings'][2] < without['table']['free_savings'][2] - 25_000.0
    # Valeur nette selon les scénarios : nulle avant l'achat, valeur saisie moins
    # emprunt l'année d'achat, puis dispersée par l'indice immobilier du GSE.
    bands = with_flat['property_equity']
    assert (bands.loc[1] == 0.0).all()
    np.testing.assert_allclose(bands.loc[2], (145_000.0 - 130_000.0) * prices)
    last = bands.iloc[-1]
    assert last['p5'] < last['median'] < last['p95']
    assert all(gap in with_flat['known_gaps'] for gap in RENTAL_GAPS)
    assert not any(gap in without['known_gaps'] for gap in RENTAL_GAPS)
    assert 'property_equity' not in without


def test_bien_saisi_dans_l_application() -> None:
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_file('../web_ui/app_enhanced.py', default_timeout=60).run()
    app.session_state['form'] = {**{k: v for k, v in FORM.items() if k != 'holdings'},
                                 'retirement_age': 55}
    app.session_state['budget'] = {k: v for k, v in BUDGET.items() if k != 'loans'}
    app.session_state['available_savings'] = 100_000.0
    app.session_state['page'] = 'Rentals'
    app.run()
    assert not app.exception
    app.text_input[0].set_value('studio')
    # Ordre des champs : colonne de gauche, puis de droite.
    values = (160_000.0, 145_000.0, 30_000.0, 3.5, 20, 2, 4.5, 90.0, 1_500.0, 1.0)
    for field, value in zip(app.number_input, values, strict=True):
        field.set_value(value)
    _click(app, 'Ajouter le bien')
    assert not app.error
    saved = app.session_state['properties'][0]
    assert saved.keys() == {*FLAT, 'landlord_status', 'housing_type'}
    assert saved['landlord_status'] is None and saved['housing_type'] == 'new'
    for key, value in FLAT.items():
        assert saved[key] == (value if isinstance(value, str) else pytest.approx(value))
    app.session_state['page'] = 'Projection'
    app.run()
    _click(app, 'Lancer')
    assert not app.exception and not app.error
    assert any('Valeur nette des biens' in m.value for m in app.markdown)


def test_bailleur_prive_au_reel_dans_l_application() -> None:
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_file('../web_ui/app_enhanced.py', default_timeout=60).run()
    app.session_state['form'] = {**{k: v for k, v in FORM.items() if k != 'holdings'},
                                 'retirement_age': 55}
    app.session_state['budget'] = {k: v for k, v in BUDGET.items() if k != 'loans'}
    app.session_state['available_savings'] = 100_000.0
    app.session_state['properties'] = [{**FLAT, 'purchase_year': 1,
                                        'landlord_status': 'intermediate',
                                        'housing_type': 'new'}]
    app.session_state['page'] = 'Rentals'
    app.run()
    app.radio[0].set_value('real_regime').run()
    assert app.session_state['rental_regime'] == 'real_regime'
    app.session_state['page'] = 'Projection'
    app.run()
    _click(app, 'Lancer')
    assert not app.exception and not app.error


def test_un_bien_incomplet_est_refuse_dans_l_application() -> None:
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_file('../web_ui/app_enhanced.py', default_timeout=60).run()
    app.session_state['page'] = 'Rentals'
    app.run()
    app.text_input[0].set_value('studio')
    _click(app, 'Ajouter le bien')
    assert app.error and "aucune hypothèse" in app.error[0].value
    assert app.session_state['properties'] == []


# --- Chronologie du capital constitué ------------------------------------------

def test_chronologie_du_capital_decoupee_en_tranches() -> None:
    from web_ui.pipeline import capital_timeline, tranche_label

    # Exemple du module capital_tranches : 10 000, 30 000, 12 000, 20 000.
    timeline = capital_timeline([10_000.0, 20_000.0, -18_000.0, 8_000.0],
                                projects=[], available_savings=None)
    assert timeline['capital'].tolist() == [10_000.0, 30_000.0, 12_000.0, 20_000.0]
    # Somme des bandes = courbe, chaque année.
    assert timeline['layers'].sum(axis=1).tolist() == timeline['capital'].tolist()
    labels = [tranche_label(t) for t in timeline['tranches']]
    assert "Placée de l'année 1 à l'année 2 (1 ans)" in labels
    negative = capital_timeline([0.0, -1_000.0], projects=[], available_savings=0.0)
    assert negative['layers'] is None and 'Capital négatif' in negative['reason']


def test_la_chronologie_est_la_courbe_du_plan_par_tranches() -> None:
    results = _tranche_results()
    timeline = results['capital_timeline']
    assert timeline['capital'].tolist() == pytest.approx(results['plan']['capital'])
    alone = run_projection(_profile(), num_scenarios=20, catalog_id='fr-2026',
                           risk_aversion=5.0)['capital_timeline']
    # Sans projet ni épargne disponible : 500 € par mois cumulés, de l'année 0 à 10.
    assert alone['capital'].tolist() == pytest.approx([6_000.0 * (k + 1) for k in range(11)])


def test_annees_a_charge_depuis_l_age_des_enfants() -> None:
    assert dependent_years_from_ages([3, 12, 24], 21) == [18, 9, 0]
    assert dependent_years_from_ages([], None) == []
    with pytest.raises(ValueError, match="âge de fin de charge"):
        dependent_years_from_ages([3], None)
    with pytest.raises(ValueError, match="âges positifs"):
        dependent_years_from_ages([-1], 18)


# --- Indicateurs repris de l'écran « Vos projections » du R --------------------

def test_patrimoine_par_niveau_de_probabilite() -> None:
    from web_ui.pipeline import wealth_bands

    paths = np.column_stack([np.zeros(101), np.arange(101, dtype=float)])
    bands = wealth_bands(paths)
    assert bands.loc[1].tolist() == [5.0, 10.0, 50.0, 90.0, 95.0]
    assert (bands.loc[0] == 0.0).all()
    results = run_projection(_profile(), num_scenarios=20, catalog_id='fr-2026',
                             risk_aversion=5.0)
    assert results['wealth_bands'].shape == (11, 5)


def test_indicateurs_du_budget() -> None:
    from web_ui.pipeline import budget_indicators

    table = pd.DataFrame({
        'salaries': [50_000.0, 50_000.0], 'pensions': [0.0, 0.0],
        'income_tax': [5_000.0, 5_000.0], 'rental_social_tax': [0.0, 0.0],
        'rental_income': [0.0, 0.0], 'rent': [0.0, 0.0],
        'loan_payments': [15_000.0, 10_000.0], 'free_savings': [3_000.0, -1_000.0],
    })
    kpi = budget_indicators(table)
    assert kpi['total_income'] == 100_000.0
    assert kpi['total_income_tax'] == 10_000.0
    assert kpi['max_debt_ratio'] == pytest.approx(0.3)
    assert (kpi['min_free_savings'], kpi['min_free_savings_year']) == (-1_000.0, 1)
    with_rents = budget_indicators(table.assign(rental_income=[0.0, 6_000.0]))
    assert with_rents['max_debt_ratio'] is None
    assert 'part retenue' in with_rents['debt_ratio_reason']


def test_l_enjeu_d_un_projet_devient_une_probabilite_exigee() -> None:
    from web_ui.pipeline import FUNDING_LEVELS, build_projects
    row = {'name': 'Voiture', 'start_year': 5, 'initial_payment': 8_000.0,
           'annual_payment': 0.0, 'duration_years': 0, 'resale': 0.0}
    assert build_projects([row])[0].funding_probability is None
    for key, (_, probability) in FUNDING_LEVELS.items():
        project = build_projects([{**row, 'funding_priority': key}])[0]
        assert project.funding_probability == probability
    with pytest.raises(ValueError, match="Enjeu « vital » inconnu"):
        build_projects([{**row, 'funding_priority': 'vital'}])


def test_le_financement_affiche_l_exigence() -> None:
    config = _profile()
    rows = [{'name': 'Voiture', 'start_year': 5, 'initial_payment': 8_000.0,
             'annual_payment': 0.0, 'duration_years': 0, 'resale': 0.0,
             'funding_priority': 'essential'}]
    from web_ui.pipeline import build_projects
    results = run_projection(config, num_scenarios=40, catalog_id='fr-2026', risk_aversion=0.5,
                             projects=build_projects(rows), available_savings=0.0)
    funding = results['funding']
    [row] = funding.itertuples()
    assert row.required == 0.95
    assert row.reached is True and row.funded_share >= 0.95


def test_l_application_projette_sur_le_gse_stochastique() -> None:
    """PR B3 (ADR 0008) : l'application tire ses scénarios du GSE stochastique en euros."""
    results = run_projection(_profile(), num_scenarios=50, catalog_id='fr-2026',
                             risk_aversion=5.0)
    info = results['scenarios']['metadata']['calibration_info']
    assert info['method'] == 'stochastic'
    assert info['currency'] == 'EUR'
    assert info['yield_curve_id'] == 'eiopa-fr-2026-09'
    assert 'valuation' in results['scenarios']
