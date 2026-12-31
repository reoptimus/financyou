"""
Page d'accueil publique (``landing/``) : les montants affichés sont ceux du
moteur, les phrases écrites autour restent vraies, et la construction refuse
de collecter des adresses sans les pages légales.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from landing.build import VARIANTS, build, euros, fill, page_values
from landing.figures import FIGURES, ROOT, compute_figures
from landing.green_figures import GREEN_FIGURES, compute_green_figures
from landing.independence_figures import INDEPENDENCE_FIGURES, compute_independence_figures
from landing.separation_figures import SEPARATION_FIGURES, compute_separation_figures


@pytest.fixture(scope="module")
def figures() -> dict[str, Any]:
    return json.loads(FIGURES.read_text(encoding='utf-8'))


def _flat(value: Any, name: str = "") -> dict[str, float]:
    if isinstance(value, dict):
        items = list(value.items())
    elif isinstance(value, list):
        items = list(enumerate(value))
    else:
        return {name: float(value)}
    return {k: v for key, item in items for k, v in _flat(item, f"{name}/{key}").items()}


def test_les_chiffres_sont_ceux_du_moteur(figures: dict[str, Any]) -> None:
    """S'il échoue après un changement voulu du moteur : ``python -m landing.figures``."""
    assert _flat(figures) == pytest.approx(_flat(compute_figures()), rel=1e-3)


def test_le_releve_tombe_juste_une_fois_arrondi(figures: dict[str, Any]) -> None:
    lines = {name: round(value / 1000) for name, value in figures['waterfall'].items()}
    kept = lines['existing_savings'] + lines['contributions'] + lines['market_gains']
    removed = lines['projects'] + lines['fees'] + lines['income_tax'] + lines['exit_tax']
    assert kept - removed == lines['net_wealth']


def test_les_phrases_ecrites_restent_vraies(figures: dict[str, Any]) -> None:
    median, age = figures['bands']['p50'], figures['age']
    # « Deux creux » : l'année sabbatique et l'achat, le second étant le plus bas.
    sabbatical, purchase = figures['sabbatical_age'] - age, figures['second_home_age'] - age
    falls = [k for k in range(1, len(median)) if median[k] < median[k - 1]]
    assert falls == [sabbatical, purchase]
    assert min(median) == median[purchase]
    # « environ un tiers des gains »
    assert float(page_values(figures)['charges_share']) == pytest.approx(100 / 3, abs=3)


def test_aucun_montant_ecrit_en_dur_dans_les_modeles() -> None:
    for template in (ROOT / "templates").glob("*.html"):
        assert not re.search(r"\d[\s\u00a0\u202f]*€", template.read_text(encoding='utf-8')), (
            f"{template.name} : un montant est écrit à la main, passez par figures.json.")


def test_montant_a_la_francaise() -> None:
    assert euros(518_907.7) == "519\u00a0000\u00a0€"
    assert euros(93_300, step=100) == "93\u00a0300\u00a0€"


def test_une_valeur_inconnue_est_refusee() -> None:
    with pytest.raises(ValueError, match="valeur inconnue"):
        fill("<p>{{inconnue}}</p>", {})


def test_apercu_sans_collecte_ni_lien_mort(tmp_path: Path) -> None:
    build(tmp_path)
    for variant in VARIANTS:
        page = (tmp_path / f"{variant}.html").read_text(encoding='utf-8')
        assert 'data-endpoint=""' in page
        assert 'content="noindex"' in page
        assert "Mentions légales" not in page
        assert "{{" not in page
        # Aucune ressource tierce : ni police ni script venus d'ailleurs.
        assert not re.search(r'(?:src|href)="(?:https?:)?//', page)
    for sheet in tmp_path.glob("*.css"):
        for name in re.findall(r"url\(([^)]+)\)", sheet.read_text(encoding='utf-8')):
            assert (tmp_path / name).is_file()


def test_rien_n_est_enregistre_dans_le_navigateur() -> None:
    """Un stockage pourrait exiger un bandeau de consentement : le test s'en passe."""
    script = (ROOT / "static" / "ab.js").read_text(encoding='utf-8')
    assert not re.search(r"localStorage|sessionStorage|indexedDB|\.cookie", script)


