"""
Construction de la page d'accueil publique : trois versions et leur aiguillage.

    python -m landing.build                       # aperçu, inscriptions fermées
    python -m landing.build --site independance   # page du site Indépendance financière
    python -m landing.build --site separation     # page du site Séparation
    python -m landing.build --site green          # page du site Green CO₂
    python -m landing.build --site-url https://… --legal-url https://… --privacy-url https://…

Les pages sont écrites dans ``outputs/landing`` (non versionné). Aucun montant
n'est écrit dans les modèles : ils viennent de ``figures.json`` et de ses voisins,
calculés par le moteur (voir :mod:`landing.figures`, :mod:`landing.independence_figures`,
:mod:`landing.separation_figures` et :mod:`landing.green_figures`).
"""

from __future__ import annotations

import argparse
import html
import json
import re
import shutil
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from landing.figures import FIGURES, ROOT
from landing.green_figures import GREEN_FIGURES
from landing.independence_figures import INDEPENDENCE_FIGURES
from landing.separation_figures import SEPARATION_FIGURES

VARIANTS = ("a", "b", "c")
OUTPUT = ROOT.parent / "outputs" / "landing"
# Page unique d'un site spécialisé : sa lettre dans les compteurs et chez Brevo.
SINGLE_PAGES = {'independance': "i", 'separation': "s", 'green': "g"}
SITES = ("financyou", *SINGLE_PAGES)
HEADS = {
    'financyou': ("FinancYou : votre épargne après impôts et frais",
                  "FinancYou simule l’épargne de votre foyer jusqu’à la retraite, après impôts "
                  "et frais."),
    'independance': ("À quel âge vivre de votre patrimoine ? FinancYou",
                     "L’âge où votre capital peut payer vos dépenses à la place de votre "
                     "salaire, après impôts et frais, et ce qu’il faudrait pour y arriver plus "
                     "tôt."),
    'separation': ("Votre patrimoine après une séparation : FinancYou",
                   "Votre part du logement et de l’épargne, votre nouveau budget et votre "
                   "patrimoine à la retraite après un divorce, après impôts et frais."),
    'green': ("Combien de CO₂ vos projets évitent-ils ? FinancYou",
              "Chauffage, voiture, voyages : l’effet de vos projets sur les émissions de votre "
              "foyer et sur votre patrimoine, année après année."),
}
NO_BREAK = "\u00a0"

# Repère des dessins : largeur 1 000, étirée à celle de l'écran.
WIDTH = 1000
FAN_HEIGHT, FAN_MAX = 420, 1_000_000
YEARLY_MAX = 24_000
TONNES_MAX = 14
PATH_HEIGHT, PATH_MAX = 480, 700_000

ICONS = {
    'cap': '<path d="M2 9l10-5 10 5-10 5z"/><path d="M6 11.5V16c3 3 9 3 12 0v-4.5"/>',
    'bag': '<path d="M6 21V10a6 6 0 0 1 12 0v11z"/><path d="M9 4.5V3h6v1.5M9 15h6v6"/>',
    'house': '<path d="M3 11l9-7 9 7"/><path d="M5 10v10h14V10M10 20v-6h4v6"/>',
    'sun': '<circle cx="12" cy="12" r="4"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2'
           'M17 17l2 2M19 5l-2 2M7 17l-2 2"/>',
    'wallet': '<path d="M3 7h16v13H3z"/><path d="M3 7l12-4v4M15 13h4"/>',
    'children': '<circle cx="8" cy="7" r="3"/><circle cx="17" cy="10" r="2"/>'
                '<path d="M3 20v-3a5 5 0 0 1 10 0v3M14 20v-2a3 3 0 0 1 6 0v2"/>',
    'key': '<circle cx="8" cy="15" r="4"/><path d="M11 12l8-8M16 7l3 3"/>',
    'gift': '<path d="M4 10h16v10H4zM3 7h18v3H3zM12 7v13"/>'
            '<path d="M12 7C9 7 7 5 8.5 3.5S12 5 12 7c0-2 2-5 3.5-3.5S15 7 12 7"/>',
}


