"""
Barre d'étapes avec état et « Étape suivante » (audit UI/UX du 2026-12-03,
point 9) : on voit ce qui est rempli et ce qui est facultatif, et on avance
d'une page à l'autre sans revenir à la navigation.
"""

from __future__ import annotations

from pathlib import Path

from streamlit.testing.v1 import AppTest

from web_ui.app_enhanced import OPTIONAL_PAGES, PAGES, step_css, step_status

APP = str(Path(__file__).parent.parent / "web_ui" / "app_enhanced.py")


def test_les_etapes_remplies_se_lisent_dans_la_saisie() -> None:
    assert step_status({}) == set()
    state = {'form': {'age': 40}, 'budget': {'earners': []}, 'holdings': [],
             'projects': [{'name': 'voiture'}], 'properties': [], 'results': None}
    assert step_status(state) == {'Profile', 'Budget', 'Projects'}


def test_les_pastilles_marquent_l_etat_et_le_facultatif() -> None:
    css = step_css({'Profile'})
    assert ".st-key-nav_Profile button::after" in css
    assert ".st-key-nav_Budget button::after" not in css
    for page in OPTIONAL_PAGES:
        assert f".st-key-nav_{page} button[kind=\"tertiary\"]" in css
    assert OPTIONAL_PAGES == {'Holdings', 'Carbon', 'Projects', 'Rentals'}


def _next(app: AppTest):
    return [b for b in app.button if b.label.startswith("Étape suivante")]


def test_etape_suivante_d_une_page_a_l_autre() -> None:
    app = AppTest.from_file(APP, default_timeout=60)
    app.run()
    assert not _next(app), "l'accueil a son propre bouton Commencer"
    app.session_state.page = 'Profile'
    app.run()
    visited = ['Profile']
    while _next(app):
        _next(app)[0].click().run()
        assert not app.exception
        visited.append(app.session_state.page)
    # Toutes les pages, dans l'ordre de la navigation, jusqu'à la Projection.
    assert visited == [p for p in PAGES.values() if p != 'Home']


def test_le_libelle_dit_si_l_etape_suivante_est_facultative() -> None:
    app = AppTest.from_file(APP, default_timeout=60)
    app.session_state.page = 'Budget'
    app.run()
    assert _next(app)[0].label == "Étape suivante : Épargne (facultatif)"