def test_la_collecte_exige_https_et_les_pages_legales(tmp_path: Path) -> None:
    site = tmp_path / "site"
    for wrong in ("http://exemple.fr", "https://exemple.fr/"):
        with pytest.raises(ValueError, match="sans barre finale"):
            build(site, site_url=wrong)
    with pytest.raises(ValueError, match="--privacy-url"):
        build(site, site_url="https://exemple.fr")
    build(site, site_url="https://exemple.fr", legal_url="mentions.html",
          privacy_url="confidentialite.html")
    page = (site / "a.html").read_text(encoding='utf-8')
    assert 'data-endpoint="https://exemple.fr/collecte.php"' in page
    assert "noindex" not in page
    assert 'href="confidentialite.html"' in page
    assert (site / "collecte.php").is_file()
    # Les réglages, qui portent des secrets, ne partent jamais avec le site.
    assert not list(site.glob("*config*.php"))
    build(site)
    assert not (site / "collecte.php").exists()


def test_un_dossier_etranger_n_est_pas_efface(tmp_path: Path) -> None:
    (tmp_path / "photo.jpg").write_text("à garder", encoding='utf-8')
    with pytest.raises(ValueError, match="autre chose"):
        build(tmp_path)
    assert (tmp_path / "photo.jpg").is_file()


def test_site_independance_ses_chiffres_sont_ceux_du_moteur() -> None:
    """S'il échoue après un changement voulu : ``python -m landing.independence_figures``."""
    figures = json.loads(INDEPENDENCE_FIGURES.read_text(encoding='utf-8'))
    assert _flat(figures) == pytest.approx(_flat(compute_independence_figures()), rel=1e-3)
    assert figures['level'] == 0.95  # « 19 scénarios sur 20 », écrit dans le modèle


def test_site_separation_ses_chiffres_sont_ceux_du_moteur() -> None:
    """S'il échoue après un changement voulu : ``python -m landing.separation_figures``."""
    figures = json.loads(SEPARATION_FIGURES.read_text(encoding='utf-8'))
    assert _flat(figures) == pytest.approx(_flat(compute_separation_figures()), rel=1e-3)
    # Phrases du modèle : l'épargne baisse, et le partage du logement rapporte.
    assert 0 < figures['after'] < figures['before'] and figures['home_share'] > 0
    row = json.loads((ROOT.parent / "web_ui/data/saisie-separation.json").read_text("utf-8"))
    divorce, budget = row['divorce'], row['budget']
    assert (divorce['savings_share'], divorce['home_share'], divorce['keeps_home'],
            divorce['children_residence']) == (0.5, 0.5, False, 'shared')
    assert len(budget['children_ages']) == 2 and budget['home']['loan'] is not None


def test_site_green_ses_chiffres_sont_ceux_du_moteur() -> None:
    """S'il échoue après un changement voulu : ``python -m landing.green_figures``."""
    figures = json.loads(GREEN_FIGURES.read_text(encoding='utf-8'))
    assert _flat(figures) == pytest.approx(_flat(compute_green_figures()), rel=1e-3)
    # Phrases du modèle : deux pics au-dessus d'aujourd'hui, puis une baisse, qui reste
    # au-dessus du repère ; la voiture compense sa fabrication avant la fin du dessin.
    path = figures['with_projects']
    assert sum(value > path[0] for value in path) == 2
    assert figures['reference_high'] < figures['last'] < figures['today']
    assert figures['pump_cost_per_tonne'] > 0
    assert figures['car_years'] < figures['last_year'] - figures['first_year']


@pytest.mark.parametrize(("site", "letter"), [("independance", "i"), ("separation", "s"),
                                               ("green", "g")])
def test_site_specialise_une_page_sans_tirage_mais_comptee(
        tmp_path: Path, site: str, letter: str) -> None:
    build(tmp_path, site=site)
    page = (tmp_path / "index.html").read_text(encoding='utf-8')
    assert f'data-variant="{letter}" data-count="always"' in page and "{{" not in page
    assert 'content="noindex"' in page and 'data-endpoint=""' in page
    assert not (tmp_path / "a.html").exists()
    assert (tmp_path / f"{letter}.css").is_file()
    build(tmp_path)  # la page de FinancYou garde son tirage
    assert "data-count" not in (tmp_path / "a.html").read_text(encoding='utf-8')
    with pytest.raises(ValueError, match="choisissez parmi financyou, independance"):
        build(tmp_path, site="divorce")