def icon(name: str) -> str:
    return f'<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">{ICONS[name]}</svg>'


def euros(value: float, step: int = 1000) -> str:
    """Montant arrondi (au millier par défaut), à la française : « 519 000 € »."""
    return f"{round(value / step) * step:,}".replace(",", NO_BREAK) + NO_BREAK + "€"


def no_break(text: str) -> str:
    """Espaces insécables du texte (nombres, unités, ponctuation), hors balises."""
    def fix(match: re.Match[str]) -> str:
        fixed = re.sub(r" (?=[€:?;!])|(?<=\d) (?=\d{3}\b)|(?<=\d) (?=(?:ans|t)\b)|(?<=[+−]) ",
                       NO_BREAK, match[1])
        return f">{fixed}<"
    return re.sub(r">([^<>]+)<", fix, text)


def _points(values: Sequence[float], height: int, top: float) -> list[str]:
    if max(values) > top:
        raise ValueError(
            f"Un montant de {max(values):.0f} € dépasse le haut du dessin ({top:.0f} €) : "
            "relevez FAN_MAX, PATH_MAX ou YEARLY_MAX dans landing/build.py."
        )
    last = len(values) - 1
    return [f"{k / last * WIDTH:.1f} {height * (1 - value / top):.1f}"
            for k, value in enumerate(values)]


def fan_chart(figures: Mapping[str, Any]) -> str:
    """Éventail de la version A et, à droite, la fourchette nette d'impôt de sortie."""
    curves = {name: _points(values, FAN_HEIGHT, FAN_MAX)
              for name, values in figures['bands'].items()}

    def between(high: str, low: str) -> str:
        return "M" + " L".join(curves[high] + curves[low][::-1]) + " Z"

    def top(value: float) -> str:
        return f"{(1 - value / FAN_MAX) * 100:.2f}%"

    low, median, high = figures['low'], figures['median'], figures['high']
    age, end = figures['age'], figures['retirement_age']
    return f"""<div class="fan">
      <svg role="img" aria-label="Éventail du patrimoine simulé, de {age} à {end} ans" \
viewBox="0 0 {WIDTH} {FAN_HEIGHT}" preserveAspectRatio="none">
        <path class="outer" d="{between('p95', 'p5')}"/>
        <path class="inner" d="{between('p90', 'p10')}"/>
        <path class="median" d="M{' L'.join(curves['p50'])}"/>
      </svg>
      <div class="fan-side">
        <div class="fan-range" style="top: {top(high)}; \
height: {(high - low) / FAN_MAX * 100:.2f}%"></div>
        <div class="fan-mark" style="top: {top(median)}"></div>
        <div class="fan-label" style="top: {top(high)}"><strong>{euros(high)}</strong>\
fourchette haute</div>
        <div class="fan-label main" style="top: {top(median)}"><strong>{euros(median)}</strong>\
médiane</div>
        <div class="fan-label low" style="top: {top(low)}"><strong>{euros(low)}</strong>\
fourchette basse</div>
      </div>
    </div>
    <div class="fan-ages"><span>{age} ans</span><span>{end} ans</span></div>"""


