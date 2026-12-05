"""
Écran Projection lisible en un coup d'œil : phrase-réponse, éventail par âge,
bouton « Essayer avec un exemple ».

Avant : l'écran s'ouvrait sur trois indicateurs (« Patrimoine net médian à
20 ans », « Rendement interne médian »…), l'éventail se lisait en années de
projection et rien ne permettait de voir un résultat sans tout saisir.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from web_ui.app_enhanced import EXAMPLE_INPUTS, wealth_fan_chart
from web_ui.pipeline import build_profile_config, build_projects, run_projection
from web_ui.projection_view import describe_example, headline, rounded_euros
from web_ui.saved_inputs import load_inputs

APP = str(Path(__file__).parent.parent / "web_ui" / "app_enhanced.py")


@pytest.fixture(scope='module')
def example() -> dict:
    return load_inputs(EXAMPLE_INPUTS.read_text(encoding='utf-8'))


@pytest.fixture(scope='module')
def results(example: dict) -> dict:
    form = example['form']
    income = sum(e['taxable_income'] for e in example['budget']['earners'])
    return run_projection(
        build_profile_config({**form, 'annual_income': income,
                              'holdings': example['holdings']}),
        num_scenarios=20, catalog_id='fr-2026', risk_aversion=5.0, couple=form['couple'],
        projects=build_projects(example['projects']),
        available_savings=example['available_savings'],
        budget={**example['budget'], 'loans': [], 'properties': [], 'work_changes': [],
                'rental_regime': 'micro_foncier'},
    )


def test_arrondi_au_millier() -> None:
    assert rounded_euros(237_917.0) == "238 000 €"
    assert rounded_euros(112_499.0) == "112 000 €"


def test_la_phrase_reprend_la_mediane_et_la_fourchette_apres_impot(results: dict) -> None:
    statistics = results['plan']['statistics']
    text = headline(statistics, age=40, horizon=results['plan']['horizon'])
    assert text['answer'].startswith("À 60 ans")
    assert rounded_euros(statistics['median_terminal_wealth']) in text['answer']
    assert rounded_euros(statistics['percentiles']['5']) in text['range']
    assert rounded_euros(statistics['percentiles']['95']) in text['range']
    assert "9 scénarios sur 10" in text['range']


def test_l_eventail_se_lit_en_ages_et_marque_la_mediane_apres_impot(results: dict) -> None:
    bands = results['wealth_bands']
    net = results['plan']['statistics']['median_terminal_wealth']
    fig = wealth_fan_chart(bands, results['paid_in'], start_age=40, net_median=net)
    traces = {trace.hovertemplate.split('<extra>')[1].removesuffix('</extra>'): trace
              for trace in fig.data if trace.hovertemplate}
    assert list(traces['Médiane'].x) == [40 + year for year in bands.index]
    assert list(traces['Médiane'].y) == list(bands['p50'])
    assert list(traces['Versé'].x)[-1] == 60
    assert list(traces['Après impôt'].x) == [60]
    assert list(traces['Après impôt'].y) == [net]
    assert fig.layout.xaxis.title.text == "Âge"


def test_le_resume_de_l_exemple_decrit_la_saisie(example: dict) -> None:
    text = describe_example(example)
    form = example['form']
    assert f"{form['age']} ans, retraite à {form['retirement_age']} ans" in text
    assert "voiture de 15 000 € dans 5 ans" in text
    assert "50 000 € de revenus imposables" in text
    assert "32 600 € de dépenses courantes par an" in text
    assert "épargnés par mois" not in text
    assert text.startswith("Exemple fictif")


def test_l_exemple_est_une_saisie_valide() -> None:
    raw = json.loads(EXAMPLE_INPUTS.read_text(encoding='utf-8'))
    assert load_inputs(json.dumps(raw))['form'] == raw['form']


def test_essayer_avec_un_exemple_affiche_la_reponse() -> None:
    app = AppTest.from_file(APP, default_timeout=300)
    app.run()
    next(b for b in app.button if b.label == "Essayer avec un exemple").click().run()
    assert not app.exception
    assert app.session_state.page == "Projection"
    html = " ".join(m.value for m in app.markdown)
    assert "À 60 ans, votre patrimoine net serait d'environ" in html
    assert any(i.value.startswith("Exemple fictif") for i in app.info)
    assert [t.label for t in app.tabs] == [
        "Vos placements", "Vos projets", "Budget année par année", "Et si…",
        "Méthode et limites"]
