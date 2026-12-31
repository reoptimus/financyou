"""Sites spécialisés (ADR 0014) : une description, la même application, les mêmes chiffres."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from web_ui.sites import (
    ENV_MAIN_URL,
    ENV_SITE,
    FOLDER,
    hidden_inputs,
    list_sites,
    load_site,
    main_url,
    site_for,
    site_pages,
    validate_site,
)

ROOT = Path(__file__).parent.parent
APP = str(ROOT / "web_ui" / "app_enhanced.py")


@pytest.fixture(autouse=True)
def _no_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_SITE, raising=False)
    monkeypatch.delenv(ENV_MAIN_URL, raising=False)


@pytest.mark.parametrize("name", list_sites())
def test_chaque_site_est_valide_et_a_ses_exemples(name: str) -> None:
    from web_ui.app_enhanced import EXAMPLES
    from web_ui.theme import PAGE_STYLE

    site = load_site(name)
    assert {e['id'] for e in site['examples']} <= set(EXAMPLES)
    assert set(site_pages(site).values()) <= set(PAGE_STYLE)


def test_deux_sites_n_ont_pas_la_meme_adresse() -> None:
    subdomains = [load_site(name)['subdomain'] for name in list_sites()]
    assert len(set(subdomains)) == len(subdomains)


@pytest.mark.parametrize(("host", "expected"), [
    (None, 'financyou'), ("", 'financyou'), ("localhost:8501", 'financyou'),
    ("independance", 'financyou'), ("exemple.fr", 'financyou'), ("inconnu.exemple.fr", 'financyou'),
    ("separation.exemple.fr", 'separation'), ("green.exemple.fr", 'green'),
    ("independance.exemple.fr", 'independance'), ("Independance.exemple.fr:443", 'independance'),
])
def test_le_site_se_reconnait_a_son_adresse(host: str | None, expected: str) -> None:
    assert site_for(host)['id'] == expected


def test_le_reglage_l_emporte_et_un_nom_inconnu_est_refuse(
        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_SITE, 'independance')
    assert site_for("exemple.fr")['id'] == 'independance'
    monkeypatch.setenv(ENV_SITE, 'divorces')
    with pytest.raises(ValueError, match="choisissez parmi financyou"):
        site_for("exemple.fr")


def test_une_description_ne_porte_ni_taux_ni_montant_ni_hypothese() -> None:
    site = load_site('independance')
    for text in ("La règle des 4 %", "Avec 500\u00a0000 €"):
        wrong = copy.deepcopy(site)
        wrong['home']['lead'] = text
        with pytest.raises(ValueError, match="home/lead"):
            validate_site(wrong, 'independance')
    with pytest.raises(ValueError, match="risk_aversion"):
        validate_site({**site, 'risk_aversion': 3}, 'independance')
    schema = json.loads((FOLDER / "schema.json").read_text(encoding='utf-8'))
    assert not {'"number"', '"integer"'} & set(json.dumps(schema).replace(",", " ").split())


def test_un_site_incoherent_est_refuse() -> None:
    site = copy.deepcopy(load_site('independance'))
    site['pages'] = [p for p in site['pages'] if p['page'] != 'Budget']
    with pytest.raises(ValueError, match="il manque Budget"):
        validate_site(site, 'independance')
    # Un résultat qui commence par le divorce demande la page où le saisir.
    site = copy.deepcopy(load_site('separation'))
    site['pages'] = [p for p in site['pages'] if p['page'] != 'Separation']
    site['home']['steps'] = [s for s in site['home']['steps'] if s['page'] != 'Separation']
    with pytest.raises(ValueError, match="il manque Separation"):
        validate_site(site, 'separation')


def test_le_renvoi_vers_financyou_demande_une_adresse_https(
        monkeypatch: pytest.MonkeyPatch) -> None:
    site = load_site('independance')
    assert main_url(site) is None
    monkeypatch.setenv(ENV_MAIN_URL, "https://exemple.fr")
    assert main_url(site) == "https://exemple.fr"
    assert main_url(load_site('financyou')) is None
    monkeypatch.setenv(ENV_MAIN_URL, "exemple.fr")
    with pytest.raises(ValueError, match="https://"):
        main_url(site)


def test_les_rubriques_non_montrees_sont_dites() -> None:
    state = {'carbon': {'x': 1}, 'projects': [{}], 'properties': []}
    assert hidden_inputs(load_site('independance'), state) == ["votre budget carbone"]
    assert hidden_inputs(load_site('financyou'), state) == []


def _open(monkeypatch: pytest.MonkeyPatch, site: str) -> AppTest:
    monkeypatch.setenv(ENV_SITE, site)
    app = AppTest.from_file(APP, default_timeout=120).run()
    assert not app.exception
    return app


def _nav(app: AppTest) -> list[str]:
    return [b.label for b in app.button if str(b.key).startswith('nav_')]


def test_financyou_garde_ses_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _nav(_open(monkeypatch, 'financyou')) == [
        "Accueil", "Profil", "Budget", "Épargne", "Énergie", "Projets", "Locatif", "Projection",
        "Indépendance"]


def _answer(app: AppTest) -> str:
    return next(m.value for m in app.markdown if 'class="fy-answer"' in m.value)


def test_l_exemple_donne_la_meme_reponse_sur_les_deux_sites(
        monkeypatch: pytest.MonkeyPatch) -> None:
    pilot = _open(monkeypatch, 'independance')
    assert "Projection" not in _nav(pilot) and _nav(pilot)[-1] == "Votre réponse"
    next(b for b in pilot.button if b.label == "Essayer avec un exemple").click().run()
    assert not pilot.exception and not pilot.error
    assert pilot.session_state.page == 'Independence'

    # La même saisie, remplie à la main sur FinancYou.
    main = _open(monkeypatch, 'financyou')
    for key in ('form', 'budget', 'holdings', 'projects', 'available_savings'):
        main.session_state[key] = copy.deepcopy(pilot.session_state[key])
    main.session_state.page = 'Independence'
    main.run()
    for k in range(2):
        main.number_input(key=f"independence_worked{k}").set_value(15)
    next(b for b in main.button if b.label == "Calculer").click().run()
    assert not main.exception and not main.error
    assert _answer(main) == _answer(pilot) and "ans</b>" in _answer(main)
    assert (main.session_state.independence['success']
            == pilot.session_state.independence['success'])


@pytest.mark.parametrize(("site", "divorce", "shown"), [
    ('financyou', None, True), ('independance', None, False),
    ('independance', {'year': 5, 'savings_share': 0.5, 'home_share': 0.5, 'keeps_home': False,
                      'rent': 0.0, 'children_residence': 'me', 'child_support': 0.0,
                      'compensatory_payment': 0.0}, True),
])
def test_le_divorce_ne_se_saisit_pas_sur_le_pilote_mais_se_retire(
        monkeypatch: pytest.MonkeyPatch, site: str, divorce: dict | None, shown: bool) -> None:
    app = _open(monkeypatch, site)
    app.session_state.divorce = divorce
    app.session_state.page = 'Projects'
    app.run()
    assert not app.exception
    assert ("### Divorce ou séparation" in [m.value for m in app.markdown]) is shown
    assert bool([b for b in app.button if b.key == 'remove_divorce']) is (divorce is not None)


# --- Site Séparation ------------------------------------------------------------------


def _headings(app: AppTest) -> list[str]:
    return [m.value for m in app.markdown if m.value.startswith("### ")]


def test_separation_meme_calcul_que_financyou_mais_le_divorce_d_abord(
        monkeypatch: pytest.MonkeyPatch) -> None:
    site = _open(monkeypatch, 'separation')
    assert _nav(site) == ["Accueil", "Profil", "Budget", "Séparation", "Épargne", "Projets",
                          "Votre réponse"]
    next(b for b in site.button if b.label == "Essayer avec un exemple").click().run()
    assert not site.exception and not site.error
    order = _headings(site)
    assert order.index("### Ce que change le divorce") < order.index("### Comment il évolue")
    # La vue partagée ne sait pas compter un divorce : elle n'est pas proposée ici.
    assert not [e for e in site.expander if e.label.startswith("Famille")]

    main = _open(monkeypatch, 'financyou')
    for key in ('form', 'budget', 'holdings', 'projects', 'available_savings', 'divorce'):
        main.session_state[key] = copy.deepcopy(site.session_state[key])
    main.session_state.page = 'Projection'
    main.run()
    next(b for b in main.button if b.label == "Lancer la projection").click().run()
    assert not main.exception and not main.error
    order = _headings(main)
    assert order.index("### Ce que change le divorce") > order.index("### Comment il évolue")
    assert _answer(main) == _answer(site)
    assert (main.session_state.results['plan']['todays_euros']['statistics']
            == site.session_state.results['plan']['todays_euros']['statistics'])


def test_separation_la_reponse_attend_la_saisie_de_la_separation(
        monkeypatch: pytest.MonkeyPatch) -> None:
    from web_ui.app_enhanced import SEPARATION_EXAMPLE_INPUTS
    from web_ui.saved_inputs import load_inputs

    app = _open(monkeypatch, 'separation')
    for key, value in load_inputs(SEPARATION_EXAMPLE_INPUTS.read_text(encoding='utf-8')).items():
        app.session_state[key] = value
    app.session_state.divorce = None
    # Un bien loué, rechargé depuis FinancYou, bloquerait le calcul sans page où le retirer.
    app.session_state.properties = [{'name': "Studio"}]
    app.session_state.page = 'Projection'
    app.run()
    assert "Lancer la projection" not in [b.label for b in app.button]
    next(b for b in app.button if b.label == "Aller à la séparation").click().run()
    assert app.session_state.page == 'Separation' and not app.exception
    app.button(key="separation_drop_rentals").click().run()
    assert app.session_state.properties == [] and not app.exception
    app.number_input(key="divorce_year").set_value(3)
    app.number_input(key="divorce_rent").set_value(1_000.0)
    app.button(key="divorce_save").click().run()
    assert not app.exception and not app.error
    assert app.session_state.divorce['year'] == 3

    app.session_state.page = 'Projects'
    app.run()
    assert "### Divorce ou séparation" not in _headings(app)


# --- Site Green CO₂ -------------------------------------------------------------------


def test_green_le_carbone_d_abord_et_les_memes_euros_que_financyou(
        monkeypatch: pytest.MonkeyPatch) -> None:
    site = _open(monkeypatch, 'green')
    assert _nav(site) == ["Accueil", "Profil", "Budget", "Énergie et transport", "Projets",
                          "Épargne", "Votre réponse"]
    next(b for b in site.button if b.label == "Essayer avec un exemple").click().run()
    assert not site.exception and not site.error
    order = _headings(site)
    # Le foyer, puis l'épargne dans son propre compteur, puis les euros.
    assert (order.index("### L'effet de vos projets")
            < order.index("### Ce que finance votre épargne")
            < order.index("### Et votre patrimoine"))
    # Le carbone est en tête : il n'a pas d'onglet en double.
    assert "Carbone" not in [t.label for t in site.tabs]

    main = _open(monkeypatch, 'financyou')
    for key in ('form', 'budget', 'holdings', 'projects', 'available_savings', 'carbon'):
        main.session_state[key] = copy.deepcopy(site.session_state[key])
    main.session_state.page = 'Projection'
    main.run()
    next(b for b in main.button if b.label == "Lancer la projection").click().run()
    assert not main.exception and "Carbone" in [t.label for t in main.tabs]
    assert (main.session_state.results['plan']['todays_euros']['statistics']
            == site.session_state.results['plan']['todays_euros']['statistics'])
    trajectory = [m.value for m in site.markdown if "repère national de cette" in m.value]
    assert trajectory and trajectory == [
        m.value for m in main.markdown if "repère national de cette" in m.value]


def test_green_la_reponse_attend_la_situation_du_foyer(monkeypatch: pytest.MonkeyPatch) -> None:
    from web_ui.app_enhanced import GREEN_EXAMPLE_INPUTS
    from web_ui.saved_inputs import load_inputs

    app = _open(monkeypatch, 'green')
    for key, value in load_inputs(GREEN_EXAMPLE_INPUTS.read_text(encoding='utf-8')).items():
        app.session_state[key] = value
    app.session_state.carbon = None
    app.session_state.page = 'Projection'
    app.run()
    assert "Lancer la projection" not in [b.label for b in app.button]
    next(b for b in app.button if b.label.startswith("Aller à la page Énergie")).click().run()
    assert app.session_state.page == 'Carbon' and not app.exception