def path_chart(figures: Mapping[str, Any]) -> str:
    """Relief de la version B : scénarios médian et bas, un panneau par étape."""
    median = figures['bands']['p50']
    age, horizon = figures['age'], figures['horizon']

    def ground(name: str) -> str:
        points = _points(figures['bands'][name], PATH_HEIGHT, PATH_MAX)
        return "M" + " L".join([*points, f"{WIDTH} {PATH_HEIGHT}", f"0 {PATH_HEIGHT}"]) + " Z"

    # Mâts en escalier, pour que les panneaux ne se recouvrent pas sur téléphone.
    stages = (
        ('older_studies_age', 'cap', "Études de l’aîné", 240),
        ('sabbatical_age', 'bag', "Année sabbatique", 176),
        ('younger_studies_age', 'cap', "Études du cadet", 102),
        ('second_home_age', 'house', "Résidence secondaire", 58),
        ('retirement_age', 'sun', "Retraite", 14),
    )
    signs = []
    for key, symbol, label, pole in stages:
        year = figures[key] - age
        last = year == horizon
        left = "" if last else f"left: {year / horizon * 100:.2f}%; "
        signs.append(
            f'<div class="sign{" last" if last else ""}" style="{left}'
            f'bottom: {median[year] / PATH_MAX * 100:.2f}%; --pole: {pole}px">'
            f'<p>{icon(symbol)}<span><strong>{figures[key]} ans</strong>{label}</span></p></div>'
        )
    return f"""<div class="path">
    <svg role="img" aria-label="Relief de l’épargne du couple, de {age} à \
{figures['retirement_age']} ans" viewBox="0 0 {WIDTH} {PATH_HEIGHT}" preserveAspectRatio="none">
      <path class="middle" d="{ground('p50')}"/>
      <path class="bottom" d="{ground('p5')}"/>
    </svg>
    {"".join(signs)}
  </div>"""


def page_values(figures: Mapping[str, Any]) -> dict[str, str]:
    """Ce que chaque ``{{nom}}`` des modèles affiche."""
    waterfall = figures['waterfall']
    charges = waterfall['fees'] + waterfall['income_tax'] + waterfall['exit_tax']
    values = {name: str(figures[name]) for name in (
        'age', 'retirement_age', 'horizon', 'end_year', 'older_studies_age', 'sabbatical_age',
        'younger_studies_age', 'second_home_age', 'studies_years')}
    values |= {name: euros(figures[name]) for name in ('low', 'median', 'high', 'savings')}
    values |= {name: euros(amount) for name, amount in waterfall.items()}
    values |= {f'icon_{name}': icon(name) for name in ICONS}
    return values | {
        'num_scenarios': f"{figures['num_scenarios']:,}".replace(",", NO_BREAK),
        'income': euros(figures['income'], step=100),
        'studies_cost': euros(figures['studies_cost']),
        'last_studies_age': str(figures['younger_studies_age'] + figures['studies_years'] - 1),
        'charges': euros(charges),
        'charges_share': f"{charges / waterfall['market_gains'] * 100:.1f}",
        'fan_chart': fan_chart(figures),
        'path_chart': path_chart(figures),
    }


def success_chart(figures: Mapping[str, Any]) -> str:
    """Part des scénarios où le capital tient, selon l'âge d'arrêt ; la réponse est marquée."""
    success, age = figures['success'], figures['age']
    points = _points(success, FAN_HEIGHT, 1.0)
    level = f"{FAN_HEIGHT * (1 - figures['level']):.1f}"
    year = figures['reached'] - age
    left = f"{year / (len(success) - 1) * 100:.2f}%"
    line = "M" + " L".join(points)
    return f"""<div class="curve"><div class="plot">
      <svg role="img" aria-label="Part des scénarios où le capital tient, pour un arrêt entre \
{age} et {figures['retirement_age']} ans" viewBox="0 0 {WIDTH} {FAN_HEIGHT}" \
preserveAspectRatio="none">
        <path class="under" d="{line} L{WIDTH} {FAN_HEIGHT} L0 {FAN_HEIGHT} Z"/>
        <path class="level" d="M0 {level} H{WIDTH}"/>
        <path class="line" d="{line}"/>
      </svg>
      <div class="mark" style="left: {left}; top: {(1 - success[year]) * 100:.2f}%"></div>
      <div class="answer" style="left: {left}; top: 13%"><strong>{figures['reached']} ans</strong>\
le capital tient 19 fois sur 20</div>
    </div></div>
    <div class="curve-ages"><span>arrêt à {age} ans</span>\
<span>arrêt à {figures['retirement_age']} ans</span></div>"""


