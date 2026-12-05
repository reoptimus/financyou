"""
Saisie plus sûre (audit UI/UX du 2026-12-03, points 15 et 16) : un champ par
enfant au lieu d'une liste « 5, 8 » en texte libre, et les années comptées
depuis aujourd'hui traduites en année civile et en âge.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).parent.parent / "web_ui" / "app_enhanced.py")
FORM = {'age': 40, 'retirement_age': 60, 'couple': False, 'max_equity': None,
        'min_bond': None}
YEAR = date.today().year


def test_un_champ_par_enfant_selon_leur_nombre() -> None:
    app = AppTest.from_file(APP, default_timeout=60)
    app.session_state['form'] = FORM
    app.session_state['page'] = 'Budget'
    app.run()
    assert not app.text_input or all('virgule' not in t.label for t in app.text_input)
    app.number_input(key='n_children').set_value(2).run()
    labels = [f.label for f in app.number_input]
    assert "Âge de l'enfant 1" in labels and "Âge de l'enfant 2" in labels
    app.number_input(key='n_coming').set_value(1).run()
    assert any(f.label.startswith("Arrivée de l'enfant à venir 1") and f"0 = {YEAR}" in f.label
               for f in app.number_input)


def test_un_age_manquant_est_refuse_avec_un_message() -> None:
    app = AppTest.from_file(APP, default_timeout=60)
    app.session_state['form'] = FORM
    app.session_state['page'] = 'Budget'
    app.run()
    app.radio(key='home_status').set_value('tenant').run()
    app.number_input(key='home_rent').set_value(0.0)
    app.number_input(key='n_children').set_value(1).run()
    for key, value in {'inc0': 30_000.0, 'gro0': 0.0, 'expenses': 20_000.0}.items():
        app.number_input(key=key).set_value(value)
    next(b for b in app.button if b.label == 'Enregistrer le budget').click().run()
    assert any("l'âge de chaque enfant" in e.value for e in app.error)
    assert app.session_state['budget'] is None


def test_les_annees_des_projets_se_lisent_en_annee_et_en_age() -> None:
    app = AppTest.from_file(APP, default_timeout=60)
    app.session_state['form'] = FORM
    app.session_state['projects'] = [{
        'name': 'Voiture', 'start_year': 3, 'initial_payment': 15_000.0,
        'annual_payment': 0.0, 'duration_years': 0, 'resale': 0.0,
    }]
    app.session_state['page'] = 'Projects'
    app.run()
    assert not app.exception
    texts = " ".join(c.value for c in app.caption)
    assert f"Début {YEAR + 3}, à 43 ans" in texts
    assert any(f"0 = {YEAR}, à 40 ans" in c.value for c in app.caption)
