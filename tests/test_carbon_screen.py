"""
Écran du budget carbone (ADR 0011) : page « Énergie et transport », questions
carbone d'un projet, onglet « Carbone », et l'absence d'effet sur les euros.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from investment_calculator.carbon_factors import load_carbon_factors
from investment_calculator.modules.savings_footprint import savings_footprint
from investment_calculator.saisie import (
    FORMAT,
    dump_inputs,
    input_errors,
    load_inputs,
    load_schema,
)
from web_ui.carbon_page import mass, tonnes
from web_ui.carbon_view import (
    CARBON_KINDS,
    POWERS,
    PROJECT_KINDS,
    abatement_text,
    carbon_outlook,
    carbon_project,
    factors_for,
    group_rows,
    household_from,
    savings_amounts,
    savings_emissions_for,
)
from web_ui.project_templates import TEMPLATES, project_row

APP = str(Path(__file__).parent.parent / "web_ui" / "app_enhanced.py")
FACTORS = load_carbon_factors("fr-2026")
DEFS = load_schema()["$defs"]
CARBON: dict[str, Any] = {
    'residents': 2,
    'home': {'energy': 'gas', 'surface_m2': 100.0, 'annual_kwh': 12_000.0, 'dpe': None,
             'other_electricity_kwh': 2_000.0},
    'cars': [{'name': "Voiture 1", 'power': 'diesel', 'size': 'medium', 'annual_km': 10_000.0,
              'consumption_per_100km': 6.0}],
    'travel': {'short_haul_hours': 0.0, 'long_haul_hours': 0.0, 'train_km': 0.0, 'bus_km': 0.0,
               'metro_km': 0.0},
}


def _project(template: str, values: dict[str, float], carbon: dict[str, Any] | None,
             name: str = "Projet") -> dict[str, Any]:
    row = {**project_row(template, name, values), 'funding_priority': None,
           'template': template, 'answers': values}
    return row if carbon is None else {**row, 'carbon': carbon}


HEAT_PUMP = _project(
    'energy_works', {'start': 1.0, 'cost': 12_000.0, 'saving': 700.0, 'years': 20.0},
    {'kind': 'heating', 'energy': 'heat_pump', 'annual_kwh': 3_600.0, 'dpe': None}, "PAC")
CAR = _project(
    'upkeep', {'start': 2.0, 'cost': 25_000.0, 'upkeep': 500.0, 'years': 8.0, 'resale': 5_000.0},
    {'kind': 'car', 'power': 'electric', 'size': 'medium', 'annual_km': 10_000.0,
     'consumption_per_100km': 20.0, 'replaces': "Voiture 1", 'is_new': True}, "Voiture électrique")
TRIP = _project('one_off', {'start': 3.0, 'cost': 4_000.0},
                {'kind': 'trip', 'short_haul_hours': 0.0, 'long_haul_hours': 10.0}, "Voyage")
STUDIES = _project('studies', {'start': 0.0, 'annual_cost': 5_000.0, 'years': 3.0}, None, "Études")


def _outlook(projects: list[dict[str, Any]], carbon: dict[str, Any] = CARBON) -> Any:
    return carbon_outlook(carbon, projects, first_year=2026, n_years=10, factors=FACTORS)


# --- Du format de saisie au moteur ----------------------------------------------------


def test_effets_verifies_a_la_main() -> None:
    outlook = _outlook([HEAT_PUMP, CAR, TRIP, STUDIES])
    pump, car, trip = outlook.projects
    # 12 000 × 0,215 → 3 600 × 0,0461 : −2,414 t par an.
    assert pump.yearly == pytest.approx(-2.41404)
    assert pump.total == pytest.approx(9 * -2.41404)
    # 12 000 − 700 × 20 = −2 000 € pour 48,28 t évitées.
    assert pump.cost is not None
    assert pump.cost.euros_per_tonne == pytest.approx(-2_000 / 48.2808)
    # Usage : 10 000 km × [(6 × 3,49 − 20 × 0,0461) / 100 + 0,0027 − 0,0093].
    use = 10 * (0.06 * 3.49 - 0.2 * 0.0461 + 0.0027 - 0.0093)
    made = (1_800 * 6.6 + 63 * 176.5) / 1000
    assert car.yearly == pytest.approx(-use)
    assert car.first_year == pytest.approx(made - use)
    assert car.cost is None
    # 10 h × 750 km/h × 0,18 kg/km, la seule année du voyage.
    assert (trip.first_year, trip.yearly) == (pytest.approx(1.35), 0.0)
    assert outlook.uncounted == ["Études"]
    # Trajectoire par personne : les trois projets ensemble, à deux habitants.
    gap = outlook.with_projects - outlook.without_projects
    assert gap[0] == 0.0
    assert gap[-1] == pytest.approx((pump.yearly + car.yearly) / 2)


def test_un_projet_au_dela_de_l_horizon_est_dit_tel() -> None:
    late = {**TRIP, 'start_year': 30}
    (trip,) = _outlook([late]).projects
    assert trip.first_year is None and trip.yearly is None and trip.total == 0.0


def test_travaux_a_energie_inchangee_sans_reponse_refuses() -> None:
    works = {**HEAT_PUMP, 'carbon': {'kind': 'heating', 'energy': 'gas', 'annual_kwh': None,
                                     'dpe': None}}
    with pytest.raises(ValueError, match="garde la même énergie"):
        carbon_project(works, CARBON)


def test_la_voiture_remplacee_se_designe_par_son_nom() -> None:
    second = {**CARBON['cars'][0], 'name': "Break", 'annual_km': 0.0}
    # Une voiture ajoutée devant ne change pas celle que le projet remplace.
    reordered = {**CARBON, 'cars': [second, *CARBON['cars']]}
    project = carbon_project(CAR, reordered)
    assert project is not None and project.replaces == 1  # type: ignore[union-attr]
    with pytest.raises(ValueError, match="absente de la page"):
        carbon_project(CAR, {**CARBON, 'cars': [second]})
    with pytest.raises(ValueError, match="même nom"):
        household_from({**CARBON, 'cars': [CARBON['cars'][0]] * 2})


def test_les_reponses_absentes_sont_signalees() -> None:
    vague = {**CARBON, 'home': {**CARBON['home'], 'annual_kwh': None}}
    outlook = _outlook([HEAT_PUMP], vague)
    assert 'home_energy' in outlook.footprint.estimated
    assert outlook.projects[0].estimated
    assert not _outlook([HEAT_PUMP]).projects[0].estimated


def test_pas_de_facteurs_pour_un_pays_non_couvert() -> None:
    assert factors_for("FR") is not None
    assert factors_for("ZZ") is None


def test_les_textes_disent_gain_ou_cout() -> None:
    (pump,) = _outlook([HEAT_PUMP]).projects
    assert abatement_text(pump.cost, lambda v: f"{v:.0f} €") == "Gain de 41 € par tonne évitée"
    assert abatement_text(None, str) == "Non calculé"
    assert (tonnes(-0.04, signed=True), tonnes(-2.41), tonnes(1.35, signed=True)) == (
        "moins de 0,1 t", "−2,4 t", "+1,4 t")


def test_l_epargne_se_lit_par_emetteur_sans_total() -> None:
    plan = {'amounts': pd.DataFrame([{'cto_obligations': 5_000.0, 'cto_actions': 0.4},
                                     {'cto_obligations': 9_000.0, 'cto_actions': 0.0}]),
            'existing_holdings': [{'placement': 'pea_actions', 'value': 10_000.0},
                                  {'placement': 'livret_a', 'value': 2_000.0},
                                  {'placement': 'cto_obligations', 'value': 1_000.0}]}
    amounts = savings_amounts(plan)
    assert amounts == {'cto_obligations': 6_000.0, 'pea_actions': 10_000.0, 'livret_a': 2_000.0}
    emissions = savings_emissions_for('fr-2026')
    assert emissions is not None and savings_emissions_for('zz-2026') is None
    companies, states, bank = group_rows(savings_footprint(amounts, emissions))
    assert (companies.label, mass(companies.direct_kg), mass(companies.with_scope3_kg)) == (
        "Entreprises", "581 kg", "9,3 t")
    # 6 000 € d'emprunts d'État × 112 kg pour 1 000 €.
    assert (states.label, mass(states.direct_kg), states.with_scope3_kg) == (
        "États", "672 kg", "Sans objet")
    assert (mass(bank.direct_kg), bank.with_scope3_kg) == ("106 kg", "Non publié")
    assert mass(0.2) == "moins de 1 kg"


# --- Format de saisie -----------------------------------------------------------------


def test_la_saisie_carbone_fait_l_aller_retour() -> None:
    state = {'projects': [HEAT_PUMP, CAR, TRIP, STUDIES], 'carbon': CARBON,
             'rental_regime': 'micro_foncier'}
    text = dump_inputs(state)
    assert input_errors(json.loads(text)) == []
    loaded = load_inputs(text)
    assert loaded['carbon'] == CARBON and loaded['projects'] == state['projects']


def test_un_ancien_fichier_se_recharge_sans_carbone() -> None:
    assert load_inputs(json.dumps({'format': FORMAT}))['carbon'] is None


def test_une_rubrique_carbone_abimee_est_refusee_avec_son_chemin() -> None:
    broken = copy.deepcopy(CARBON)
    broken['home']['energy'] = 'charbon'
    with pytest.raises(ValueError, match="carbon/home/energy"):
        load_inputs(json.dumps({'format': FORMAT, 'carbon': broken}))


def test_les_listes_du_schema_sont_celles_des_facteurs() -> None:
    assert DEFS['energy']['enum'] == list(FACTORS.document['energies'])
    assert DEFS['dpe']['enum'] == [*FACTORS.document['dpe_kwh_per_m2'], None]
    assert DEFS['car_size']['enum'] == list(FACTORS.document['cars']['sizes'])
    assert DEFS['car_power']['enum'] == list(POWERS)
    kinds = [v['properties']['kind']['const'] for v in DEFS['project_carbon']['oneOf']]
    assert kinds == list(CARBON_KINDS)
    assert set(PROJECT_KINDS) <= set(TEMPLATES)


# --- Dans l'application ---------------------------------------------------------------


def _app(page: str, **state: Any) -> AppTest:
    app = AppTest.from_file(APP, default_timeout=300)
    for key, value in state.items():
        app.session_state[key] = copy.deepcopy(value)
    app.session_state['page'] = page
    return app.run()


def _button(app: AppTest, label: str) -> Any:
    return next(b for b in app.button if b.label == label)


def test_remplir_la_page_energie_et_transport() -> None:
    app = _app('Carbon')
    _button(app, "Enregistrer").click().run()
    assert "nombre de voitures" in app.error[0].value
    assert app.session_state['carbon'] is None
    app.number_input(key='carbon_car_count').set_value(1).run()
    app.number_input(key='carbon_residents').set_value(2)
    app.number_input(key='carbon_surface').set_value(100.0)
    app.selectbox(key='carbon_energy').set_value('gas')
    app.number_input(key='carbon_home_kwh').set_value(12_000.0)
    app.number_input(key='carbon_other_kwh').set_value(2_000.0)
    app.selectbox(key='carbon_car0_power').set_value('diesel')
    app.selectbox(key='carbon_car0_size').set_value('medium')
    app.number_input(key='carbon_car0_km').set_value(10_000.0)
    app.number_input(key='carbon_car0_consumption').set_value(6.0)
    for key in CARBON['travel']:
        app.number_input(key=f'carbon_{key}').set_value(0.0)
    _button(app, "Enregistrer").click().run()
    assert not app.exception and not app.error
    assert app.session_state['carbon'] == CARBON
    assert any("par personne et par an" in m.value for m in app.markdown)
    # Revenir sur la page rouvre les réponses ; les effacer vide la rubrique.
    app.session_state['page'] = 'Budget'
    app.run()
    app.session_state['page'] = 'Carbon'
    app.run()
    assert app.number_input(key='carbon_home_kwh').value == 12_000.0
    app.button(key='carbon_clear').click().run()
    assert app.session_state['carbon'] is None
    assert app.number_input(key='carbon_home_kwh').value is None


def test_sans_la_page_les_projets_ne_posent_aucune_question_carbone() -> None:
    app = _app('Projects', projects=[])
    app.selectbox(key='project_template').set_value('upkeep').run()
    assert not [s for s in app.selectbox if "carbone" in s.label]


def test_saisir_puis_modifier_le_carbone_d_un_projet() -> None:
    app = _app('Projects', projects=[], carbon=CARBON)
    app.selectbox(key='project_template').set_value('upkeep').run()
    app.selectbox(key='project_carbon_kind_upkeep').set_value('car').run()
    app.text_input[0].set_value("Voiture électrique")
    for key, value in CAR['answers'].items():
        app.number_input(key=f'project_upkeep_{key}').set_value(value)
    _button(app, "Ajouter le projet").click().run()
    assert "budget carbone" in app.error[0].value and "motorisation" in app.error[0].value
    app.selectbox(key='project_carbon_car_power').set_value('electric')
    app.selectbox(key='project_carbon_car_size').set_value('medium')
    app.number_input(key='project_carbon_car_km').set_value(10_000.0)
    app.number_input(key='project_carbon_car_consumption').set_value(20.0)
    app.selectbox(key='project_carbon_car_replaces').set_value("Voiture 1")
    app.radio(key='project_carbon_car_is_new').set_value(True)
    _button(app, "Ajouter le projet").click().run()
    assert not app.exception and not app.error
    (row,) = app.session_state['projects']
    assert row['carbon'] == CAR['carbon']
    assert any("effet carbone renseigné" in c.value for c in app.caption)
    _button(app, "Modifier").click().run()
    assert app.selectbox(key='project_carbon_car_e1_power').value == 'electric'
    app.number_input(key='project_carbon_car_e1_km').set_value(8_000.0)
    _button(app, "Enregistrer le projet").click().run()
    assert app.session_state['projects'][0]['carbon']['annual_km'] == 8_000.0


def test_l_onglet_carbone_ne_change_aucun_euro() -> None:
    app = AppTest.from_file(APP, default_timeout=300).run()
    _button(app, "Essayer avec un exemple").click().run()
    assert "Carbone" not in [t.label for t in app.tabs]
    projects = [*app.session_state['projects'], HEAT_PUMP]
    app.session_state['projects'] = copy.deepcopy([{k: v for k, v in p.items() if k != 'carbon'}
                                                   for p in projects])
    app.run()
    _button(app, "Recalculer").click().run()
    before = app.session_state['results']['plan']['statistics']
    # Répondre aux questions carbone ne rend pas le résultat périmé…
    app.session_state['carbon'] = copy.deepcopy(CARBON)
    app.session_state['projects'] = copy.deepcopy(projects)
    app.run()
    assert not app.exception
    assert "Relancer la projection" in [b.label for b in app.button]
    assert "Carbone" in [t.label for t in app.tabs]
    assert any("PAC" in m.value and "par tonne évitée" in m.value for m in app.markdown)
    # Le compteur de l'épargne est à part, par émetteur.
    assert any("Ce que finance votre épargne" in m.value for m in app.markdown)
    assert any("Émetteur" in m.value and "Montant placé" in m.value for m in app.markdown)
    assert any("ne s'additionnent pas" in c.value for c in app.caption)
    # … et relancer donne exactement les mêmes euros.
    _button(app, "Relancer la projection").click().run()
    assert app.session_state['results']['plan']['statistics'] == before
    # « Et si… » : le même projet retiré, en euros et en CO₂.
    app.radio(key="what_if_choice").set_value(f"project:{len(projects) - 1}").run()
    app.button(key="what_if_run").click().run()
    assert not app.exception and not app.error
    text = " ".join(m.value for m in app.markdown)
    assert "Écart de médiane" in text and "sans ce projet, soit +" in text