def independence_values(figures: Mapping[str, Any]) -> dict[str, str]:
    """Ce que chaque ``{{nom}}`` de la page Indépendance financière affiche."""
    missing = [k for k in ('less_always', 'multiple') if figures[k] is None]
    if missing:
        raise ValueError(f"Exemple sans {', '.join(missing)} : la page promet ces chiffres. "
                         "Revoyez web_ui/data/saisie-independance.json.")
    values = {name: str(figures[name]) for name in ('age', 'end_age', 'reached', 'earlier')}
    values |= {name: euros(figures[name], step=100) for name in ('income', 'spending', 'savings')}
    return values | {
        'num_scenarios': f"{figures['num_scenarios']:,}".replace(",", NO_BREAK),
        'less_always': euros(figures['less_always'], step=10),
        'multiple': f"{figures['multiple']:.0f}",
        'success_chart': success_chart(figures),
    }


def _steps(values: Sequence[float], top: float) -> Callable[[int, int], str]:
    """Tracé en marches, une par année : ``steps(début, fin)`` en rend une partie."""
    if max(values) > top:
        raise ValueError(f"Une valeur de {max(values):.1f} dépasse le haut du dessin ({top}) : "
                         "relevez YEARLY_MAX ou TONNES_MAX dans landing/build.py.")
    last = len(values)
    tops = [FAN_HEIGHT * (1 - value / top) for value in values]
    return lambda start, end: " L".join(
        f"{k / last * WIDTH:.1f} {tops[k]:.1f} L{(k + 1) / last * WIDTH:.1f} {tops[k]:.1f}"
        for k in range(start, end))


def yearly_chart(figures: Mapping[str, Any]) -> str:
    """Épargne dégagée chaque année, en marches ; le divorce et les deux niveaux sont marqués."""
    yearly, age, year = figures['yearly_savings'], figures['age'], figures['divorce_year']
    if min(yearly) < 0:
        raise ValueError("L'exemple puise dans ses placements certaines années, ce que ce dessin "
                         "ne montre pas : revoyez saisie-separation.json.")
    last = len(yearly)
    steps = _steps(yearly, YEARLY_MAX)

    split = f"{year / last * WIDTH:.1f}"
    left = f"{year / last * 100:.2f}%"
    return f"""<div class="curve"><div class="plot">
      <svg role="img" aria-label="Épargne de chaque année, de {age} à \
{figures['retirement_age']} ans, avant et après le divorce" viewBox="0 0 {WIDTH} {FAN_HEIGHT}" \
preserveAspectRatio="none">
        <path class="couple" d="M0 {FAN_HEIGHT} L{steps(0, year)} L{split} {FAN_HEIGHT} Z"/>
        <path class="under" d="M{split} {FAN_HEIGHT} L{steps(year, last)} L{WIDTH} {FAN_HEIGHT} Z"/>
        <path class="line" d="M{steps(0, last)}"/>
        <path class="level" d="M{split} 0 V{FAN_HEIGHT}"/>
      </svg>
      <div class="answer" style="left: {left}; top: 8%"><strong>{euros(figures['before'], 100)} \
par an</strong>épargnés à deux, un an avant le divorce</div>
      <div class="answer" style="left: {left}; top: 40%"><strong>{euros(figures['after'], 100)} \
par an</strong>épargnés seul, un an après</div>
    </div></div>
    <div class="curve-ages"><span>{age} ans</span>\
<span>{figures['retirement_age']} ans</span></div>"""


