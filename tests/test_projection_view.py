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

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from web_ui.app_enhanced import EXAMPLE_INPUTS, wealth_fan_chart
from web_ui.pipeline import build_profile_config, build_projects, run_projection
from web_ui.projection_view import (
    describe_example,
    headline,
    in_unit,
    real_values_table,
    rounded_euros,
    unit_explanation,
)
from web_ui.saved_inputs import load_inputs
from web_ui.theme import fr_euros, fr_percent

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


def test_la_phrase_dit_l_unite_des_montants(results: dict) -> None:
    today = in_unit(results, 'today')['statistics']
    current = in_unit(results, 'current')['statistics']
    assert current is results['plan']['statistics']
    text = headline(today, age=40, horizon=results['plan']['horizon'], unit='today')
    assert f"{rounded_euros(today['median_terminal_wealth'])} en euros d'aujourd'hui" in (
        text['answer'].replace('<b>', '').replace('</b>', ''))
    text = headline(current, age=40, horizon=results['plan']['horizon'], unit='current')
    assert "en euros de l'époque" in text['answer']
    with pytest.raises(ValueError, match="Unité inconnue"):
        in_unit(results, 'reel')


def test_l_explication_de_l_unite_cite_l_inflation_simulee(results: dict) -> None:
    text = unit_explanation(results['plan'], age=40)
    assert text.startswith("D'ici vos 60 ans, les prix seraient multipliés par ")
    assert "sa propre inflation" in text


def test_le_tableau_face_a_l_inflation() -> None:
    values = pd.DataFrame({'livret': [1.02, 0.99, 1.01], 'cash': [0.9, 0.95, 0.92]})
    table = real_values_table(values, {'livret': "Livret A"})
    assert table['Placement'].tolist() == ["Livret A", "Argent non placé"]
    assert table['Médiane'].tolist() == [fr_euros(1_010.0), fr_euros(920.0)]
    assert table["Perd du pouvoir d'achat"].tolist() == [
        f"{fr_percent(1 / 3, 0)} des scénarios", f"{fr_percent(1.0, 0)} des scénarios"]
    assert table['9 scénarios sur 10'][1].startswith(fr_euros(902.0))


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
    assert "en euros d'aujourd'hui, dans le scénario médian" in html
    assert "### Face à l'inflation" in html
    assert "Ce que vos enfants recevraient" not in html
    assert any("Argent non placé" in d.value['Placement'].tolist() for d in app.dataframe)
    assert any(i.value.startswith("Exemple fictif") for i in app.info)
    assert [t.label for t in app.tabs] == [
        "Vos placements", "Vos projets", "Budget année par année", "Et si…",
        "Méthode et limites"]


def test_les_euros_de_l_epoque_restent_disponibles() -> None:
    app = AppTest.from_file(APP, default_timeout=300)
    app.run()
    next(b for b in app.button if b.label == "Essayer avec un exemple").click().run()
    app.session_state.display_unit = 'current'
    app.run()
    assert not app.exception
    html = " ".join(m.value for m in app.markdown)
    assert "en euros de l'époque, dans le scénario médian" in html
    assert "Euros d'aujourd'hui : patrimoine net médian" in html


def test_les_prelevements_au_deces_ont_leur_ligne() -> None:
    import numpy as np

    from investment_calculator.modules.transmission import Transmission
    from web_ui.projection_view import transmission_summary

    heirs = Transmission(
        children=1, parents=1, gross_per_child=np.array([574_200.0]),
        taxes_per_child=np.array([62_534.35]),
        life_insurance_per_child=np.array([282_800.0]),
        social_contributions_per_child=np.array([25_800.0]), known_gaps=(),
    )
    rows = dict(transmission_summary(heirs, age=40, horizon=50)['rows'])
    assert rows["Reçu avant prélèvements et droits"] == "600 000\u202f€"
    assert rows["Prélèvements sociaux dus au décès"] == "26 000\u202f€"
    assert rows["Reçu après droits"] == "512 000\u202f€"


def test_le_gain_de_l_optimisation_est_dit_avec_sa_frequence() -> None:
    import numpy as np

    from investment_calculator.modules.transmission import Transmission
    from web_ui.projection_view import heirs_optimization_gain

    def heirs(net):
        values = np.array(net, dtype=float)
        zero = np.zeros_like(values)
        return Transmission(children=2, parents=1, gross_per_child=values,
                            taxes_per_child=zero, life_insurance_per_child=zero,
                            social_contributions_per_child=zero, known_gaps=())

    text = heirs_optimization_gain(heirs([90_000, 230_000, 310_000]),
                                   heirs([100_000, 200_000, 300_000]))
    assert "<b>30\u202f000\u202f€</b> de plus" in text
    assert "dans 67\u202f% des scénarios" in text


def test_la_part_immobiliere_a_sa_ligne() -> None:
    import numpy as np

    from investment_calculator.modules.transmission import Transmission
    from web_ui.projection_view import transmission_summary

    heirs = Transmission(
        children=2, parents=1, gross_per_child=np.array([300_000.0]),
        taxes_per_child=np.array([38_194.35]), life_insurance_per_child=np.array([0.0]),
        social_contributions_per_child=np.array([0.0]), known_gaps=(),
        real_estate_per_child=np.array([100_000.0]),
    )
    rows = dict(transmission_summary(heirs, age=40, horizon=50)['rows'])
    assert rows["dont résidence principale et biens loués, valeur nette"] == "100\u202f000\u202f€"


def test_les_scenarios_epuises_sont_dits() -> None:
    import numpy as np

    from investment_calculator.modules.transmission import Transmission
    from web_ui.projection_view import transmission_summary

    heirs = Transmission(
        children=2, parents=1, gross_per_child=np.array([0.0, 300_000.0, 400_000.0, 500_000.0]),
        taxes_per_child=np.zeros(4), life_insurance_per_child=np.zeros(4),
        social_contributions_per_child=np.zeros(4), known_gaps=(),
        exhausted=np.array([True, False, False, False]),
    )
    text = transmission_summary(heirs, age=40, horizon=50)['range']
    assert "<strong>25 %</strong> des scénarios, vos placements sont épuisés" in text
    assert text.endswith("n'en reçoivent rien.")
