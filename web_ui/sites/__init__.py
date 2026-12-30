"""
Sites bâtis sur la même application (ADR 0014).

Un site est une description, pas une copie : les pages montrées, leur ordre, la
page qui répond à sa question et ses textes. Il y a un fichier JSON par site,
contrôlé par ``schema.json``, qui n'admet ni taux ni montant : même saisie, mêmes
chiffres sur tous les sites. La liste des sites se déduit des fichiers présents.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from functools import cache
from pathlib import Path
from typing import Any

__all__ = [
    "DEFAULT_SITE", "ENV_MAIN_URL", "ENV_SITE", "FIRST_PAGES", "hidden_inputs", "list_sites",
    "load_site", "main_url", "site_for", "site_pages", "validate_site",
]

FOLDER = Path(__file__).parent
DEFAULT_SITE = "financyou"

#: Impose un site quelle que soit l'adresse : essai sur son ordinateur, ou serveur
#: réservé à un seul site.
ENV_SITE = "FINANCYOU_SITE"
#: Adresse de FinancYou, vers laquelle un site spécialisé renvoie.
ENV_MAIN_URL = "FINANCYOU_MAIN_URL"

#: Rubriques de la saisie qui ont leur page, et leur nom à l'écran.
INPUT_PAGES = {
    'properties': ('Rentals', "vos biens loués"),
    'projects': ('Projects', "vos projets"),
    'holdings': ('Holdings', "votre épargne existante"),
    'carbon': ('Carbon', "votre budget carbone"),
}

#: Page de saisie du bloc par lequel un site fait commencer sa Projection.
FIRST_PAGES = {'divorce': 'Separation', 'carbon': 'Carbon'}


def list_sites() -> list[str]:
    """Identifiants des sites décrits, FinancYou en premier."""
    found = sorted(p.stem for p in FOLDER.glob("*.json") if p.stem != "schema")
    return [DEFAULT_SITE, *(s for s in found if s != DEFAULT_SITE)]


def validate_site(site: Mapping[str, Any], name: str) -> None:
    """
    Contrôler une description de site : schéma, puis cohérence de ses pages.

    Raises:
        ValueError: description non conforme ; le message dit où et pourquoi.
    """
    import jsonschema

    schema = json.loads((FOLDER / "schema.json").read_text(encoding='utf-8'))
    problems = [
        f"{'/'.join(map(str, e.absolute_path)) or '<racine>'} : {e.message}"
        for e in jsonschema.Draft202012Validator(schema).iter_errors(site)
    ]
    if not problems:
        pages = [p['page'] for p in site['pages']]
        if site['id'] != name:
            problems.append(f"id « {site['id']} » différent du nom du fichier")
        if pages[0] != 'Home' or len(set(pages)) != len(pages):
            problems.append("pages : l'accueil vient en premier, et chaque page une seule fois")
        # Sans profil ni budget, aucun calcul n'est possible.
        needed = {'Profile', 'Budget', site['result_page'], *(s['page'] for s in
                                                              site['home']['steps'])}
        if site['result'] is not None:
            # Le bloc placé en tête du résultat demande la page où le saisir.
            needed |= {'Projection', FIRST_PAGES[site['result']['first']]}
        if missing := sorted(needed - set(pages)):
            problems.append(f"pages : il manque {', '.join(missing)}")
    if problems:
        raise ValueError(f"Site {name}.json invalide :\n" + "\n".join(
            f"  - {line}" for line in problems)
            + "\nCorrigez ce fichier d'après web_ui/sites/schema.json.")


@cache
def load_site(name: str) -> dict[str, Any]:
    """
    Description contrôlée d'un site.

    Raises:
        ValueError: site inconnu ou description invalide.
    """
    if name not in list_sites():
        raise ValueError(f"Site « {name} » inconnu : choisissez parmi {', '.join(list_sites())}, "
                         f"ou ajoutez web_ui/sites/{name}.json.")
    site: dict[str, Any] = json.loads((FOLDER / f"{name}.json").read_text(encoding='utf-8'))
    validate_site(site, name)
    return site


def site_for(host: str | None) -> dict[str, Any]:
    """
    Site à montrer pour l'en-tête ``Host`` reçu : celui dont le sous-domaine ouvre
    l'adresse, sinon FinancYou. ``FINANCYOU_SITE`` l'emporte sur l'adresse.
    """
    if forced := os.environ.get(ENV_SITE):
        return load_site(forced)
    first, dot, _ = (host or "").lower().partition(".")
    if dot:
        for name in list_sites():
            if load_site(name)['subdomain'] == first:
                return load_site(name)
    return load_site(DEFAULT_SITE)


def site_pages(site: Mapping[str, Any]) -> dict[str, str]:
    """Pages du site, du libellé vers l'identifiant, dans l'ordre de la navigation."""
    return {p['label']: p['page'] for p in site['pages']}


def main_url(site: Mapping[str, Any]) -> str | None:
    """Adresse de FinancYou à proposer depuis un site spécialisé, si elle est réglée."""
    url = os.environ.get(ENV_MAIN_URL, "")
    if site['id'] == DEFAULT_SITE or not url:
        return None
    if not url.startswith("https://"):
        raise ValueError(f"{ENV_MAIN_URL}={url!r} : donnez une adresse complète en https://.")
    return url


def hidden_inputs(site: Mapping[str, Any], state: Mapping[str, Any]) -> list[str]:
    """
    Rubriques remplies que ce site ne montre pas, après rechargement d'une saisie
    faite sur un autre : elles restent dans la saisie, il faut donc les dire.
    """
    pages = set(site_pages(site).values())
    return [label for key, (page, label) in INPUT_PAGES.items()
            if state.get(key) and page not in pages]