def separation_values(figures: Mapping[str, Any]) -> dict[str, str]:
    """Ce que chaque ``{{nom}}`` de la page Séparation affiche."""
    return {
        'age': str(figures['age']), 'retirement_age': str(figures['retirement_age']),
        'divorce_age': str(figures['age'] + figures['divorce_year']),
        'num_scenarios': f"{figures['num_scenarios']:,}".replace(",", NO_BREAK),
        **{name: euros(figures[name], step=100) for name in (
            'income', 'own_income', 'before', 'after')},
        **{name: euros(figures[name]) for name in ('savings', 'home_share', 'low', 'median',
                                                   'high')},
        'yearly_chart': yearly_chart(figures),
    }


def decimal(value: float) -> str:
    """Nombre à une décimale, à la française : « 7,5 »."""
    return f"{value:.1f}".replace(".", ",")


def carbon_chart(figures: Mapping[str, Any]) -> str:
    """Émissions par personne, en marches, avec le niveau d'aujourd'hui en pointillés."""
    path = figures['with_projects']
    last = len(path)
    steps = _steps(path, TONNES_MAX)
    today = f"{FAN_HEIGHT * (1 - figures['today'] / TONNES_MAX):.1f}"
    first, end = figures['first_year'], figures['last_year']
    return f"""<div class="curve"><div class="plot">
      <svg role="img" aria-label="Émissions par personne avec les projets, de {first} à {end}" \
viewBox="0 0 {WIDTH} {FAN_HEIGHT}" preserveAspectRatio="none">
        <path class="under" d="M0 {FAN_HEIGHT} L{steps(0, last)} L{WIDTH} {FAN_HEIGHT} Z"/>
        <path class="level" d="M0 {today} H{WIDTH}"/>
        <path class="line" d="M{steps(0, last)}"/>
      </svg>
      <div class="answer" style="left: 42%; top: 4%"><strong>{decimal(figures['today'])} t \
aujourd’hui</strong>de CO₂ par personne et par an, en pointillés</div>
      <div class="answer" style="left: 42%; top: 64%"><strong>{decimal(figures['last'])} t \
ensuite</strong>une fois les trois projets passés</div>
    </div></div>
    <div class="curve-ages"><span>{first}</span><span>{end}</span></div>"""


def green_values(figures: Mapping[str, Any]) -> dict[str, str]:
    """Ce que chaque ``{{nom}}`` de la page Green CO₂ affiche."""
    return {
        **{name: str(figures[name]) for name in ('residents', 'last_year')},
        **{name: decimal(figures[name]) for name in (
            'today', 'last', 'reference_low', 'reference_high', 'pump_yearly', 'car_yearly')},
        **{name: f"{figures[name]:.0f}" for name in (
            'car_manufacturing', 'car_years', 'trip', 'trip_years')},
        'pump_cost_per_tonne': euros(figures['pump_cost_per_tonne'], step=1),
        'carbon_chart': carbon_chart(figures),
    }


def fill(template: str, values: Mapping[str, str]) -> str:
    """Remplacer chaque ``{{nom}}`` ; un nom inconnu est une erreur, jamais un blanc."""
    def replace(match: re.Match[str]) -> str:
        if match[1] not in values:
            raise ValueError(f"« {match[0]} » : valeur inconnue. Ajoutez-la à page_values "
                             "(landing/build.py) ou corrigez le modèle.")
        return values[match[1]]
    return re.sub(r"\{\{(\w+)\}\}", replace, template)


def build(output: Path = OUTPUT, *, site: str = "financyou", site_url: str = "",
          legal_url: str = "", privacy_url: str = "") -> Path:
    """
    Écrire le site dans ``output`` : FinancYou et son tirage entre trois versions, ou
    la page unique d'un site spécialisé (``site``).

    Avec ``site_url``, l'adresse publique du site, la réception des inscriptions
    (``server/collecte.php``) est jointe et le formulaire ouvert.

    Sans elle, les pages sont un aperçu : elles demandent aux moteurs de
    recherche de les ignorer, n'envoient rien, et le formulaire dit que les
    inscriptions sont fermées.

    Raises:
        ValueError: ``site_url`` sans HTTPS ou avec un chemin, ou sans mentions
            légales ni confidentialité, car le site recevra des adresses e-mail.
    """
    if site not in SITES:
        raise ValueError(f"Site « {site} » sans page d'accueil : choisissez parmi "
                         f"{', '.join(SITES)}.")
    if site_url and not re.fullmatch(r"https://[^/\s]+", site_url):
        raise ValueError(f"Adresse du site « {site_url} » : utilisez la forme "
                         "https://exemple.fr, sans barre finale.")
    if site_url and not (legal_url and privacy_url):
        raise ValueError("Des adresses e-mail seront collectées : donnez aussi --legal-url "
                         "(mentions légales) et --privacy-url (confidentialité).")
    source, read_values = {
        'financyou': (FIGURES, page_values),
        'independance': (INDEPENDENCE_FIGURES, independence_values),
        'separation': (SEPARATION_FIGURES, separation_values),
        'green': (GREEN_FIGURES, green_values),
    }[site]
    values = read_values(json.loads(source.read_text(encoding='utf-8')))
    links = [(url, label) for url, label in ((legal_url, "Mentions légales"),
                                            (privacy_url, "Confidentialité")) if url]
    values |= {
        'endpoint': f"{html.escape(site_url)}/collecte.php" if site_url else "",
        'title': HEADS[site][0], 'description': HEADS[site][1],
        'count': ' data-count="always"' if site in SINGLE_PAGES else "",
        'robots': "" if site_url else '<meta name="robots" content="noindex">',
        'legal_links': '<nav aria-label="Informations légales">' + "".join(
            f'<a href="{html.escape(url)}">{label}</a>' for url, label in links
        ) + '</nav>' if links else "",
    }

    def template(name: str) -> str:
        return (ROOT / "templates" / f"{name}.html").read_text(encoding='utf-8')

    # Dossier refait à neuf : un aperçu ne garde pas le collecte.php d'avant.
    if output.exists() and any(output.iterdir()):
        if not (output / "ab.js").is_file():
            raise ValueError(f"{output} contient autre chose que la page d'accueil : "
                             "choisissez un dossier vide avec --output.")
        shutil.rmtree(output)
    shutil.copytree(ROOT / "static", output, dirs_exist_ok=True)
    if site_url:
        shutil.copy(ROOT / "server" / "collecte.php", output)
        shutil.copy(ROOT / "server" / "ovhconfig", output / ".ovhconfig")

    def write_page(model: str, variant: str, name: str) -> None:
        content = no_break(fill(template(model), values))
        page = fill(template("layout"), values | {'variant': variant, 'content': content})
        (output / f"{name}.html").write_text(page, encoding='utf-8')

    if site in SINGLE_PAGES:
        write_page(site, SINGLE_PAGES[site], "index")
    else:
        for variant in VARIANTS:
            write_page(variant, variant, variant)
    for name in ("confirmation",) if site in SINGLE_PAGES else ("index", "confirmation"):
        (output / f"{name}.html").write_text(fill(template(name), values), encoding='utf-8')
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description="Construire la page d'accueil publique.")
    parser.add_argument("--site", choices=SITES, default="financyou")
    parser.add_argument("--output", type=Path, help="outputs/landing, suivi du nom d'un site "
                                                    "spécialisé, par défaut")
    parser.add_argument("--site-url", default="", help="adresse publique du site, qui ouvre les "
                                                       "inscriptions ; vide : aperçu")
    parser.add_argument("--legal-url", default="", help="page des mentions légales")
    parser.add_argument("--privacy-url", default="", help="page de confidentialité")
    options = parser.parse_args()
    output = options.output or (OUTPUT if options.site == "financyou"
                                else OUTPUT.with_name(f"landing-{options.site}"))
    print(build(output, site=options.site, site_url=options.site_url, legal_url=options.legal_url,
                privacy_url=options.privacy_url))


if __name__ == "__main__":
    main()
