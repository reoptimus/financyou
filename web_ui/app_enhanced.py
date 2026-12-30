"""
FinancYou : interface Streamlit.

Elle rassemble la saisie de l'utilisateur (profil, versements, épargne
existante) et affiche le résultat de ``web_ui.pipeline.run_projection``. Aucun
champ n'a de valeur par défaut : ce qui n'est pas saisi n'est pas supposé.
"""

import copy
import json
import sys
import textwrap
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components
from plotly.colors import sample_colorscale

sys.path.insert(0, str(Path(__file__).parent.parent))

from investment_calculator.macro_scenarios import load_macro_scenarios
from investment_calculator.modules.family_view import FamilyView
from investment_calculator.modules.heir_returns import KNOWN_GAPS as HEIR_RETURNS_GAPS
from investment_calculator.modules.longevity import (
    COUPLE_GAP,
    RANDOM_COUPLE_GAP,
    RANDOM_GAPS,
    SUGGESTED_SURVIVAL_PROBABILITY,
    death_age_outlook,
    prudence_age,
    suggested_death_age,
)
from investment_calculator.modules.longevity import KNOWN_GAPS as LONGEVITY_GAPS
from investment_calculator.modules.net_returns import net_return_moments
from investment_calculator.modules.placement_optimizer import (
    OptimizationError,
    efficient_frontier,
    optimize_horizon,
    optimize_horizon_resampled,
)
from investment_calculator.modules.purchasing_power import real_values
from investment_calculator.placement_catalog import (
    list_placement_catalogs,
    load_placement_catalog,
)
from web_ui import assistant_page, carbon_page, independence_page, savings_carbon
from web_ui.access import require_password
from web_ui.carbon_view import carbon_project, factors_for
from web_ui.divorce_page import display_divorce, page_separation, render_divorce
from web_ui.example_story import example_story
from web_ui.pipeline import (
    FAMILY_SCENARIO_YEARS,
    FUNDING_LEVELS,
    MAX_PROJECTION_AGE,
    MIN_AGE,
    RESAMPLING_BATCH_SIZE,
    build_home,
    build_profile_config,
    build_projects,
    build_property,
    check_view,
    dependent_years_from_ages,
    family_flows,
    future_children,
    resampling_batches,
    run_projection,
    shared_view,
    sharing_form,
    tranche_label,
    work_changes_by_earner,
)
from web_ui.project_templates import FIELD_KINDS, TEMPLATES, project_row
from web_ui.projection_view import (
    DEFAULT_UNIT,
    UNITS,
    describe_example,
    family_inflow_text,
    family_view_summary,
    headline,
    heirs_optimization_gain,
    in_unit,
    real_values_table,
    transmission_summary,
    unit_explanation,
)
from web_ui.report_pdf import projection_pdf
from web_ui.risk_view import (
    RISK_AVERSION_STEPS,
    aversion_source_text,
    current_question,
    equity_share_text,
    question_text,
    retirement_profile_labels,
    risk_aversion,
)
from web_ui.saved_inputs import SAVED_KEYS, dump_inputs, load_inputs
from web_ui.share_codes import (
    DURATIONS,
    CodeError,
    StorageError,
    load_settings,
    normalize_code,
    open_vault,
    session_limiter,
)
from web_ui.sites import DEFAULT_SITE, FIRST_PAGES, hidden_inputs, main_url, site_for, site_pages
from web_ui.theme import (
    BAND_COLORS,
    LINE_STRONG,
    MUTED,
    NEGATIVE,
    PAGE_STYLE,
    PLACEMENT_COLORS,
    PLOTLY_CONFIG,
    POSITIVE,
    PRIMARY,
    PRIMARY_DARK,
    SCENARIO_BAND_COLORS,
    TIMELINE_LINE,
    TRANCHE_SCALE,
    apply_theme,
    brand_html,
    fr_amount,
    fr_euros,
    fr_percent,
    icon_badge,
    page_header,
)

# Le site se reconnaît à son adresse (ADR 0014). Ce script est relu à chaque
# visite : ses constantes valent pour la session en cours, pas pour les autres.
SITE = site_for(st.context.headers.get("Host"))

st.set_page_config(
    page_title=SITE['browser_title'],
    page_icon=":material/account_balance:",
    layout="wide",
    initial_sidebar_state="auto",
)

PAGES = site_pages(SITE)
# L'assistant de saisie, derrière FINANCYOU_ASSISTANT=1, juste après l'accueil.
if assistant_page.enabled():
    PAGES = {"Accueil": "Home", "Assistant": "Assistant",
             **{k: v for k, v in PAGES.items() if v != "Home"}}
# Un site peut faire commencer la Projection par son sujet : le divorce ou le carbone.
FIRST = (SITE['result'] or {}).get('first')
DIVORCE_FIRST, CARBON_FIRST = FIRST == 'divorce', FIRST == 'carbon'
# Étapes qui ne sont pas nécessaires au calcul : la navigation les signale.
OPTIONAL_PAGES = ({'Holdings', 'Carbon', 'Projects', 'Rentals'} & set(PAGES.values())
                  - {FIRST_PAGES.get(FIRST)})

# Montants en euros saisis sans décimales : « 50000 » plutôt que « 50000.00 ».
EURO_FORMAT = "%.0f"

# Réglages du panneau qui changent le résultat, au même titre que la saisie.
# L'aversion au risque fait partie de la saisie (page Profil, ADR 0006).
CALC_SETTINGS = ('catalog_id', 'num_scenarios')

# Saisie d'exemple : une personne fictive, pour voir un résultat sans rien saisir.
EXAMPLE_INPUTS = Path(__file__).parent / "data" / "saisie-exemple.json"
# Second exemple : un foyer à contraintes multiples (études, année sabbatique,
# résidence secondaire à crédit), expliqué à l'écran par web_ui.example_story.
COMPLEX_EXAMPLE_INPUTS = Path(__file__).parent / "data" / "saisie-foyer-complexe.json"
# Exemple du site Indépendance : un couple qui épargne déjà, avec ses pensions.
INDEPENDENCE_EXAMPLE_INPUTS = Path(__file__).parent / "data" / "saisie-independance.json"
# Exemple du site Séparation : un couple propriétaire, deux enfants, un divorce proche.
SEPARATION_EXAMPLE_INPUTS = Path(__file__).parent / "data" / "saisie-separation.json"
# Exemple du site Green CO₂ : une famille, trois projets dont le carbone est renseigné.
GREEN_EXAMPLE_INPUTS = Path(__file__).parent / "data" / "saisie-green.json"
EXAMPLES = {'simple': EXAMPLE_INPUTS, 'complex': COMPLEX_EXAMPLE_INPUTS,
            'independence': INDEPENDENCE_EXAMPLE_INPUTS, 'separation': SEPARATION_EXAMPLE_INPUTS,
            'green': GREEN_EXAMPLE_INPUTS}

LANDLORD_STATUSES = {None: "Aucun", 'intermediate': "Loyer intermédiaire",
                     'social': "Loyer social", 'very_social': "Loyer très social"}
HOUSING_TYPES = {'new': "Neuf", 'renovated_old': "Ancien rénové (travaux ≥ 30 %)"}


def init_session_state():
    """Initialiser l'état de session."""
    defaults = {
        'form': None, 'holdings': [], 'projects': [], 'available_savings': None,
        'budget': None, 'loans': [], 'properties': [], 'work_changes': [],
        'rental_regime': 'micro_foncier', 'results': None, 'page': 'Home',
        'example': False, 'editing': None, 'risk': None, 'carbon': None, 'divorce': None,
        # Vue partagée d'un proche (ADR 0009) : hors de la saisie téléchargée,
        # car ce sont les chiffres d'une autre personne.
        'family_link': None, 'shared_view': None,
        # Codes courts créés pendant la session (ADR 0010), et ses essais manqués.
        'share_codes': [], 'code_limiter': session_limiter(),
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def render_navigation():
    """
    En-tête collé en haut de page : la marque, puis les pages en pastilles sur
    une seule ligne, qui défile horizontalement sur un écran étroit.
    """
    current = st.session_state.get('page', 'Home')
    status = step_status(st.session_state)
    with st.container(key="fy_header"):
        st.markdown(brand_html(SITE['tagline']), unsafe_allow_html=True)
        with st.container(key="fy_nav", horizontal=True):
            for label, page in PAGES.items():
                if st.button(label, key=f"nav_{page}", icon=f":material/{PAGE_STYLE[page][0]}:",
                             type="primary" if page == current else "tertiary",
                             help=step_help(page, status)):
                    st.session_state.page = page
                    st.rerun()
        # Point vert sur une étape remplie, contour pointillé sur une étape facultative.
        st.markdown(f"<style>{step_css(status)}</style>", unsafe_allow_html=True)


def step_status(state):
    """
    Étapes remplies, lues dans la saisie : le Profil et le Budget enregistrés,
    au moins un avoir, un projet ou un bien, un résultat à jour de la saisie.
    """
    results = state.get('results')
    filled = {
        'Profile': state.get('form') is not None,
        'Budget': state.get('budget') is not None,
        'Holdings': bool(state.get('holdings')),
        'Carbon': state.get('carbon') is not None,
        'Projects': bool(state.get('projects')),
        'Rentals': bool(state.get('properties')),
        'Separation': state.get('divorce') is not None,
        'Projection': results is not None and not is_stale(results),
    }
    return {page for page, done in filled.items() if done}


def step_help(page, status):
    """Texte au survol d'une pastille : ce qui la distingue, en mots."""
    if page in status:
        return "Étape remplie"
    if page in OPTIONAL_PAGES:
        return "Étape facultative"
    return None


def step_css(status):
    """Règles d'état des pastilles de navigation, une par étape concernée."""
    rules = [
        f".st-key-nav_{page} button::after {{ content: ''; width: 7px; height: 7px; "
        f"border-radius: 50%; background: {POSITIVE}; margin-left: 0.4rem; "
        "flex: 0 0 auto; }"
        for page in sorted(status)
    ]
    rules += [
        f'.st-key-nav_{page} button[kind="tertiary"] {{ border: 1px dashed {LINE_STRONG}; }}'
        for page in sorted(OPTIONAL_PAGES)
    ]
    return "\n".join(rules)


def render_next_step():
    """
    En bas de chaque page de saisie, un bouton vers l'étape suivante, dans
    l'ordre de la navigation : on peut remplir l'application d'un bout à l'autre.
    """
    order = list(PAGES.values())
    page = st.session_state.get('page', 'Home')
    if page in ('Home', 'Assistant', order[-1]):
        return
    following = order[order.index(page) + 1]
    label = next(name for name, target in PAGES.items() if target == following)
    optional = " (facultatif)" if following in OPTIONAL_PAGES else ""
    st.divider()
    if st.button(f"Étape suivante : {label}{optional}", key="next_step",
                 icon=":material/arrow_forward:"):
        st.session_state.page = following
        st.rerun()


def render_sidebar():
    """Réglages du calcul et sauvegarde de la saisie, dans le panneau latéral."""
    with st.sidebar:
        st.markdown("### Réglages du calcul")
        # Les catalogues proposés se déduisent des fichiers livrés ; chacun
        # porte le régime fiscal de son pays et de son millésime (ADR 0002).
        st.session_state.catalog_id = st.selectbox(
            "Placements et fiscalité", list_placement_catalogs(), key="catalog_select",
            format_func=catalog_label,
        )
        aversion, source = risk_aversion(st.session_state.risk)
        st.caption(
            f"Aversion au risque : {fr_amount(aversion, 1)}, "
            f"{aversion_source_text(source)} (page Profil)."
        )
        st.session_state.num_scenarios = st.slider(
            "Nombre de scénarios", 100, 2000, 1000, 100, key="scenarios_slider",
            help="Plus il y a de scénarios, plus la répartition par durée est stable, "
                 "au prix d'un calcul plus long (environ 4 s pour 1 000).",
        )
        render_saved_inputs()
        # Sur un écran étroit, amène la page en cours dans la partie visible de la
        # navigation, qui défile horizontalement.
        # Une nouvelle page s'ouvre en haut, même quand on y arrive par « Étape
        # suivante », en bas de la page précédente.
        components.html(
            "<script>const d = window.parent.document;"
            "const m = d.querySelector('[data-testid=\"stMain\"]');"
            "if (m) m.scrollTo(0, 0);"
            # Streamlit double, caché, chaque bouton qui a une aide au survol : on prend
            # celui qui occupe une place à l'écran.
            "const b = [...d.querySelectorAll('.st-key-fy_nav button[kind=\"primary\"]')]"
            ".find(x => x.offsetWidth);"
            "if (b) b.scrollIntoView({inline: 'center', block: 'nearest'});</script>"
            # Le nom de la page change le contenu, donc relance le script.
            f"<!-- {st.session_state.get('page', 'Home')} -->",
            height=0,
        )


def carbon_factors():
    """Facteurs d'émission du pays choisi, ``None`` si aucun n'est validé."""
    return factors_for(load_placement_catalog(st.session_state.catalog_id).regime.country_code)


def display_carbon_counters(horizon, factors):
    """Le compteur du foyer, puis celui de l'épargne si ses données sont validées (ADR 0017)."""
    catalog = load_placement_catalog(st.session_state.catalog_id)
    financed = savings_carbon.financed_for(catalog.regime.country_code)
    carbon_page.display_carbon(st.session_state.carbon, st.session_state.projects,
                               horizon=horizon, factors=factors,
                               savings_below=financed is not None)
    if financed is not None:
        savings_carbon.display_savings_carbon(st.session_state.holdings, catalog, financed)


def catalog_label(catalog_id):
    """« France, fiscalité 2026 » plutôt que l'identifiant du fichier « fr-2026 »."""
    regime = load_placement_catalog(catalog_id).regime
    return f"{regime.country_name}, fiscalité {regime.fiscal_year}"


def render_saved_inputs():
    """Télécharger la saisie dans un fichier, ou la recharger."""
    st.markdown("### Votre saisie")
    st.download_button(
        "Télécharger ma saisie", dump_inputs(st.session_state),
        file_name="financyou-saisie.json", mime="application/json",
        use_container_width=True,
    )
    uploaded = st.file_uploader("Recharger une saisie", type="json", key="saved_upload")
    if uploaded is not None and st.button("Remplacer ma saisie par ce fichier",
                                          use_container_width=True):
        try:
            inputs = load_inputs(uploaded.getvalue())
        except ValueError as error:
            st.error(str(error))
            return
        replace_inputs(inputs)
        st.success("Saisie rechargée.")
    st.caption("Rien n'est conservé par FinancYou : gardez ce fichier pour reprendre plus tard.")


# Réponses gardées par les questions d'une page : elles partent avec la saisie remplacée.
REPLACED_KEYS = ('home_', 'carbon_', 'divorce_', 'independence')


def replace_inputs(inputs, example=False):
    """Remplacer toute la saisie de la session ; le résultat précédent est effacé."""
    for key in [k for k in st.session_state if str(k).startswith(REPLACED_KEYS)]:
        del st.session_state[key]
    st.session_state.update(inputs)
    st.session_state.results = None
    st.session_state.editing = None
    st.session_state.example = example


def try_example(kind='simple'):
    """
    Charger une saisie d'exemple (``EXAMPLES``), la calculer et ouvrir la page de
    résultat du site. Le résultat est celui du moteur sur cette saisie, comme
    pour toute autre.
    """
    replace_inputs(load_inputs(EXAMPLES[kind].read_text(encoding='utf-8')), example=kind)
    st.session_state.page = SITE['result_page']
    if SITE['result_page'] == 'Independence':
        independence_page.calculate_example(independence_inputs())
        st.rerun()
    with st.spinner("Calcul de l'exemple en cours..."):
        st.session_state.results = run_analysis(st.session_state.form)
    st.rerun()


def page_home():
    """Présentation et étapes."""
    home = SITE['home']
    page_header(home['title'], eyebrow=home['eyebrow'], lead=home['lead'], hero=True)
    st.markdown(
        '<div class="fy-steps">' + "".join(
            f'<div class="fy-step">{icon_badge(step["page"])}'
            f'<div class="fy-step-title">{step["title"]}</div>'
            f'<div class="fy-step-text">{step["text"]}</div></div>'
            for step in home['steps']
        ) + '</div>',
        unsafe_allow_html=True,
    )
    with st.container(key="fy_start", horizontal=True):
        start = st.button("Commencer", type="primary")
        chosen = [example['id'] for example in SITE['examples'] if st.button(example['label'])]
    st.caption(home['examples_note'])
    if start:
        st.session_state.page = "Profile"
        st.rerun()
    if chosen:
        try_example(chosen[0])


def render_site_notes():
    """Sur un site spécialisé : ce qu'il ne montre pas, et le chemin vers FinancYou."""
    if SITE['id'] == DEFAULT_SITE:
        return
    hidden = hidden_inputs(SITE, st.session_state)
    if hidden:
        st.info(f"Votre saisie contient aussi {', '.join(hidden)}. Ce site ne les montre pas, "
                "mais ils restent dans le fichier que vous téléchargez.")
    url = main_url(SITE)
    if url:
        st.caption(f"Pour projeter tout votre patrimoine : téléchargez votre saisie, puis "
                   f"rechargez-la sur [FinancYou]({url}).")
    st.caption("Outil de simulation : ses résultats sont hypothétiques, ne garantissent aucun "
               "rendement et ne sont pas un conseil personnalisé.")


def explain(text):
    """Explication détaillée, repliée sous le chapeau pour garder la page courte."""
    with st.expander("En savoir plus"):
        st.markdown(text)


def longevity_hint(age):
    """
    Âge de fin suggéré (ADR 0007) : celui où il reste une chance sur quatre
    d'être en vie, table de mortalité de l'Insee 2023-2025.
    """
    if age is None:
        return ("Enregistrez votre âge : un âge de fin vous sera suggéré d'après la "
                "table de mortalité de l'Insee.")
    women, men = suggested_death_age(age, 'F'), suggested_death_age(age, 'M')
    if women is None or men is None:
        return "La table de mortalité de l'Insee s'arrête à 104 ans : aucun âge suggéré."
    odds = round(1 / SUGGESTED_SURVIVAL_PROBABILITY)
    return (f"Repère : à {age} ans, on a une chance sur {odds} d'être encore en vie à "
            f"{women} ans pour une femme, {men} ans pour un homme (Insee, mortalité "
            "2023-2025, sans les progrès à venir).")


def page_profile():
    """Saisie du profil : âge, horizon, foyer fiscal et contraintes."""
    page_header("Profil", eyebrow="Votre situation", page='Profile',
                lead="Votre âge, votre horizon et votre foyer. Rien n'est prérempli.")
    explain(
        "Vos revenus et vos dépenses se saisissent à l'étape suivante, le budget du "
        "foyer : votre épargne de chaque année en découle, avec l'évolution de vos "
        "revenus, vos loyers et vos crédits."
    )
    saved = st.session_state.form or {}

    with st.form("profile"):
        st.markdown("### Situation")
        col1, col2 = st.columns(2)
        with col1:
            age = st.number_input("Âge actuel", MIN_AGE, 100, saved.get('age'))
        with col2:
            retirement_age = st.number_input(
                "Âge de départ à la retraite", MIN_AGE, 100, saved.get('retirement_age'),
            )
        death_age = st.number_input(
            "Projeter jusqu'à (âge, facultatif)", MIN_AGE + 1, MAX_PROJECTION_AGE,
            saved.get('death_age'),
            help="Vide : la projection s'arrête à la retraite. Rempli : elle continue "
                 "jusqu'à cet âge, la retraite financée par vos pensions puis par votre "
                 "capital ; ce qui reste à cet âge est ce que vous transmettez.",
        )
        st.caption(longevity_hint(saved.get('age')))
        random_death = st.checkbox(
            "Mode expert : âge de décès tiré au hasard dans chaque scénario",
            bool(saved.get('death_age_random')),
            help="Le plan finance vos dépenses jusqu'à l'âge qu'on n'atteint qu'une fois "
                 "sur 10 (table de l'Insee) ; le champ ci-dessus est alors ignoré. Dans "
                 "chaque scénario, vos enfants reçoivent le patrimoine de l'année du décès "
                 "tiré.",
        )
        couple = st.checkbox(
            "Imposition en couple (abattement de l'assurance-vie doublé)",
            saved.get('couple', False),
        )

        st.markdown("### Contraintes (facultatives)")
        col1, col2 = st.columns(2)
        with col1:
            cap_equity = st.checkbox(
                "Plafonner la part en actions", saved.get('max_equity') is not None
            )
            max_equity = st.slider(
                "Part maximale en actions (%)", 0, 100,
                round(100 * (saved.get('max_equity') or 1.0)), 5,
            )
        with col2:
            floor_bond = st.checkbox(
                "Imposer une part minimale d'obligations", saved.get('min_bond') is not None
            )
            min_bond = st.slider(
                "Part minimale en obligations (%)", 0, 100,
                round(100 * (saved.get('min_bond') or 0.0)), 5,
            )
        st.caption(
            "Le fonds en euros compte pour sa part d'actions et d'obligations ; "
            "le Livret A ne compte ni comme action ni comme obligation."
        )
        submitted = st.form_submit_button("Enregistrer", type="primary")

    if submitted:
        required = {"âge actuel": age, "âge de départ à la retraite": retirement_age}
        missing = [name for name, value in required.items() if value is None]
        if random_death and not missing:
            # Âge de prudence (choix de seb du 2026-12-13) : atteint une fois sur 10.
            death_age = prudence_age(int(age), couple=couple)
        if random_death and not missing and death_age is None:
            st.error("La table de mortalité de l'Insee s'arrête avant l'âge de prudence : "
                     "décochez l'âge tiré au hasard et saisissez un âge de fin.")
        elif missing:
            st.error(f"À renseigner avant d'enregistrer : {', '.join(missing)}.")
        elif death_age is not None and death_age <= retirement_age:
            st.error(f"Projeter jusqu'à {death_age} ans, avec une retraite à "
                     f"{retirement_age} ans : saisissez un âge postérieur à la retraite, "
                     "ou laissez le champ vide.")
        else:
            st.session_state.form = {
                'age': age,
                'retirement_age': retirement_age,
                'death_age': death_age,
                'death_age_random': random_death,
                'couple': couple,
                'max_equity': max_equity / 100 if cap_equity else None,
                'min_bond': min_bond / 100 if floor_bond else None,
            }
            st.session_state.example = False
            st.success("Profil enregistré. Étape suivante : le budget du foyer.")
    render_risk_section()


def render_risk_section():
    """
    Rapport au risque (ADR 0006) : questions de loteries sur le revenu en mode
    simple, curseur en mode expert, profil de gestion pilotée pour la retraite.
    Chaque réponse est enregistrée aussitôt, hors du formulaire du profil.
    """
    risk = dict(st.session_state.risk or {})
    answers = list(risk.get('answers') or [])
    st.markdown("### Votre rapport au risque")
    explain(
        "Trois questions au plus, tirées d'une enquête sur les ménages (Barsky et "
        "al., 1997). Il n'y a pas de bonne réponse : elles mesurent combien vous "
        "acceptez de risque pour un gain possible."
    )
    expert = st.toggle("Régler l'aversion moi-même (mode expert)",
                       risk.get('manual') is not None, key="risk_expert")
    if expert:
        current = risk.get('manual') or risk_aversion(risk)[0]
        steps = RISK_AVERSION_STEPS
        risk['manual'] = st.select_slider(
            "Aversion au risque", steps, min(steps, key=lambda v: abs(v - current)),
            key="risk_manual", format_func=lambda value: fr_amount(value, 1),
            help="Plus la valeur est élevée, plus la répartition limite les écarts entre "
                 "scénarios, au prix d'un rendement attendu plus faible.",
        )
    else:
        risk['manual'] = None
        for k, accepts in enumerate(answers):
            answer = 'Oui' if accepts else 'Non'
            st.markdown(f"{question_text(_cut_after(answers[:k]))} **{answer}**")
        cut = current_question(answers)
        if cut is not None:
            st.markdown(question_text(cut))
            col1, col2 = st.columns(2)
            if col1.button("Oui, je le prends", key=f"risk_yes_{len(answers)}",
                           use_container_width=True):
                answers.append(True)
            if col2.button("Non", key=f"risk_no_{len(answers)}", use_container_width=True):
                answers.append(False)
        if answers and st.button("Recommencer les questions", key="risk_restart",
                                 type="tertiary"):
            answers = []
    risk['answers'] = answers
    aversion, source = risk_aversion(risk)
    st.markdown(
        f"**Aversion au risque : {fr_amount(aversion, 1)}**, {aversion_source_text(source)}."
    )
    st.caption(equity_share_text(aversion))

    labels = retirement_profile_labels()
    risk['retirement_profile'] = st.radio(
        "Prudence de l'épargne retraite à l'approche de la retraite", list(labels),
        list(labels).index(risk.get('retirement_profile')), format_func=labels.get,
        key="risk_profile",
        help="Les profils de la gestion pilotée du plan d'épargne retraite (arrêté du "
             "7 août 2019) : une part minimale de placements peu risqués (fonds en euros, "
             "Livret A, obligations) d'autant plus grande que l'argent sert tôt.",
    )
    # Rien de choisi : la saisie reste vide, comme avant cette rubrique.
    chosen = risk if risk['answers'] or risk['manual'] is not None or risk[
        'retirement_profile'] else None
    if chosen != st.session_state.risk:
        st.session_state.risk = chosen
        st.rerun()


def _cut_after(answers):
    """Réduction de la question posée après ``answers`` (le questionnaire n'est pas fini)."""
    cut = current_question(answers)
    if cut is None:
        raise ValueError(f"Réponses {answers} : le questionnaire est déjà fini.")
    return cut


def page_holdings():
    """Saisie de l'épargne existante, laissée dans ses placements."""
    page_header(
        "Épargne existante", eyebrow="Votre patrimoine", page='Holdings',
        lead="Vos placements actuels, laissés en place.",
    )
    explain(
        "Ce que vous détenez déjà reste dans son placement : il n'est pas réalloué, "
        "s'ajoute au patrimoine projeté, donne son ancienneté à son enveloppe et "
        "s'impute sur les plafonds de versement."
    )
    catalog = load_placement_catalog(st.session_state.catalog_id)
    labels = {pid: catalog.placement(pid)['label'] for pid in catalog.placement_ids}

    holdings = st.session_state.holdings
    if holdings:
        render_cards(
            'holdings', holdings, lambda h: labels.get(h['placement'], h['placement']),
            lambda h: _join([f"Valeur {fr_euros(h['value'])}",
                             f"versements {fr_euros(h['contributions'])}",
                             f"{fr_amount(h['years_held'], 0)} an(s) d'ancienneté"]),
        )
    else:
        st.info("Aucune épargne existante saisie.")

    edited = editing('holdings', holdings) or {}
    edit_banner('holdings', holdings,
                lambda h: labels.get(h['placement'], h['placement']))
    with st.form("add_holding"):
        st.markdown("### Modifier l'avoir" if edited else "### Ajouter un avoir")
        placement = st.selectbox(
            "Placement", catalog.placement_ids, format_func=lambda p: labels[p],
            index=(catalog.placement_ids.index(edited['placement'])
                   if edited.get('placement') in catalog.placement_ids else 0),
            key=edit_key("holding_placement"),
        )
        value = st.number_input("Valeur actuelle (€)", 0.0, None, edited.get('value'),
                                1000.0, format=EURO_FORMAT, key=edit_key("holding_value"))
        contributions = st.number_input(
            "Versements cumulés (€)", 0.0, None, edited.get('contributions'), 1000.0,
            format=EURO_FORMAT, key=edit_key("holding_contributions"),
        )
        years_held = st.number_input(
            "Ancienneté de l'enveloppe (années)", 0.0, 100.0, edited.get('years_held'), 1.0,
            key=edit_key("holding_years"),
        )
        if st.form_submit_button("Enregistrer" if edited else "Ajouter", type="primary"):
            if None in (value, contributions, years_held):
                st.error("Renseignez la valeur, les versements et l'ancienneté.")
            else:
                save_item('holdings', holdings, {
                    'placement': placement, 'value': value,
                    'contributions': contributions, 'years_held': years_held,
                })


def page_projects():
    """Saisie des projets du foyer, au format du R : début, versements, durée, revente."""
    page_header(
        "Projets", eyebrow="Facultatif", page='Projects',
        lead="Vos grandes dépenses à venir, chacune financée à son horizon.",
    )
    explain(
        "Un projet est une dépense datée : un versement initial l'année de début, "
        "puis un versement chaque année pendant la durée, et une éventuelle revente "
        "en fin de projet, qui s'ajoute au dernier versement. L'argent d'un projet "
        "proche est placé à court terme, l'épargne de long terme à long terme."
    )
    projects = st.session_state.projects
    if projects:
        render_cards('projects', projects, lambda p: p['name'], project_summary)
    else:
        st.info("Aucun projet saisi : la projection place tout jusqu'à la retraite.")

    available = st.number_input(
        "Épargne déjà disponible pour financer ces projets (€)", 0.0, None,
        st.session_state.available_savings, 1000.0,
        help="Distincte de l'épargne existante, qui reste dans ses placements.", format=EURO_FORMAT,
    )
    if available != st.session_state.available_savings:
        st.session_state.available_savings = available

    render_work_changes()
    # Le divorce se saisit ici, sauf sur un site qui lui donne sa page. Il se lit sur la
    # Projection : sans elle, on ne montre que celui déjà saisi, pour pouvoir le retirer,
    # car la page Indépendance le refuse.
    if 'Separation' not in PAGES.values() and (
            'Projection' in PAGES.values() or st.session_state.divorce):
        render_divorce(st.session_state, when)

    edited = editing('projects', projects)
    template_id, answers = project_answers(edited) if edited else (None, {})
    st.markdown("### Modifier le projet" if edited else "### Ajouter un projet")
    edit_banner('projects', projects, lambda p: p['name'])
    template_ids = list(TEMPLATES)
    template_id = st.selectbox(
        "Type de projet", template_ids, format_func=lambda t: TEMPLATES[t].label,
        index=template_ids.index(template_id) if template_id else 0,
        key=edit_key("project_template"),
    )
    template = TEMPLATES[template_id]
    st.caption(template.description)
    st.caption("Pour un bien acheté pour être loué, utilisez la page Locatif.")
    # Sans la page Énergie, un projet n'a pas de situation de départ à
    # laquelle comparer son carbone : ses questions n'apparaissent pas.
    factors, household = carbon_factors(), st.session_state.carbon
    saved_carbon = (edited or {}).get('carbon')
    carbon_kind = None
    if factors is not None and household is not None:
        carbon_kind = carbon_page.carbon_kind(
            template_id, saved_carbon, edit_key(f"project_carbon_kind_{template_id}"))
    years_hint()
    with st.form("add_project"):
        name = st.text_input("Nom du projet", edited['name'] if edited else "",
                             key=edit_key("project_name"))
        values = {}
        columns = st.columns(2)
        first_column = (len(template.fields) + 1) // 2
        for k, field in enumerate(template.fields):
            low, high, step, whole = FIELD_KINDS[field.kind]
            default = answers.get(field.key)
            if default is not None and whole:
                default = int(default)
            with columns[0 if k < first_column else 1]:
                values[field.key] = st.number_input(
                    field.label,
                    int(low) if whole else low,
                    None if high is None else (int(high) if whole else high),
                    default, int(step) if whole else step,
                    key=edit_key(f"project_{template_id}_{field.key}"),
                    format=EURO_FORMAT if field.kind == 'amount' else None,
                )
        project_carbon, carbon_missing = None, []
        if carbon_kind is not None:
            project_carbon, carbon_missing = carbon_page.carbon_questions(
                carbon_kind, saved_carbon, household, factors, edit_key)
        elif household is None:
            project_carbon = saved_carbon  # rien n'est demandé : la réponse est gardée
        priorities = [None, *FUNDING_LEVELS]
        priority = st.selectbox(
            "Enjeu du projet", priorities,
            priorities.index(edited.get('funding_priority') if edited
                             else template.suggested_priority),
            format_func=funding_level_label,
            key=edit_key(f"project_priority_{template_id}"),
            help="Plus l'enjeu est grand, plus l'argent mis de côté pour ce projet est "
                 "placé prudemment, juste assez pour le payer dans la part de scénarios "
                 "indiquée.",
        )
        submit = "Enregistrer le projet" if edited else "Ajouter le projet"
        if st.form_submit_button(submit, type="primary"):
            try:
                row = {**project_row(template_id, name, values), 'funding_priority': priority}
                build_projects([row])
                if carbon_missing:
                    raise ValueError("À renseigner pour le budget carbone (0 si sans objet) : "
                                     f"{', '.join(carbon_missing)}.")
                if project_carbon is not None:
                    row['carbon'] = project_carbon
                    if household is not None:
                        carbon_project(row, household)
            except ValueError as error:
                st.error(str(error))
                return
            # Le modèle et les réponses servent à rouvrir le projet pour le modifier.
            save_item('projects', projects,
                      {**row, 'template': template_id, 'answers': values})


def funding_level_label(priority):
    """« Indispensable : financé dans 95 % des scénarios » ; « Aucune exigence »."""
    if priority is None:
        return "Aucune exigence"
    label, probability = FUNDING_LEVELS[priority]
    return f"{label} : financé dans {fr_percent(probability, 0)} des scénarios"


def project_answers(row):
    """
    Modèle et réponses d'un projet saisi, pour rouvrir son formulaire. Un projet
    enregistré sans eux (fichier plus ancien) s'ouvre en projet libre, avec ses
    versements.
    """
    if row.get('template') in TEMPLATES and isinstance(row.get('answers'), dict):
        return row['template'], row['answers']
    if row['annual_payment'] < 0 and not row['resale']:
        # Une recette annuelle : le projet libre n'accepte pas de versement négatif.
        return 'income_investment', {
            'start': row['start_year'], 'cost': row['initial_payment'],
            'income': -row['annual_payment'], 'years': row['duration_years'],
        }
    return 'custom', {
        'start': row['start_year'], 'initial': row['initial_payment'],
        'annual': row['annual_payment'], 'years': row['duration_years'],
        'resale': row['resale'],
    }


def project_summary(row):
    """Un projet en une ligne : date, versements, revente."""
    annual = row['annual_payment']
    years = row['duration_years']
    if annual > 0 and years:
        yearly = f"{fr_euros(annual)} par an pendant {years} an(s)"
    elif annual < 0 and years:
        yearly = f"recette de {fr_euros(-annual)} par an pendant {years} an(s)"
    else:
        yearly = None
    return _join([
        f"Début {when(row['start_year'])}",
        f"versement initial {fr_euros(row['initial_payment'])}"
        if row['initial_payment'] else None,
        yearly,
        f"revente {fr_euros(row['resale'])}" if row['resale'] else None,
        funding_level_label(row['funding_priority']).lower()
        if row.get('funding_priority') else None,
        carbon_page.carbon_summary(row),
    ])


def render_work_changes():
    """Temps partiels et congés : ils réduisent le salaire d'un adulte dans le budget."""
    st.markdown("### Temps partiel ou congé")
    st.caption(
        "Le salaire est multiplié par la part travaillée ; pensions et allocations "
        "inchangées."
    )
    changes = st.session_state.work_changes
    if changes:
        render_cards('work_changes', changes, lambda c: c['name'], lambda c: _join([
            f"Adulte {c['earner'] + 1}", f"début {when(c['start_year'])}",
            f"{c['years']} an(s)", f"{fr_percent(c['worked_share'], 0)} travaillé",
        ]))
    if st.session_state.budget is None:
        st.info("Un temps partiel ou un congé agit sur les revenus : remplissez d'abord "
                "la page Budget.")
        return
    adults = len(st.session_state.budget['earners'])
    edited = editing('work_changes', changes) or {}
    edit_banner('work_changes', changes, lambda c: c['name'])
    years_hint()
    with st.form("add_work_change"):
        name = st.text_input("Nom (temps partiel, congé parental, année sabbatique…)",
                             edited.get('name', ""), key=edit_key("work_name"))
        col1, col2 = st.columns(2)
        earner = col1.selectbox("Adulte concerné", range(adults),
                                index=min(edited.get('earner', 0), adults - 1),
                                format_func=lambda k: f"Adulte {k + 1}",
                                key=edit_key("work_earner"))
        start = col1.number_input("Début, dans combien d'années", 0, 100,
                                  edited.get('start_year'), 1, key=edit_key("work_start"))
        years = col2.number_input("Durée (ans)", 1, 100, edited.get('years'), 1,
                                  key=edit_key("work_years"))
        share = col2.number_input(
            "Part travaillée (%)", 0.0, 100.0, _as_percent(edited.get('worked_share')), 10.0,
            key=edit_key("work_share"),
            help="80 pour un temps partiel à 80 %, 0 pour un congé sans solde.",
        )
        submit = ("Enregistrer le temps partiel ou le congé" if edited
                  else "Ajouter le temps partiel ou le congé")
        if st.form_submit_button(submit, type="primary"):
            if not name.strip() or None in (start, years, share):
                st.error("Renseignez le nom, le début, la durée et la part travaillée.")
                return
            row = {'name': name.strip(), 'earner': int(earner), 'start_year': int(start),
                   'years': int(years), 'worked_share': share / 100}
            try:
                work_changes_by_earner([row], adults)
            except ValueError as error:
                st.error(str(error))
                return
            save_item('work_changes', changes, row)


def _percent(value):
    return None if value is None else value / 100


def _as_percent(value):
    # Arrondi : 0,035 × 100 donne sinon 3,5000000000000004 dans le champ.
    return None if value is None else round(value * 100, 10)


def page_budget():
    """Budget du foyer : revenus et dépenses, dont l'épargne de chaque année découle."""
    page_header("Budget du foyer", eyebrow="Revenus et dépenses", page='Budget',
                lead="Votre épargne n'est pas saisie : elle découle de vos revenus et de "
                     "vos dépenses, année par année.")
    form = st.session_state.form
    if form is None:
        st.warning("Enregistrez d'abord votre profil : il dit si le foyer compte un ou "
                   "deux adultes.")
        return
    explain(
        "Chaque année, votre épargne est ce qui reste de vos revenus après impôt, "
        "loyer, crédits et dépenses courantes. Elle suit l'évolution de vos revenus, "
        "vos temps partiels, vos loyers encaissés et votre retraite, et alimente la "
        "projection et le plan par tranches de vos projets."
    )
    saved = st.session_state.budget or {}
    adults = 2 if form['couple'] else 1
    earners = []
    for k in range(adults):
        st.markdown(f"### Revenus : adulte {k + 1}" if adults > 1 else "### Revenus")
        prev = (saved.get('earners') or [{}] * adults)[k]
        col1, col2 = st.columns(2)
        with col1:
            income = st.number_input("Revenu imposable annuel (€)", 0.0, None,
                                     prev.get('taxable_income'), 1000.0, key=f"inc{k}",
                                     format=EURO_FORMAT)
            growth = st.number_input("Hausse annuelle en plus de l'inflation (%)", -20.0, 20.0,
                                     _as_percent(prev.get('annual_growth')), 0.5,
                                     key=f"gro{k}",
                                     help="0 % : le revenu suit seulement l'inflation, "
                                          "son pouvoir d'achat reste le même.")
        with col2:
            retire = st.number_input("Retraite dans (années), vide si après l'horizon",
                                     0, 60, prev.get('retirement_year'), 1,
                                     key=f"ret{k}",
                                     help="Nombre d'années avant la retraite à taux plein.")
            replacement = st.number_input(
                "Taux de remplacement (%)", 0.0, 150.0,
                _as_percent(prev.get('replacement_rate')), 5.0, key=f"rep{k}",
                help="Pension de retraite rapportée au dernier revenu d'activité. "
                     "Votre relevé de carrière (info-retraite.fr) permet de l'estimer.",
            )
        earners.append({'taxable_income': income, 'annual_growth': _percent(growth),
                        'retirement_year': retire, 'replacement_rate': _percent(replacement)})
    st.markdown("### Enfants")
    col1, col2 = st.columns(2)
    n_children = col1.number_input(
        "Enfants à charge aujourd'hui", 0, 10, len(saved.get('children_ages', [])), 1,
        key="n_children",
    )
    n_coming = col2.number_input(
        "Naissances ou adoptions à venir", 0, 10, len(saved.get('future_children', [])), 1,
        key="n_coming",
        help="Chaque enfant à venir compte une part fiscale de plus et augmente les "
             "dépenses, de son arrivée jusqu'à l'âge de fin de charge.",
    )
    this_year = date.today().year
    years_hint()
    col1, col2 = st.columns(2)
    saved_ages = saved.get('children_ages', [])
    ages_input = [
        col1.number_input(
            f"Âge de l'enfant {k + 1}", 0, 40,
            saved_ages[k] if k < len(saved_ages) else None, 1, key=f"child_age{k}",
            help="Les enfants à charge au titre de votre impôt : ils donnent les "
                 "parts du quotient familial.",
        )
        for k in range(n_children)
    ]
    saved_coming = [c['arrival_year'] for c in saved.get('future_children', [])]
    arrivals_input = [
        col1.number_input(
            f"Arrivée de l'enfant à venir {k + 1}, dans combien d'années "
            f"(0 = {this_year})", 0, 40,
            saved_coming[k] if k < len(saved_coming) else None, 1, key=f"arrival{k}",
        )
        for k in range(n_coming)
    ]
    if not n_children and not n_coming:
        col1.caption("Aucun enfant à charge ni à venir.")
    end_age = col2.number_input(
        "Âge auquel ils cesseront d'être à votre charge", 0, 40,
        saved.get('children_end_age'), 1,
        help="Il dépend de votre foyer : études, rattachement au foyer fiscal.",
    )
    childcare = col2.number_input(
        "Frais de garde annuels d'un enfant de moins de 6 ans (€, vide si aucun)",
        0.0, None, saved.get('childcare_cost'), 100.0,
        help="Crèche, assistante maternelle, garderie : ils ouvrent un crédit d'impôt "
             "pour chaque enfant de moins de 6 ans, aujourd'hui ou à venir.",
        format=EURO_FORMAT,
    )
    col2.caption(
        "Les dépenses suivent la composition du foyer, selon l'échelle de l'Insee : "
        "1 unité pour le premier adulte, 0,5 pour toute autre personne de 14 ans ou "
        "plus, 0,3 pour un enfant de moins de 14 ans. Un enfant coûte donc davantage "
        "en grandissant, et plus rien une fois sorti de votre charge."
    )
    home_answers = render_home_questions(saved.get('home'), saved.get('rent'))
    loans = st.session_state.loans
    st.markdown("### Autres crédits en cours")
    st.caption("Le crédit de votre résidence principale se saisit dans « Votre logement ».")
    if loans:
        render_cards('loans', loans, lambda c: c['name'], lambda c: _join([
            f"Annuité {fr_euros(c['annual_payment'])}", f"taux {fr_percent(c['rate'])}",
            f"{c['years_left']} annuité(s) restante(s)",
        ]))
    edited = editing('loans', loans) or {}
    edit_banner('loans', loans, lambda c: c['name'])
    with st.form("add_loan"):
        name = st.text_input("Nom du crédit", edited.get('name', ""), key=edit_key("loan_name"))
        payment = st.number_input("Annuité (€)", 0.0, None, edited.get('annual_payment'),
                                  500.0, format=EURO_FORMAT, key=edit_key("loan_payment"))
        rate = st.number_input("Taux annuel (%)", 0.0, 30.0, _as_percent(edited.get('rate')),
                               0.1, key=edit_key("loan_rate"))
        years_left = st.number_input("Annuités restantes", 0, 50, edited.get('years_left'), 1,
                                     key=edit_key("loan_years"))
        submit = "Enregistrer le crédit" if edited else "Ajouter le crédit"
        if st.form_submit_button(submit, type="primary"):
            if not name.strip() or None in (payment, rate, years_left):
                st.error("Renseignez le nom, l'annuité, le taux et la durée restante.")
            else:
                save_item('loans', loans, {'name': name.strip(), 'annual_payment': payment,
                                           'rate': rate / 100, 'years_left': int(years_left)})

    st.markdown("### Dépenses courantes")
    expenses = st.number_input(
        "Dépenses courantes annuelles du foyer (€)", 0.0, None,
        saved.get('current_expenses'), 1000.0, key="expenses",
        help="Tout ce que le foyer dépense en un an, hors impôt sur le revenu, loyer "
             "et remboursements de crédits. Votre épargne en découle : revenus, moins "
             "impôt, loyer, crédits et dépenses.", format=EURO_FORMAT,
    )
    modes = {
        'constant': "Restent constantes (au rythme des prix)",
        'income': "Suivent vos revenus",
        'wealth': "Suivent vos revenus et votre patrimoine",
    }
    saved_mode = ('wealth' if saved.get('expenses_follow_wealth')
                  else 'income' if saved.get('expenses_follow_income') else 'constant')
    mode = st.radio(
        "Vos dépenses, dans les années à venir", list(modes), index=list(modes).index(saved_mode),
        format_func=modes.get, key="expenses_mode",
        help="Constantes : votre train de vie d'aujourd'hui, revalorisé comme les prix. "
             "Revenus : il suit vos salaires puis votre pension. Revenus et patrimoine : "
             "règle des modèles de ménages (dépenses = une part du revenu disponible + "
             "une part du patrimoine financier, de 0,6 % à 3,7 % par an selon votre "
             "patrimoine, d'après la Banque de France) ; plus votre épargne s'accumule, "
             "plus vous dépensez. Cette année, vos dépenses restent celles saisies.",
    )
    follow = mode == 'income'
    retirement_share = st.number_input(
        "Dépenses à la retraite, en % des dépenses actuelles (facultatif)", 0.0, 200.0,
        _as_percent(saved.get('retirement_expenses_ratio')), 5.0, key="retirement_expenses",
        help="Vide : les dépenses restent celles d'aujourd'hui. Rempli : elles changent "
             "quand le dernier adulte part à la retraite (moins de transport, plus de "
             "santé...). Seulement avec des dépenses constantes.",
    )
    submitted = st.button("Enregistrer le budget", type="primary", key="save_budget")
    if submitted:
        if any(e['taxable_income'] is None or e['annual_growth'] is None for e in earners):
            st.error("Renseignez le revenu et son évolution pour chaque adulte.")
            return
        if expenses is None:
            st.error("Renseignez les dépenses courantes annuelles du foyer : votre épargne "
                     "en découle.")
            return
        if retirement_share is not None and mode != 'constant':
            st.error("Dépenses à la retraite saisies alors que les dépenses suivent déjà "
                     "vos revenus : choisissez des dépenses constantes ou videz ce champ.")
            return
        if retirement_share is not None and any(e['retirement_year'] is None
                                                for e in earners):
            st.error("Dépenses à la retraite saisies : indiquez la retraite de chaque "
                     "adulte (« Retraite dans »).")
            return
        try:
            rent, home = build_home(home_answers)
        except ValueError as error:
            st.error(str(error))
            return
        if None in ages_input or None in arrivals_input:
            st.error("Renseignez l'âge de chaque enfant et l'arrivée de chaque enfant à "
                     "venir, ou réduisez leur nombre dans « Enfants ».")
            return
        ages = [int(a) for a in ages_input]
        try:
            years = dependent_years_from_ages(ages, end_age)
            coming = future_children([int(a) for a in arrivals_input], end_age)
        except ValueError as error:
            st.error(str(error))
            return
        st.session_state.budget = {
            'earners': earners, 'rent': rent, 'home': home, 'dependent_years': years,
            'children_ages': ages, 'children_end_age': end_age,
            'future_children': coming, 'childcare_cost': childcare,
            'expenses_follow_income': follow, 'expenses_follow_wealth': mode == 'wealth',
            'current_expenses': expenses,
            'retirement_expenses_ratio': _percent(retirement_share),
        }
        st.success("Budget enregistré.")


def render_home_questions(home, rent):
    """
    Questions « Votre logement » des prototypes R : locataire ou propriétaire,
    puis loyer, ou valeur du bien et crédit en cours. Hors du formulaire, pour
    que les questions suivent la réponse précédente.
    """
    st.markdown("### Votre logement")
    home = home or {}
    statuses = {'tenant': "Locataire", 'owner': "Propriétaire"}
    previous = None if not home else ('owner' if home.get('owner') else 'tenant')
    status = st.radio(
        "Êtes-vous propriétaire de votre logement ?", list(statuses),
        index=None if previous is None else list(statuses).index(previous),
        format_func=statuses.get, horizontal=True, key="home_status",
    )
    answers = {'status': status}
    if status == 'tenant':
        answers['monthly_rent'] = st.number_input(
            "Loyer mensuel, charges comprises (€)", 0.0, None,
            None if not rent else rent / 12, 10.0, key="home_rent",
            help="Montant mensuel de votre loyer, toutes charges comprises.", format=EURO_FORMAT,
        )
    elif status == 'owner':
        loan = home.get('loan') or {}
        answers['value'] = st.number_input(
            "Valeur de votre bien : prix net vendeur estimé (€)", 0.0, None,
            home.get('value'), 5000.0, key="home_value",
            help="Votre patrimoine compte cette valeur, moins le capital restant dû.",
            format=EURO_FORMAT,
        )
        paid = st.radio(
            "Avez-vous fini de le payer ?", [True, False],
            index=None if not home.get('owner') else (0 if home.get('loan') is None else 1),
            format_func=lambda v: "Oui" if v else "Non", horizontal=True, key="home_paid",
        )
        answers['paid'] = paid
        if paid is False:
            st.caption(
                "Le détail du crédit permet d'estimer le patrimoine réellement possédé "
                "aujourd'hui, net du capital encore dû, et vos engagements à venir."
            )
            col1, col2, col3 = st.columns(3)
            answers['monthly_payment'] = col1.number_input(
                "Mensualité du crédit (€)", 0.0, None,
                None if not loan else loan['annual_payment'] / 12, 10.0, key="home_payment",
                format=EURO_FORMAT,
            )
            answers['rate'] = col2.number_input(
                "Taux du crédit (%)", 0.0, 30.0, _as_percent(loan.get('rate')), 0.1,
                key="home_rate",
            )
            answers['years_left'] = col3.number_input(
                "Années restantes", 0, 50, loan.get('years_left'), 1, key="home_years",
            )
    return answers


def page_rentals():
    """Biens achetés à crédit pour être loués nus ; ils entrent dans le budget du foyer."""
    page_header(
        "Investissement locatif", eyebrow="Facultatif", page='Rentals',
        lead="Un bien acheté à crédit et loué nu.",
    )
    explain(
        "L'apport, les annuités, les loyers, les charges et l'impôt entrent dans le "
        "budget du foyer. Les hypothèses du bien sont les vôtres, sans valeur par "
        "défaut ; sa valeur suit ensuite le prix des logements dans les scénarios du GSE."
    )
    if st.session_state.budget is None:
        st.info("Ces biens ne comptent qu'avec un budget du foyer enregistré.")
    regimes = {'micro_foncier': "Micro-foncier (abattement forfaitaire)",
               'real_regime': "Régime réel (charges et intérêts déduits, déficit foncier)"}
    chosen = st.radio(
        "Imposition des loyers", list(regimes), format_func=regimes.get,
        index=list(regimes).index(st.session_state.rental_regime), horizontal=True,
        help="Au micro-foncier, un abattement forfaitaire remplace les charges, sous un "
             "plafond de loyers. Au régime réel, charges et intérêts se déduisent ; un "
             "déficit s'impute en partie sur le revenu global.",
    )
    if chosen != st.session_state.rental_regime:
        st.session_state.rental_regime = chosen
    properties = st.session_state.properties
    if properties:
        render_cards('properties', properties, lambda b: b['name'], property_summary)
    edited = editing('properties', properties) or {}
    edit_banner('properties', properties, lambda b: b['name'])
    years_hint()

    def number(label, low, high, field, step, percent=False, euros=False):
        """Champ du bien, prérempli avec sa valeur pendant une modification."""
        value = edited.get(field)
        if value is not None:
            value = _as_percent(value) if percent else value
            if isinstance(low, int):
                value = int(value)
        return st.number_input(label, low, high, value, step, key=edit_key(f"rental_{field}"),
                               format=EURO_FORMAT if euros else None)

    with st.form("add_property"):
        name = st.text_input("Nom du bien", edited.get('name', ""), key=edit_key("rental_name"))
        col1, col2 = st.columns(2)
        with col1:
            price = number("Coût total de l'achat, frais compris (€)", 0.0, None, 'price',
                           5000.0, euros=True)
            market_value = number("Valeur du bien hors frais (€)", 0.0, None, 'market_value',
                                  5000.0, euros=True)
            down = number("Apport (€)", 0.0, None, 'down_payment', 5000.0, euros=True)
            rate = number("Taux du crédit (%)", 0.0, 30.0, 'loan_rate', 0.1, percent=True)
            years = number("Durée du crédit (années)", 0, 40, 'loan_years', 1)
            purchase = number("Achat dans (années, 0 = cette année)", 0, 60, 'purchase_year', 1)
        with col2:
            gross_yield = number("Loyer annuel hors charges / coût total (%)", 0.0, 30.0,
                                 'gross_yield', 0.1, percent=True)
            collected = number("Part du loyer encaissée (vacance, impayés) (%)", 0.0, 100.0,
                               'collected_share', 1.0, percent=True)
            charges = number("Charges annuelles du propriétaire (€)", 0.0, None,
                             'annual_charges', 100.0, euros=True)
            rent_growth = number(
                "Hausse du loyer et des charges en plus de l'inflation (%/an)", -20.0, 20.0,
                'rent_growth', 0.1, percent=True)
        statuses, housings = list(LANDLORD_STATUSES), list(HOUSING_TYPES)
        status = col1.selectbox(
            "Statut du bailleur privé (dispositif Jeanbrun)", statuses,
            index=statuses.index(edited.get('landlord_status')),
            format_func=LANDLORD_STATUSES.get, key=edit_key("landlord_status"),
            help="Location nue à loyer encadré, 9 ans, achat jusqu'en 2028 : une part du "
                 "prix s'amortit chaque année, au régime réel. Les plafonds de loyers et de "
                 "ressources des locataires ne sont pas vérifiés ici.",
        )
        housing = col2.selectbox(
            "Type de logement", housings, key=edit_key("housing_type"),
            index=housings.index(edited.get('housing_type', housings[0])),
            format_func=HOUSING_TYPES.get,
        )
        submitted = st.form_submit_button(
            "Enregistrer le bien" if edited else "Ajouter le bien", type="primary")
    if submitted:
        values = (price, market_value, down, rate, years, purchase, gross_yield, collected,
                  charges, rent_growth)
        if not name.strip() or None in values:
            st.error("Renseignez tous les champs : aucune hypothèse n'est prise à votre place.")
            return
        row = {
            'name': name.strip(), 'price': price, 'down_payment': down,
            'loan_rate': rate / 100, 'loan_years': int(years),
            'gross_yield': gross_yield / 100, 'collected_share': collected / 100,
            'annual_charges': charges, 'rent_growth': rent_growth / 100,
            'purchase_year': int(purchase), 'market_value': market_value,
            'landlord_status': status, 'housing_type': housing,
        }
        try:
            build_property(row)
        except ValueError as exc:
            st.error(str(exc))
            return
        save_item('properties', properties, row)


def property_summary(row):
    """Un bien locatif en une ligne : achat, coût, crédit, loyer, statut."""
    return _join([
        f"Achat {when(row['purchase_year'])}",
        f"coût {fr_euros(row['price'])}, apport {fr_euros(row['down_payment'])}",
        f"crédit à {fr_percent(row['loan_rate'])} sur {row['loan_years']} an(s)",
        f"loyer brut {fr_percent(row['gross_yield'])} du coût, "
        f"{fr_percent(row['collected_share'], 0)} encaissé",
        f"charges {fr_euros(row['annual_charges'])} par an",
        LANDLORD_STATUSES.get(row.get('landlord_status')) if row.get('landlord_status')
        else None,
        HOUSING_TYPES.get(row.get('housing_type')),
    ])


def page_projection():
    """Calcul et résultats."""
    own = SITE['result'] or {
        'title': "Projection", 'eyebrow': "Résultats",
        'lead': "Votre répartition optimale et votre patrimoine, net de frais et d'impôts.",
    }
    page_header(own['title'], eyebrow=own['eyebrow'], page='Projection', lead=own['lead'])
    form = st.session_state.form
    if form is None:
        st.warning("Enregistrez d'abord votre profil, ou essayez avec un exemple.")
        with st.container(horizontal=True):
            go_profile = st.button("Aller au profil", type="primary")
            chosen = [e['id'] for e in SITE['examples'] if st.button(e['label'])]
        if go_profile:
            st.session_state.page = "Profile"
            st.rerun()
        if chosen:
            try_example(chosen[0])
        return
    if st.session_state.get('example') == 'complex':
        if st.session_state.results is None:
            render_example_story(None)
    elif st.session_state.get('example'):
        st.info(describe_example(st.session_state))
    if st.session_state.budget is None:
        st.warning("Saisissez le budget du foyer : votre épargne n'est pas saisie, elle "
                   "découle de vos revenus et de vos dépenses.")
        if st.button("Aller au budget", type="primary"):
            st.session_state.page = "Budget"
            st.rerun()
        return

    if DIVORCE_FIRST and st.session_state.divorce is None:
        st.warning("Décrivez d'abord la séparation : sa date, le partage et votre logement.")
        if st.button("Aller à la séparation", type="primary"):
            st.session_state.page = "Separation"
            st.rerun()
        return

    if CARBON_FIRST and st.session_state.carbon is None:
        st.warning("Décrivez d'abord votre chauffage, vos voitures et vos voyages.")
        if st.button("Aller à la page Énergie et transport", type="primary"):
            st.session_state.page = "Carbon"
            st.rerun()
        return

    st.caption(inputs_summary())
    # La vue partagée d'un proche reste sur FinancYou : un site qui a son sujet ne la
    # propose pas, et elle ne sait pas encore compter un divorce.
    if FIRST is None:
        render_family_link()
    # Le bandeau se remplit après le bouton, qui peut avoir remis le résultat à jour.
    banner = st.empty()
    if st.button(button_label(st.session_state.results), type="primary"):
        with st.spinner("Calcul en cours..."):
            st.session_state.results = run_analysis(form)
        if st.session_state.results is not None:
            st.rerun()  # le libellé du bouton suit le nouveau résultat
    results = st.session_state.results
    stale = is_stale(results)
    if stale:
        banner.warning("Votre saisie a changé depuis ce calcul : les résultats ci-dessous "
                       "portent encore sur l'ancienne. Recalculez pour les mettre à jour.")
    if results:
        # Grisés tant qu'ils ne portent pas sur la saisie en cours.
        with st.container(key="fy_stale_results" if stale else "fy_results"):
            display_results(results)
        if not stale and FIRST is None:
            render_share_view(form, results)


def render_example_story(results):
    """
    Explication de l'exemple à contraintes multiples, lue dans la saisie et,
    s'il existe, dans le résultat du calcul.
    """
    with st.container(border=True, key="fy_example_story"):
        st.markdown("### Cet exemple, expliqué")
        st.caption(
            "Un foyer fictif dont les projets se chevauchent. FinancYou suit son "
            "épargne année par année, finance chaque dépense à sa date et place chaque "
            "somme selon le temps qu'elle restera placée. Modifiez la saisie pour voir "
            "ce qui change."
        )
        for title, lines in example_story(st.session_state, results, when):
            st.markdown(f"**{title}**")
            st.markdown("\n".join(f"- {line}" for line in lines))


def is_stale(results):
    """Vrai si un résultat existe et que la saisie ou les réglages ont changé depuis."""
    return results is not None and results['inputs']['fingerprint'] != inputs_fingerprint()


def button_label(results):
    """« Recalculer » quand le résultat affiché ne porte plus sur la saisie en cours."""
    if results is None:
        return "Lancer la projection"
    return "Recalculer" if is_stale(results) else "Relancer la projection"


def display_results(results):
    """
    Afficher le plan par tranches projeté : d'abord la réponse en une phrase,
    l'éventail par âge et d'où vient le résultat ; le détail dans des onglets.
    """
    plan = results['plan']
    horizon = plan['horizon']
    age = int(results['inputs']['form']['age'])
    unit = display_unit()
    view = in_unit(results, unit)
    statistics = view['statistics']
    carbon, factors = st.session_state.carbon, carbon_factors()
    if CARBON_FIRST and carbon is not None:
        if factors is None:
            st.info(carbon_page.NO_FACTORS)
        else:
            display_carbon_counters(horizon, factors)
        st.markdown("### Et votre patrimoine")
    text = headline(statistics, age=age, horizon=horizon, unit=unit)
    st.markdown(f'<p class="fy-answer">{text["answer"]}</p>'
                f'<p class="fy-range">{text["range"]}</p>', unsafe_allow_html=True)
    divorce = results.get('divorce')
    if DIVORCE_FIRST and divorce is not None:
        display_divorce(results, lambda n: when(n, age))
        st.markdown("### Votre patrimoine ensuite")
    beyond = results.get('projects_beyond_horizon') or []
    if beyond:
        st.warning(
            f"Au-delà de vos {age + horizon} ans, la projection s'arrête : "
            f"{', '.join(f'« {name} »' for name in beyond)} n'est compté que jusque-là. "
            "Pour le compter en entier, reculez l'âge « Projeter jusqu'à » de la page Profil."
        )
    with st.container(horizontal=True, vertical_alignment="center"):
        st.segmented_control("Montants", list(UNITS), format_func=UNITS.get,
                             key="display_unit", label_visibility="collapsed")
        with st.popover("Pourquoi ?"):
            st.markdown(unit_explanation(plan, age=age))
    st.markdown(f'<div class="fy-facts">{facts_html(results)}</div>', unsafe_allow_html=True)
    if results.get('family_link') is not None:
        st.info(family_inflow_text(results['family_link'], age=age,
                                   from_parents=results['family_link']['from_parents']))
    with st.container(horizontal=True):
        if not is_stale(results):
            st.download_button("Télécharger le bilan (PDF)", data=report_bytes(results),
                               file_name="financyou-bilan.pdf", mime="application/pdf",
                               key="report_pdf")
        # Aussi dans le panneau latéral, que rien ne signale sur téléphone.
        st.download_button("Télécharger ma saisie", dump_inputs(st.session_state),
                           file_name="financyou-saisie.json", mime="application/json",
                           key="projection_inputs_download")

    if st.session_state.get('example') == 'complex' and not is_stale(results):
        render_example_story(results)

    st.markdown("### Comment il évolue")
    st.caption(
        "Zone foncée : 8 scénarios sur 10. Zone claire : 9 sur 10. Courbes avant impôt "
        "de sortie ; le losange final est la médiane après impôt, celle de la phrase "
        "ci-dessus."
    )
    st.plotly_chart(
        wealth_fan_chart(view['wealth_bands'], view['paid_in'], start_age=age,
                         net_median=statistics['median_terminal_wealth'],
                         divorce_year=(divorce or {}).get('year')),
        use_container_width=True, config=PLOTLY_CONFIG,
    )

    if divorce is not None and not DIVORCE_FIRST:
        display_divorce(results, lambda n: when(n, age))

    st.markdown("### D'où vient ce résultat")
    st.caption("Moyenne des scénarios, en euros de l'époque (l'inflation n'est pas "
               "déduite de cette décomposition).")
    st.plotly_chart(waterfall_chart(plan['waterfall']), use_container_width=True,
                    config=PLOTLY_CONFIG)

    if results.get('transmission') is not None:
        display_transmission(results['transmission'], age=age, horizon=horizon,
                             couple=bool(results['inputs']['form'].get('couple')),
                             before=results.get('transmission_before_heirs'),
                             draw=results.get('death_draw'))

    funding = results.get('funding')
    has_projects = funding is not None and len(funding) > 0
    labels = ["Vos placements"]
    if has_projects:
        labels.append("Vos projets")
    if 'budget' in results:
        labels.append("Budget année par année")
    if carbon is not None and factors is not None and not CARBON_FIRST:
        labels.append("Carbone")
    if 'budget' in results['inputs']:
        labels.append("Et si…")
    labels.append("Méthode et limites")
    tabs = dict(zip(labels, st.tabs(labels), strict=True))
    catalog = load_placement_catalog(plan['placement_catalog'])
    with tabs["Vos placements"]:
        display_tranche_plan(plan, catalog)
        display_risk_floors(plan, results['inputs'])
        for placement_id, reason in plan.get('excluded_placements', {}).items():
            st.caption(f"{catalog.placement(placement_id)['label']} : {reason} "
                       "Saisissez le budget du foyer pour le proposer.")
        display_real_values(results, catalog)
    if has_projects:
        with tabs["Vos projets"]:
            display_funding(funding, age=results['inputs']['form']['age'])
            if 'capital_timeline' in results:
                display_capital_timeline(results['capital_timeline'],
                                         results['inputs']['available_savings'])
    if 'budget' in results:
        with tabs["Budget année par année"]:
            display_budget(results['budget'])
    if "Carbone" in tabs:
        with tabs["Carbone"]:
            display_carbon_counters(horizon, factors)
    if "Et si…" in tabs:
        with tabs["Et si…"]:
            display_what_if(results)
    with tabs["Méthode et limites"]:
        display_method(results, show_timeline=not has_projects)


def display_transmission(heirs, *, age, horizon, couple, before=None, draw=None):
    """
    Ce que les enfants recevraient au dernier âge de la projection, ou à un âge
    de décès tiré dans chaque scénario (``draw``, ADR 0007).
    """
    text = transmission_summary(heirs, age=age, horizon=horizon, draw=draw)
    st.markdown("### Ce que vos enfants recevraient")
    st.markdown(f'<p class="fy-range">{text["answer"]} {text["range"]}</p>',
                unsafe_allow_html=True)
    st.table(pd.DataFrame(text['rows'], columns=["Par enfant, scénario médian", "Montant"])
             .set_index("Par enfant, scénario médian"))
    st.caption(
        "Toujours en euros d'aujourd'hui : les seuils des droits sont supposés suivre "
        "les prix. Placements"
        + (", résidence principale et biens loués"
           if heirs.real_estate_per_child is not None else " seulement")
        + ", partagés à parts égales"
        + (", la moitié transmise par chaque parent." if couple else ".")
    )
    gaps = list(heirs.known_gaps)
    if before is not None:
        st.markdown(f'<p class="fy-range">{heirs_optimization_gain(heirs, before)}</p>',
                    unsafe_allow_html=True)
        gaps += HEIR_RETURNS_GAPS
    if draw is not None:
        gaps += [*RANDOM_GAPS, *([COUPLE_GAP] if couple else []), RANDOM_COUPLE_GAP]
    with st.expander("Ce que ce calcul ne compte pas"):
        st.markdown("\n".join(f"- {gap}" for gap in gaps))


def code_vault():
    """
    Coffre des codes courts (ADR 0010) et nom de son hébergeur, ou ``None`` si
    le site n'en a pas. Des réglages incomplets s'affichent : ils se corrigent.
    """
    try:
        settings = load_settings()
    except ValueError as error:
        st.warning(str(error))
        return None
    return None if settings is None else (open_vault(settings), settings.host)


def associate_view(content):
    """Associe la vue d'un proche, lue d'un fichier ou d'un code ; lève ValueError sinon."""
    view = FamilyView.from_json(content)
    check_view(view, num_scenarios=len(view.scenario_ids),
               catalog_id=st.session_state.catalog_id, today=date.today())
    st.session_state.family_link = {
        'view': view, 'counted': False,
        'json': content if isinstance(content, str) else content.decode('utf-8'),
        # Supposée : la vue d'une personne plus âgée vient des parents.
        'from_parents': view.author_age > int(st.session_state.form['age']),
    }


def render_family_link():
    """
    Associer la vue partagée d'un proche (ADR 0009) : la lire, dire de qui elle
    vient, et choisir de compter ou non dans le calcul l'héritage attendu et le
    reste à charge de ce proche.
    """
    link = st.session_state.family_link
    title = ("Famille : vue d'un proche associée" if link is not None
             else "Famille : associer la projection d'un proche")
    with st.expander(title, expanded=link is not None):
        if link is None:
            vault = code_vault()
            st.caption(
                "Un parent, un conjoint ou un enfant peut partager un résumé de sa "
                "projection : "
                + ("un code ou un fichier de vue, préparé" if vault
                   else "un fichier de vue, préparé")
                + " sous ses résultats. Associé ici, "
                "il montre ce que vous pourriez recevoir ou avoir à payer pour lui et, si "
                "vous le choisissez, l'entre dans votre calcul. Il n'est pas gardé "
                "dans votre saisie."
            )
            if vault:
                with st.form("family_code_form", border=False):
                    typed = st.text_input("Code reçu", key="family_code",
                                          placeholder="FY-XXXX-XXXX")
                    submitted = st.form_submit_button("Associer ce code")
                if submitted:
                    try:
                        associate_view(vault[0].open(typed, st.session_state.code_limiter))
                    except (ValueError, StorageError) as error:
                        st.error(str(error))
                    else:
                        st.rerun()
            uploaded = st.file_uploader("Fichier de vue (.json)", type="json",
                                        key="family_upload")
            if uploaded is not None:
                try:
                    associate_view(uploaded.getvalue())
                except ValueError as error:
                    st.error(str(error))
                    return
                st.rerun()
            return
        view = link['view']
        age = int(st.session_state.form['age'])
        st.markdown("\n".join(f"- {line}"
                              for line in family_view_summary(view, recipient_age=age)))
        relations = {True: "Mes parents", False: "Mon enfant"}
        from_parents = st.radio(
            "Cette vue est celle de", list(relations), format_func=relations.get,
            index=0 if link['from_parents'] else 1, horizontal=True,
            key="family_relation",
            help="La vue de vos parents vous apporte leur héritage et leur reste à "
                 "charge ; celle de votre enfant, seulement son reste à charge.",
        )
        if from_parents != link['from_parents']:
            st.session_state.family_link = {**link, 'from_parents': from_parents}
            st.rerun()
        counted = st.toggle(
            "Compter cette vue dans mon calcul" + (" (héritage et reste à charge)"
                                                   if from_parents else " (reste à charge)"),
            link['counted'], key="family_counted",
            help="L'héritage arrive l'année de la transmission ; le reste à charge, "
                 "chaque année où il apparaît, prélevé sur vos placements. Les montants "
                 "suivent les marchés de chaque scénario. Vos scénarios sont alors ceux "
                 "de la vue : mêmes marchés, même inflation que la projection de votre "
                 "proche. Vos placements "
                 "d'aujourd'hui et le financement de vos projets n'en dépendent pas.",
        )
        if counted != link['counted']:
            st.session_state.family_link = {**link, 'counted': counted}
            st.rerun()
        with st.popover("Ce que cette vue ne compte pas"):
            st.markdown("\n".join(f"- {gap}" for gap in dict.fromkeys(view.known_gaps)))
        if st.button("Retirer cette vue", key="family_remove"):
            st.session_state.family_link = None
            st.rerun()


def render_share_codes(view, agreed):
    """
    Partager la vue par un code court (ADR 0010) : durée, information sur le
    stockage et accord, puis codes de la session et révocation. ``view`` vaut
    ``None`` tant qu'aucune vue n'est préparée ; un code reste révocable.
    """
    vault = code_vault()
    if vault is None:
        return
    vault, host = vault
    st.markdown("#### Partager par un code")
    if view is not None:
        days = st.radio("Le code marche pendant", list(DURATIONS),
                        format_func=DURATIONS.get, index=1, horizontal=True,
                        key="share_code_days")
        st.markdown(
            f"Pour ce partage, la vue est enregistrée chiffrée chez {host}, sans votre nom. "
            "Elle ne se lit qu'avec le code : quiconque le connaît peut la lire. Passé ce "
            "délai, le code ne marche plus et la vue est effacée du stockage, en général "
            "sous 48 heures. Un code révoqué est effacé aussitôt. Un proche qui a déjà "
            "associé la vue la garde jusqu'à ce qu'il ferme sa page. Un reste à charge de "
            "maison de retraite peut révéler une dépendance."
        )
        stored = st.checkbox("J'accepte cet enregistrement temporaire", key="share_code_consent")
        if st.button("Créer le code", key="share_code_create", disabled=not (agreed and stored)):
            try:
                with st.spinner("Création du code..."):
                    created = vault.create(view.to_json(), days)
            except StorageError as error:
                st.error(str(error))
            else:
                st.session_state.share_codes = [*st.session_state.share_codes, created]
    now = datetime.now(ZoneInfo("Europe/Paris"))
    st.session_state.share_codes = [c for c in st.session_state.share_codes
                                    if c.expires_at > now]
    for shared in st.session_state.share_codes:
        until = shared.expires_at.astimezone(now.tzinfo)
        st.code(shared.code, language=None)
        st.caption(f"Valable jusqu'au {until:%d/%m/%Y à %H:%M} (heure de Paris). Notez-le : "
                   "il disparaît d'ici quand vous fermez la page.")
        if st.button("Révoquer ce code", key=f"share_revoke_{shared.code}"):
            revoke_code(vault, shared.code)
    with st.popover("Révoquer un code créé plus tôt"):
        with st.form("share_revoke_form", border=False):
            typed = st.text_input("Code à révoquer", placeholder="FY-XXXX-XXXX",
                                  key="share_revoke_code")
            submitted = st.form_submit_button("Révoquer")
        if submitted:
            revoke_code(vault, typed)
    if st.session_state.pop('share_revoked', False):
        st.success("Code révoqué : la vue est effacée du stockage.")


def revoke_code(vault, typed):
    """Révoque un code et le retire de la session."""
    try:
        code = normalize_code(typed)
        vault.revoke(code, st.session_state.code_limiter)
    except (CodeError, StorageError) as error:
        st.error(str(error))
        return
    st.session_state.share_codes = [c for c in st.session_state.share_codes
                                    if normalize_code(c.code) != code]
    st.session_state.share_revoked = True
    st.rerun()


def render_share_view(form, results):
    """
    Préparer la vue partagée de sa propre projection (ADR 0009) : aperçu,
    consentement, puis fichier ou code à transmettre.
    """
    with st.expander("Famille : partager ma projection avec un proche"):
        st.caption(
            "La vue partagée contient, pour chacun des scénarios, ce que chaque enfant "
            "recevrait au décès et l'année de la transmission, votre reste à charge "
            "année par année (ce que votre patrimoine ne couvrirait pas), ainsi que votre "
            "âge et l'âge de fin de votre projection. Ni votre saisie, ni vos revenus, ni vos "
            "placements n'y figurent. Elle vaut pour l'année en cours. Pour rester prudent, "
            "le décès y est fixé à l'âge médian de la table de l'Insee plus un écart type "
            "(celui du dernier survivant pour un couple) ; un séjour en maison de retraite "
            "va jusqu'à cet âge."
        )
        agreed = st.checkbox(
            "Je choisis de transmettre ces chiffres à un proche", key="share_consent")
        fingerprint = results['inputs']['fingerprint']
        prepared = st.session_state.shared_view
        if prepared is not None and prepared['fingerprint'] != fingerprint:
            prepared = None
        if prepared is None:
            if st.button("Préparer la vue", disabled=not agreed, key="share_prepare"):
                inputs = results['inputs']
                try:
                    with st.spinner("Calcul de la vue en cours..."):
                        inflows, _, _ = family_inflow(form)
                        shared = project(sharing_form(form), inputs['budget'],
                                         inputs['risk_aversion'],
                                         inputs['retirement_profile'],
                                         scenario_inflows=inflows,
                                         scenario_years=FAMILY_SCENARIO_YEARS,
                                         care_home_until_end=True,
                                         shortfall_years=True)
                        view = shared_view(shared, age=int(form['age']),
                                           couple=bool(form['couple']), today=date.today())
                except (ValueError, NotImplementedError) as error:
                    st.error(f"Vue impossible : {error}")
                    return
                st.session_state.shared_view = {'fingerprint': fingerprint, 'view': view}
                st.rerun()  # le bouton « Préparer la vue » laisse place au fichier
        if prepared is None:
            if st.session_state.share_codes:
                render_share_codes(None, agreed)
            return
        st.markdown("\n".join(f"- {line}" for line in family_view_summary(prepared['view'])))
        st.caption("Calculée sur les scénarios communs à toute la famille : elle peut "
                   "différer de quelques pour cent des chiffres ci-dessus.")
        st.download_button("Télécharger la vue (.json)", prepared['view'].to_json(),
                           file_name="financyou-vue.json", mime="application/json",
                           disabled=not agreed, key="share_download")
        render_share_codes(prepared['view'], agreed)


def display_unit():
    """
    Unité choisie pour les montants du résultat : euros d'aujourd'hui par
    défaut. Le choix est gardé d'un calcul à l'autre ; un clic sur l'unité déjà
    choisie la désélectionne, ce qui revient à l'unité par défaut.
    """
    if st.session_state.get('display_unit') is None:
        st.session_state.display_unit = DEFAULT_UNIT
    return st.session_state.display_unit


def _count(n, singular, plural):
    return f"{n} {singular if n == 1 else plural}"


def inputs_summary():
    """Ce que le calcul va utiliser, en une ligne, au-dessus du bouton qui le lance."""
    state = st.session_state
    parts = ["votre profil", "votre budget"]
    for items, singular, plural in (
        (state.holdings, "avoir", "avoirs"),
        (state.projects, "projet", "projets"),
        (state.work_changes, "temps partiel ou congé", "temps partiels ou congés"),
        (state.loans, "crédit", "crédits"),
        (state.properties, "bien locatif", "biens locatifs"),
    ):
        if items:
            parts.append(_count(len(items), singular, plural))
    if state.divorce is not None:
        parts.append(f"un divorce ({when(state.divorce['year'])})")
    return "Le calcul utilisera " + ", ".join(parts[:-1]) + " et " + parts[-1] + "."


def report_bytes(results):
    """
    Le bilan PDF du résultat affiché, construit une fois par résultat : Streamlit
    réexécute la page à chaque clic, le PDF ne change qu'avec le calcul.
    """
    key = (results['inputs']['fingerprint'], display_unit())
    cached = st.session_state.get('report_pdf_cache')
    if cached is None or cached[0] != key or cached[1] is not results:
        st.session_state.report_pdf_cache = (
            key, results, projection_pdf(results, catalog_label, unit=key[1]))
    return st.session_state.report_pdf_cache[2]


def facts_html(results):
    """Repères sous la phrase-réponse : rendement, scénarios, épargne, barème."""
    plan = results['plan']
    facts = []
    irr = plan['internal_rate_of_return']['median']
    if irr is not None:
        facts.append(f"Rendement net de votre épargne <b>{fr_percent(irr)}</b> par an, "
                     "avant inflation")
    inflation = plan['todays_euros']['median_inflation']
    facts.append(f"Inflation simulée <b>{fr_percent(inflation, 1)}</b> par an")
    facts.append(f"<b>{len(plan['net_terminal'])}</b> scénarios économiques")
    facts.append("Épargne <b>tirée de votre budget</b>")
    facts.append(f"<b>{catalog_label(plan['placement_catalog'])}</b>")
    return "".join(f"<span>{fact}</span>" for fact in facts)


def resampling_text(n_batches):
    """Comment la répartition de chaque durée a été obtenue."""
    if n_batches is None:
        return ("Répartition de chaque durée : une seule optimisation sur tous les "
                "scénarios, sans rééchantillonnage (moins de "
                f"{2 * RESAMPLING_BATCH_SIZE} scénarios).")
    return (f"Répartition de chaque durée : moyenne de {n_batches} optimisations, "
            f"chacune sur un paquet de {RESAMPLING_BATCH_SIZE} scénarios "
            "(rééchantillonnage de Michaud), pour qu'elle ne dépende pas du hasard "
            "des tirages.")


def display_method(results, show_timeline):
    """Valeurs exactes, définitions et limites connues : ce qui n'a pas sa place en haut."""
    plan = results['plan']
    statistics = plan['statistics']
    lines = []
    for unit in UNITS:
        exact = in_unit(results, unit)['statistics']
        percentiles = exact['percentiles']
        lines.append(
            f"- {UNITS[unit]} : patrimoine net médian à l'horizon "
            f"{fr_euros(exact['median_terminal_wealth'])} (moyenne "
            f"{fr_euros(exact['mean_terminal_wealth'])}) ; 5 % des scénarios en dessous "
            f"de {fr_euros(percentiles['5'])}, 5 % au-dessus de {fr_euros(percentiles['95'])}."
        )
    st.markdown(
        "\n".join(lines) + "\n"
        f"- {unit_explanation(plan, age=int(results['inputs']['form']['age']))}\n"
        "- Rendement net : en euros de l'époque, avant inflation.\n"
        "- Patrimoine net : après frais, impôts annuels et impôt de sortie, épargne "
        "existante comprise, projets payés.\n"
        "- Rendement net de votre épargne : taux annuel qui égalise ce que vous versez "
        "(épargne existante et versements) et ce que vous récupérez (projets payés, "
        "patrimoine net à l'horizon), médiane des scénarios.\n"
        "- Plan par tranches : chaque euro est placé selon la durée qui le sépare de son "
        "retrait, projet ou retraite.\n"
        f"- {resampling_text(results.get('resampling_batches'))}\n"
        "- D'où vient ce résultat : chaque coût compte aussi ce que l'argent prélevé "
        "aurait rapporté jusqu'à l'horizon.\n"
        f"- {contributions_source_text(statistics['total_contributions'])}"
    )
    undefined = plan['internal_rate_of_return']['undefined_scenarios']
    if undefined:
        st.caption(f"Rendement net non défini pour {undefined} scénario(s), exclus de la "
                   "médiane.")
    if show_timeline and 'capital_timeline' in results:
        display_capital_timeline(results['capital_timeline'],
                                 results['inputs']['available_savings'])
    st.markdown("#### Limites connues du calcul")
    for gap in plan['known_gaps']:
        st.markdown(f"- {gap}")
    display_expert(plan, results['inputs'].get('risk_aversion'))
    display_longevity(results['inputs']['form'])


FRONTIER_POINTS = 20

# Repères de la loi de l'âge de décès : probabilité d'être encore en vie.
LONGEVITY_MARKS = ((0.5, "une chance sur 2"), (0.25, "une chance sur 4"),
                   (0.1, "une chance sur 10"))


def display_longevity(form):
    """
    Mode expert (choix de seb du 2026-12-13) : la loi de l'âge de décès, pour
    voir combien de fois la vie dure plus longtemps que l'âge de fin du plan.
    Le plan, lui, ne change pas.
    """
    end = form.get('death_age')
    if end is None:
        return
    age, couple = int(form['age']), bool(form.get('couple'))
    outlook = death_age_outlook(age, couple=couple)
    beyond = outlook.alive_at(int(end))
    who = "l'un de vous deux au moins" if couple else "vous"
    with st.expander("Mode expert : et si la vie durait plus ou moins longtemps ?"):
        if beyond is None:
            st.markdown(f"La table de mortalité de l'Insee s'arrête à "
                        f"{int(outlook.ages[-1])} ans : rien n'est calculé au-delà.")
        else:
            st.markdown(
                f"Le plan finance votre retraite jusqu'à {end} ans. D'après la table de "
                f"mortalité de l'Insee, {who} serait encore en vie à {end} ans dans "
                f"**{fr_percent(beyond, 0)}** des cas : la retraite durerait alors plus "
                "longtemps que ce que le plan finance."
            )
        columns = st.columns(len(LONGEVITY_MARKS))
        for column, (probability, label) in zip(columns, LONGEVITY_MARKS, strict=True):
            reached = outlook.age_with(probability)
            column.metric(f"Encore en vie avec {label}",
                          "au-delà de la table" if reached is None else f"{reached} ans")
        st.plotly_chart(survival_chart(outlook, int(end)), use_container_width=True,
                        config=PLOTLY_CONFIG)
        st.caption(
            ("Dernier survivant du couple. " if couple else "")
            + "Table de mortalité 2023-2025 de l'Insee, ensemble de la population. "
            + ("L'âge du décès est tiré dans cette loi pour chaque scénario (Profil)."
               if form.get('death_age_random') else
               "Le plan reste calculé jusqu'à l'âge de fin du Profil ; le Profil propose "
               "aussi, en mode expert, un âge tiré au hasard dans chaque scénario.")
        )
        for gap in [*LONGEVITY_GAPS, *([COUPLE_GAP] if couple else [])]:
            st.markdown(f"- {gap}")


def survival_chart(outlook, end):
    """Probabilité d'être (au moins un) en vie à chaque âge, âge de fin du plan marqué."""
    fig = go.Figure(go.Scatter(
        x=outlook.ages, y=outlook.alive, mode='lines', line={'color': PRIMARY},
        hovertemplate="%{x} ans : %{y:.0%}<extra></extra>",
    ))
    fig.add_vline(x=end, line_dash='dash', line_color='#888',
                  annotation_text=f"Fin du plan : {end} ans")
    fig.update_layout(showlegend=False, height=280, margin={'t': 24})
    fig.update_xaxes(title="Âge", range=[int(outlook.ages[0]), int(outlook.ages[-1])])
    fig.update_yaxes(title="Encore en vie", tickformat=".0%", range=[0, 1.02])
    return fig


def display_expert(plan, risk_aversion):
    """
    Mode expert : pour une durée et une aversion au risque choisies, la
    frontière efficiente des rendements nets et la répartition. Tout vient des
    entrées de l'optimisation du plan ; une autre aversion relance la même
    optimisation (rééchantillonnée de la même façon) sur cette seule durée.
    """
    net = plan.get('net_returns')
    constraints = plan.get('weight_constraints')
    if net is None or constraints is None:
        return
    with st.expander("Mode expert : frontière efficiente par durée"):
        durations = [int(h) for h in plan['weights_by_horizon'].columns]
        col1, col2 = st.columns(2)
        duration = col1.select_slider(
            "Durée de placement", durations, durations[len(durations) // 2],
            format_func=lambda h: f"{h} an" + ("s" if h > 1 else ""), key="expert_duration",
        )
        steps = RISK_AVERSION_STEPS
        default = risk_aversion if risk_aversion in steps else steps[len(steps) // 2]
        aversion = col2.select_slider(
            "Aversion au risque", steps, default, key="expert_aversion",
            format_func=lambda value: fr_amount(value, 1),
            help="Pour voir où une autre aversion placerait la répartition sur la "
                 "frontière. Le résultat de la projection garde l'aversion du panneau.",
        )
        catalog = load_placement_catalog(plan['placement_catalog'])
        try:
            frontier = efficient_frontier(net, duration, constraints, n_points=FRONTIER_POINTS)
            other = None
            if aversion != risk_aversion:
                other = portfolio_point(net, duration, allocation_for(
                    net, duration, constraints, aversion))
        except OptimizationError as error:
            st.warning(f"Calcul impossible pour {duration} ans : {error}")
            return
        chosen = portfolio_point(net, duration, plan['weights_by_horizon'][duration])
        st.plotly_chart(
            frontier_chart(frontier, chosen, placement_points(net, duration, catalog),
                           other=other, other_label=f"Aversion {fr_amount(aversion, 1)}"),
            use_container_width=True, config=PLOTLY_CONFIG,
        )
        st.caption(
            f"Votre répartition à {duration} an(s) : rendement net attendu "
            f"{fr_percent(chosen[0])} par an, volatilité {fr_percent(chosen[1])} par an."
            + ("" if other is None else
               f" Avec une aversion de {fr_amount(aversion, 1)} : {fr_percent(other[0])} "
               f"par an, volatilité {fr_percent(other[1])}.")
        )
        st.caption(
            "Rendements nets de frais et d'impôts, annualisés sur la durée ; volatilité : "
            "écart-type de ce rendement entre les scénarios du calcul. Un placement seul "
            "peut se trouver au-dessus de la frontière : la frontière respecte les plafonds "
            "des enveloppes, un placement seul les ignorerait. Un placement à frais d'entrée "
            "élevés (les SCPI, environ 8 %) a un rendement négatif sur une courte durée : "
            "revendu tôt, il ne rembourse pas ses frais."
        )
        omitted = FRONTIER_POINTS - len(frontier)
        if omitted > 0:
            st.caption(f"{omitted} point(s) de la frontière omis : le solveur ne les atteint "
                       "pas sous les plafonds des enveloppes.")
        st.caption(
            "Chaque répartition est la moyenne des optimisations de plusieurs paquets de "
            "scénarios : elle peut se trouver un peu sous la frontière, estimée sur tous "
            "les scénarios. Elle renonce à un optimum fragile pour une répartition stable."
        )


def allocation_for(net, horizon, constraints, risk_aversion):
    """Répartition d'une durée pour une aversion donnée, rééchantillonnée comme le plan."""
    n_batches = resampling_batches(len(net.scenario_ids))
    if n_batches is None:
        allocation = optimize_horizon(net, horizon, constraints, risk_aversion=risk_aversion)
    else:
        allocation = optimize_horizon_resampled(
            net, horizon, constraints, n_batches=n_batches, risk_aversion=risk_aversion)
    return allocation.weights


def portfolio_point(net, horizon, weights):
    """Rendement net annualisé attendu et volatilité d'une répartition."""
    mean, cov = net_return_moments(net, horizon)
    w = weights.reindex(mean.index).fillna(0.0).to_numpy()
    variance = float(w @ cov.to_numpy() @ w)
    return float(w @ mean.to_numpy()), max(variance, 0.0) ** 0.5


def placement_points(net, horizon, catalog):
    """Rendement attendu et volatilité de chaque placement seul, par libellé."""
    mean, cov = net_return_moments(net, horizon)
    return pd.DataFrame({
        'label': [catalog.placement(pid)['label'] for pid in mean.index],
        'return': mean.to_numpy(),
        'volatility': [max(float(cov.loc[pid, pid]), 0.0) ** 0.5 for pid in mean.index],
    })


def frontier_chart(frontier, chosen, placements, other=None, other_label=None):
    """
    Frontière, placements seuls et répartition retenue, en % par an ; ``other``
    marque la répartition d'une autre aversion au risque.
    """
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=frontier['volatility'] * 100, y=frontier['return'] * 100, mode='lines',
        name="Frontière efficiente", line={'color': LINE_STRONG, 'width': 2},
        hovertemplate="Volatilité %{x:.1f} %<br>Rendement %{y:.2f} %<extra></extra>",
    ))
    fig.add_trace(go.Scatter(
        x=placements['volatility'] * 100, y=placements['return'] * 100, mode='markers',
        name="Placements seuls", text=placements['label'],
        marker={'color': MUTED, 'size': 7},
        hovertemplate="%{text}<br>Volatilité %{x:.1f} %<br>Rendement %{y:.2f} %<extra></extra>",
    ))
    fig.add_trace(go.Scatter(
        x=[chosen[1] * 100], y=[chosen[0] * 100], mode='markers', name="Votre répartition",
        marker={'color': PRIMARY, 'size': 14, 'symbol': 'star'},
        hovertemplate="Votre répartition<br>Volatilité %{x:.1f} %<br>"
                      "Rendement %{y:.2f} %<extra></extra>",
    ))
    if other is not None:
        fig.add_trace(go.Scatter(
            x=[other[1] * 100], y=[other[0] * 100], mode='markers', name=other_label,
            marker={'color': TIMELINE_LINE, 'size': 13, 'symbol': 'diamond'},
            hovertemplate=f"{other_label}<br>Volatilité %{{x:.1f}} %<br>"
                          "Rendement %{y:.2f} %<extra></extra>",
        ))
    fig.update_xaxes(title="Volatilité (% par an)", ticksuffix=" %")
    fig.update_yaxes(title="Rendement net (% par an)", ticksuffix=" %")
    fig.update_layout(legend={'orientation': 'h', 'yanchor': 'top', 'y': -0.25, 'x': 0},
                      margin={'t': 8}, height=420)
    return fig


def contributions_source_text(total_contributions):
    """Dire d'où vient l'épargne qui alimente le plan : le budget du foyer."""
    return (f"Épargne : revenus moins impôt, loyer, crédits et dépenses, année par année "
            f"(budget du foyer) ; {fr_euros(total_contributions)} placés au total dans "
            "le plan.")


def waterfall_chart(waterfall):
    """
    Du capital de départ au patrimoine net, en barres horizontales : les
    libellés restent lisibles sur un téléphone. Valeurs de la cascade du plan,
    sans recalcul.
    """
    steps = waterfall.as_steps()
    fig = go.Figure(go.Waterfall(
        orientation='h',
        y=[label for label, _ in steps] + ["Patrimoine net"],
        x=[amount for _, amount in steps] + [waterfall.net_wealth],
        measure=["relative"] * len(steps) + ["total"],
        text=[fr_euros(amount) for _, amount in steps] + [fr_euros(waterfall.net_wealth)],
        textposition='auto',
        increasing={'marker': {'color': POSITIVE}},
        decreasing={'marker': {'color': NEGATIVE}},
        totals={'marker': {'color': PRIMARY}},
        connector={'line': {'color': LINE_STRONG, 'width': 1}},
        hovertemplate="%{x:,.0f} €<extra></extra>",
    ))
    fig.update_layout(showlegend=False, height=320, margin={'t': 8})
    fig.update_yaxes(autorange='reversed')
    fig.update_xaxes(ticksuffix=" €", tickformat=",.0f")
    return fig


def wealth_fan_chart(bands, paid=None, start_age=None, net_median=None, divorce_year=None):
    """
    Éventail du patrimoine par niveau de probabilité : bande claire 5–95 %,
    bande foncée 10–90 %, médiane en trait plein, et ce que l'utilisateur a
    versé, pour lire d'un coup d'œil ce que les marchés ajoutent.

    Les valeurs sont celles de ``wealth_bands`` et ``paid_in``, sans aucun
    recalcul. L'axe part de zéro quand aucune valeur n'est négative : un axe
    descendant sous zéro suggérait des pertes que la simulation ne contient pas.

    Args:
        bands: colonnes ``p5``, ``p10``, ``p50``, ``p90``, ``p95``, une ligne par année.
        paid: épargne existante et versements cumulés par année, ou ``None``.
        start_age: âge actuel ; l'axe se lit alors en âges, et non en années.
        net_median: médiane après impôt de sortie à l'horizon, marquée d'un
            losange, ou ``None``. Les bandes sont avant impôt de sortie.
        divorce_year: année d'un divorce, marquée d'un trait vertical, ou ``None``.
    """
    offset = 0 if start_age is None else int(start_age)
    years = bands.index + offset
    fig = go.Figure()

    def edge(column, label, fill=None, fillcolor=None):
        fig.add_scatter(
            x=years, y=bands[column], mode='lines', line={'width': 0},
            fill=fill, fillcolor=fillcolor, showlegend=False,
            hovertemplate="%{y:,.0f} €<extra>" + label + "</extra>",
        )

    edge('p95', '95 %')
    edge('p5', '5 %', fill='tonexty', fillcolor=_with_alpha(BAND_COLORS['5 %'], 0.55))
    edge('p90', '90 %')
    edge('p10', '10 %', fill='tonexty', fillcolor=_with_alpha(BAND_COLORS['10 %'], 0.55))
    fig.add_scatter(
        x=years, y=bands['p50'], name='Médiane', mode='lines',
        line={'color': BAND_COLORS['Médiane'], 'width': 3},
        hovertemplate="%{y:,.0f} €<extra>Médiane</extra>",
    )
    lowest = float(bands.to_numpy().min())
    if paid is not None:
        fig.add_scatter(
            x=paid.index + offset, y=paid, name="Ce que vous avez versé",
            mode='lines', line={'color': TIMELINE_LINE, 'width': 2, 'dash': 'dash'},
            hovertemplate="%{y:,.0f} €<extra>Versé</extra>",
        )
        lowest = min(lowest, float(paid.min()))
    if net_median is not None:
        fig.add_scatter(
            x=[years[-1]], y=[net_median], name="Médiane après impôt", mode='markers',
            marker={'symbol': 'diamond', 'size': 12, 'color': PRIMARY_DARK},
            hovertemplate="%{y:,.0f} €<extra>Après impôt</extra>",
        )
        lowest = min(lowest, float(net_median))
    fig.update_layout(
        xaxis_title="Âge" if start_age is not None else "Année", yaxis_title=None,
        hovermode='x unified',
        legend={'orientation': 'h', 'yanchor': 'bottom', 'y': 1.02, 'x': 0},
    )
    fig.update_yaxes(ticksuffix=" €", tickformat=",.0f")
    if lowest >= 0:
        fig.update_yaxes(rangemode='nonnegative')
    if divorce_year is not None:
        fig.add_vline(x=divorce_year + offset, line={'color': MUTED, 'width': 1.5, 'dash': 'dot'},
                      annotation_text="Divorce", annotation_position="top left")
    return fig


def _with_alpha(hex_color, alpha):
    """``#RRGGBB`` en ``rgba(r, g, b, alpha)``, pour remplir une bande."""
    red, green, blue = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return f"rgba({red}, {green}, {blue}, {alpha})"


def band_chart(bands, colors):
    """
    Courbes par niveau de probabilité, une couleur par courbe : les bornes
    extrêmes en clair, la médiane en trait plein marine.
    """
    palette = colors if isinstance(colors, dict) else dict(zip(bands.columns, colors, strict=True))
    fig = go.Figure()
    for column in bands.columns:
        median = column == 'Médiane'
        fig.add_scatter(
            x=bands.index, y=bands[column], name=column, mode='lines',
            line={'color': palette[column], 'width': 2.5 if median else 1.5,
                  'dash': None if median else 'dot'},
            hovertemplate="%{y:,.0f} €<extra>" + column + "</extra>",
        )
    fig.update_layout(xaxis_title="Année", yaxis_title="€", hovermode='x unified')
    return fig


def display_capital_timeline(timeline, available_savings):
    """
    Chronologie du capital constitué : le stock d'euros que les flux certains
    (épargne, projets) accumulent, découpé en tranches horizontales pour
    l'optimisation. Sans rendement ni scénario économique.
    """
    st.markdown("### Votre épargne cumulée, projets déduits")
    capital = timeline['capital']
    fig = go.Figure()
    layers = timeline['layers']
    if layers is not None:
        longest = max(1, max(t.duration for t in timeline['tranches']))
        for k, tranche in enumerate(timeline['tranches']):
            # Une couleur par durée de placement : clair pour le court terme,
            # foncé pour le long terme ; la durée s'affiche au survol.
            group = (f"Placée {tranche.duration} an(s)" if tranche.duration > 0
                     else "Arrive à l'horizon, non placée")
            color = sample_colorscale(TRANCHE_SCALE, 1 - tranche.duration / longest)[0]
            fig.add_bar(x=capital.index, y=layers[k], name=group, showlegend=False,
                        marker_color=color,
                        hovertemplate="%{y:,.0f} €<extra>" + tranche_label(tranche) + "</extra>")
    fig.add_scatter(x=capital.index, y=capital, mode='lines+markers', name="Épargne cumulée",
                    line={'color': TIMELINE_LINE, 'width': 2.5}, marker={'size': 5})
    fig.update_layout(barmode='stack', bargap=0.05, xaxis_title="Année", yaxis_title="€")
    st.plotly_chart(fig, use_container_width=True, config=PLOTLY_CONFIG)
    start = ("l'épargne déjà disponible saisie" if available_savings is not None
             else "0 € d'épargne déjà disponible (non saisie, page Projets)")
    if timeline.get('unit') == 'today':
        how = ("En euros d'aujourd'hui, sans autre rendement que l'inflation : l'épargne "
               "s'ajoute, les projets et les années de retraite qui puisent dans le capital "
               "se retranchent. Chaque bande reste placée jusqu'à son retrait ou la fin de "
               "la projection, et doit au moins suivre l'inflation")
    else:
        how = ("Sans rendement : l'épargne s'ajoute, les projets se retranchent. Chaque "
               "bande reste placée jusqu'à son projet ou la retraite")
    st.caption(f"{how} (foncée : longtemps ; claire : peu de temps). Départ : {start}.")
    if timeline['reason'] is not None:
        st.warning(f"La courbe ne se découpe pas en tranches : {timeline['reason']}")


def display_budget(budget):
    """Afficher le budget du foyer et son épargne libre."""
    st.markdown("### Budget du foyer")
    table = budget['table'].rename(columns={
        'salaries': 'Revenus d\'activité', 'pensions': 'Pensions', 'income_tax': 'Impôt',
        'rent': 'Loyer', 'loan_payments': 'Annuités', 'expenses': 'Dépenses',
        'rental_income': 'Loyers encaissés', 'property_charges': 'Charges des biens',
        'rental_social_tax': 'Prélèvements sociaux (loyers)', 'down_payments': 'Apports',
        'free_savings': 'Épargne libre', 'care_home_reduction': 'Réduction Ehpad',
        'child_support': 'Pension alimentaire',
    })
    indicators = budget.get('indicators')
    if indicators is not None:
        col1, col2, col3, col4 = st.columns(4)
        col1.metric("Revenus sur l'horizon", fr_euros(indicators['total_income']))
        col2.metric("Impôts sur l'horizon", fr_euros(indicators['total_income_tax']),
                    help="Impôt sur le revenu et prélèvements sociaux sur les loyers.")
        if indicators['max_debt_ratio'] is not None:
            col3.metric("Taux d'endettement maximal",
                        fr_percent(indicators['max_debt_ratio'], 1),
                        help="Loyer et annuités rapportés aux revenus d'activité et pensions.")
        else:
            col3.caption(f"Taux d'endettement non calculé : {indicators['debt_ratio_reason']}.")
        col4.metric("Épargne libre minimale", fr_euros(indicators['min_free_savings']),
                    help=f"Atteinte l'année {indicators['min_free_savings_year']}. "
                         "Négative, le foyer puise dans son capital.")
    st.plotly_chart(free_savings_chart(table['Épargne libre']), use_container_width=True,
                    config=PLOTLY_CONFIG)
    st.caption(
        "Épargne libre : ce qui reste chaque année après impôt, loyer, crédits et "
        "dépenses. Négative, elle est prise sur votre épargne. Montants en euros de "
        "chaque année : vos revenus, dépenses et loyers saisis en euros d'aujourd'hui "
        "suivent l'inflation des hypothèses ; les annuités de crédit restent fixes."
    )
    if 'property_equity' in budget:
        st.markdown("Valeur nette des biens loués selon les scénarios immobiliers : valeur "
                    "moins capital restant dû, avant frais et impôt de revente")
        st.plotly_chart(band_chart(budget['property_equity'].rename(columns={
            'p5': '5 % des scénarios', 'median': 'Médiane', 'p95': '95 % des scénarios',
        }), SCENARIO_BAND_COLORS), use_container_width=True, config=PLOTLY_CONFIG)
    if 'home_equity' in budget:
        st.markdown("Valeur nette de votre résidence principale selon les scénarios "
                    "immobiliers : valeur moins capital restant dû, avant frais de revente")
        st.plotly_chart(band_chart(budget['home_equity'].rename(columns={
            'p5': '5 % des scénarios', 'median': 'Médiane', 'p95': '95 % des scénarios',
        }), SCENARIO_BAND_COLORS), use_container_width=True, config=PLOTLY_CONFIG)
    care = table['Réduction Ehpad']
    if care.sum() > 0:
        st.caption(
            f"Réduction d'impôt pour frais d'Ehpad : {fr_euros(care.sum())} sur le séjour, "
            "en euros de chaque année, déjà déduits de l'impôt (colonne « Réduction Ehpad »)."
        )
    else:
        table = table.drop(columns='Réduction Ehpad')
    st.dataframe(table.rename_axis("Année").style.format(fr_amount),
                 use_container_width=True)
    with st.expander("Limites connues du budget"):
        for gap in budget['known_gaps']:
            st.markdown(f"- {gap}")


def free_savings_chart(free_savings):
    """Épargne libre année par année, axe en euros au format français."""
    fig = go.Figure(go.Scatter(
        x=free_savings.index, y=free_savings, mode='lines', line={'color': PRIMARY},
        hovertemplate="Année %{x} : %{y:,.0f} €<extra></extra>",
    ))
    fig.update_layout(showlegend=False, height=280, margin={'t': 8})
    fig.update_xaxes(title="Année")
    fig.update_yaxes(ticksuffix=" €", tickformat=",.0f")
    return fig


def display_real_values(results, catalog):
    """
    Chaque placement face à l'inflation : ce que deviennent 1 000 €
    d'aujourd'hui, net de frais et d'impôts, en euros d'aujourd'hui.
    """
    plan = results['plan']
    net = plan['net_returns']
    st.markdown("### Face à l'inflation")
    durations = list(net.horizons)
    if len(durations) > 1:
        horizon = st.select_slider("Durée de placement", options=durations,
                                   value=durations[-1], key="real_values_horizon",
                                   format_func=lambda n: f"{n} an" if n == 1 else f"{n} ans")
    else:
        horizon = durations[0]
    values = real_values(net, results['scenarios']['scenarios'], horizon)
    labels = {pid: catalog.placement(pid)['label'] for pid in net.placement_ids}
    st.dataframe(real_values_table(values, labels), use_container_width=True, hide_index=True)
    st.caption(
        f"1 000 € d'aujourd'hui placés en une fois pendant {horizon} an(s), puis retirés : "
        "valeur nette de frais et d'impôts (à la fiscalité de votre plan), corrigée de "
        "l'inflation de chaque scénario. L'argent non placé ne rapporte rien et perd ce "
        "que l'inflation lui prend."
    )


def display_risk_floors(plan, inputs):
    """Durées dont l'aversion est relevée par la prudence liée à la retraite (ADR 0006)."""
    raised = [f for f in plan.get('risk_aversion_by_horizon', {}).values() if f.raised]
    if not raised:
        return
    profile = retirement_profile_labels().get(inputs.get('retirement_profile'), "")
    parts = [f"{fr_amount(f.risk_aversion, 1)} à {f.horizon} an(s)" for f in raised]
    st.caption(
        f"Prudence de l'épargne retraite ({profile}) : aversion relevée de "
        f"{fr_amount(inputs['risk_aversion'], 1)} à {', '.join(parts)}, pour placer au "
        "moins la part de placements peu risqués que prévoit la gestion pilotée du PER."
    )


def display_funding(funding, age):
    """Financement de chaque retrait : montant, part des scénarios où il suffit."""
    st.markdown("### Financement de vos projets")
    table = pd.DataFrame({
        'Quand': funding['year'].map(lambda n: when(n, age)),
        'Motif': funding['reason'],
        'Montant retiré': funding['amount'].map(fr_euros),
        'Financé dans': funding['funded_share'].map(lambda v: f"{fr_percent(v, 0)} des scénarios"),
        'Surplus médian': funding['median_surplus'].map(fr_euros),
    })
    if funding['required'].notna().any():
        table.insert(4, 'Exigé', funding['required'].map(
            lambda v: "—" if pd.isna(v) else fr_percent(v, 0)))
    st.dataframe(table, use_container_width=True, hide_index=True)
    for row in funding[funding['reached'].eq(False)].itertuples():
        st.warning(
            f"{row.reason} ({when(row.year, age)}) : {fr_percent(row.required, 0)} exigés, "
            f"mais même le placement le plus prudent ne finance ce retrait que dans "
            f"{fr_percent(row.best_share, 0)} des scénarios au mieux. Réduisez le montant, "
            "repoussez la date ou ajoutez de l'épargne disponible."
        )
    st.caption(
        "Montant retiré : le projet moins l'épargne de l'année. L'argent mis de côté "
        "pour le projet est vendu, impôt payé ; ce qui reste est replacé, ce qui manque "
        "est pris sur le reste de votre épargne. Montants en euros de l'année du retrait : "
        "le coût saisi en euros d'aujourd'hui suit l'inflation des hypothèses, sauf les "
        "annuités d'un crédit, fixes."
    )


def placement_colors(catalog):
    """Couleur de chaque placement, par son libellé, dans l'ordre du catalogue."""
    return {catalog.placement(pid)['label']: PLACEMENT_COLORS[k % len(PLACEMENT_COLORS)]
            for k, pid in enumerate(catalog.placement_ids)}


def display_tranche_plan(plan, catalog):
    """
    Afficher le plan par tranches : d'abord où placer l'épargne cette année,
    puis son évolution année par année, enfin les poids par durée.
    """
    labels = {pid: catalog.placement(pid)['label'] for pid in catalog.placement_ids}
    colors = placement_colors(catalog)
    amounts = plan['amounts'].rename(columns=labels)
    # Seuls les placements qui reçoivent de l'argent figurent dans les graphiques :
    # au moins un euro une année, pour écarter les restes numériques de l'optimiseur.
    amounts = amounts.loc[:, (amounts >= 1.0).any()]

    st.markdown("### Où placer votre épargne aujourd'hui")
    today = amounts.iloc[0]
    today = today[today >= 1.0].sort_values()
    if today.empty:
        st.caption("Rien n'est placé cette année : votre épargne n'arrive qu'à l'horizon.")
    else:
        st.plotly_chart(today_allocation_chart(today, colors), use_container_width=True,
                        config=PLOTLY_CONFIG)
        st.caption(f"Répartition de l'année 0, {fr_euros(today.sum())} placés. Elle change "
                   "chaque année à mesure que vos projets et la retraite se rapprochent.")
    if plan['constraints_explanation']:
        st.caption(f"Plafonds pris en compte : {plan['constraints_explanation'].strip()}")

    st.markdown("### Où va votre épargne, année par année")
    long_form = amounts.reset_index().melt(
        id_vars='year', var_name='Placement', value_name='Montant (€)'
    )
    fig = px.area(long_form, x='year', y='Montant (€)', color='Placement',
                  color_discrete_map=colors, labels={'year': 'Année', 'Placement': ''})
    fig.update_layout(legend={'orientation': 'h', 'yanchor': 'top', 'y': -0.2, 'x': 0})
    fig.update_yaxes(title=None, ticksuffix=" €", tickformat=",.0f")
    st.plotly_chart(fig, use_container_width=True, config=PLOTLY_CONFIG)
    if plan['unplaced'].any():
        st.caption(
            f"{fr_euros(plan['unplaced'].max())} n'arrivent qu'à l'horizon et ne sont pas placés."
        )
    capital = plan['capital']
    low = min(range(len(capital)), key=capital.__getitem__)
    st.caption(
        f"Épargne cumulée avec vos projets, hors rendement : au plus bas, "
        f"{fr_euros(capital[low])} l'année {low}."
    )
    with st.expander("Répartition selon la durée de placement"):
        weights = plan['weights_by_horizon'].rename(index=labels)
        weights = weights.loc[(weights >= 0.005).any(axis=1)]
        st.caption("Chaque euro est placé selon la durée qui le sépare de son retrait, "
                   "projet ou retraite : une ligne par durée, en années.")
        st.plotly_chart(horizon_weights_chart(weights), use_container_width=True,
                        config=PLOTLY_CONFIG)


def today_allocation_chart(today, colors):
    """Barres horizontales : part et montant de chaque placement retenu cette année."""
    total = float(today.sum())
    fig = go.Figure(go.Bar(
        orientation='h', y=list(today.index), x=list(today.values),
        marker={'color': [colors.get(label, PRIMARY) for label in today.index]},
        text=[f"{fr_percent(v / total, 0)} · {fr_euros(v)}" for v in today.values],
        textposition='auto', hovertemplate="%{y} : %{x:,.0f} €<extra></extra>",
    ))
    fig.update_layout(showlegend=False, height=60 + 44 * len(today), margin={'t': 8})
    fig.update_xaxes(visible=False)
    return fig


def horizon_weights_chart(weights):
    """
    Carte de chaleur des poids : une ligne par durée, une colonne par placement.
    Peu de colonnes, donc des cases lisibles sur un téléphone, même avec vingt durées.
    """
    table = weights.T
    columns = [textwrap.fill(label, 14).replace("\n", "<br>") for label in table.columns]
    fig = go.Figure(go.Heatmap(
        z=table.to_numpy() * 100, x=columns, y=[str(d) for d in table.index],
        zmin=0, zmax=100, colorscale=[[0, "#FFFFFF"], [1, PRIMARY]], showscale=False,
        text=[[fr_percent(v, 0) if v >= 0.005 else "" for v in row]
              for row in table.to_numpy()],
        texttemplate="%{text}", textfont={'size': 11},
        hovertemplate="Durée %{y} ans : %{text}<extra></extra>", xgap=2, ygap=2,
    ))
    fig.update_layout(height=120 + 24 * len(table), margin={'t': 8})
    fig.update_xaxes(side='top', tickfont={'size': 10})
    fig.update_yaxes(title="Durée de placement (années)", type='category', autorange='reversed')
    return fig


def render_cards(kind, items, title, details):
    """
    Une carte par élément saisi : son nom, ses valeurs en une ligne, et les
    boutons Modifier (le formulaire d'ajout se remplit avec ses valeurs) et
    Supprimer.
    """
    for k, item in enumerate(items):
        with st.container(border=True, key=f"fy_card_{kind}_{k}"):
            st.markdown(f"**{title(item)}**")
            st.caption(details(item))
            with st.container(horizontal=True):
                edit = st.button("Modifier", key=f"edit_{kind}_{k}")
                remove = st.button("Supprimer", key=f"remove_{kind}_{k}")
        if edit:
            st.session_state.editing = {'kind': kind, 'index': k}
            st.session_state.edit_seq = st.session_state.get('edit_seq', 0) + 1
            st.rerun()
        if remove:
            items.pop(k)
            st.session_state.editing = None
            st.rerun()


def editing(kind, items):
    """L'élément en cours de modification pour cette liste, ou ``None``."""
    current = st.session_state.get('editing')
    if not current or current['kind'] != kind or current['index'] >= len(items):
        return None
    return items[current['index']]


def edit_key(base):
    """
    Clé d'un champ de formulaire : elle change à chaque « Modifier », pour que le
    champ reprenne la valeur de l'élément modifié au lieu de la saisie précédente.
    """
    seq = st.session_state.get('edit_seq', 0)
    return f"{base}_e{seq}" if seq else base


def save_item(kind, items, row):
    """Ajouter ``row``, ou remplacer l'élément en cours de modification."""
    if editing(kind, items) is None:
        items.append(row)
    else:
        items[st.session_state.editing['index']] = row
        st.session_state.editing = None
    st.rerun()


def edit_banner(kind, items, label):
    """Titre du formulaire : ajout, ou modification avec un bouton pour l'annuler."""
    item = editing(kind, items)
    if item is None:
        return
    with st.container(key="fy_edit_banner"):
        st.info(f"Modification de « {label(item)} » : changez les champs ci-dessous, "
                "puis enregistrez.")
    # Le formulaire est sous la liste, parfois loin : on l'amène à l'écran. Le
    # numéro de la modification relance le script à chaque « Modifier ».
    components.html(
        "<script>const e = window.parent.document.querySelector('.st-key-fy_edit_banner');"
        "if (e) e.scrollIntoView({block: 'start', behavior: 'smooth'});</script>"
        f"<!-- {st.session_state.get('edit_seq', 0)} -->",
        height=0,
    )
    if st.button("Annuler la modification", key=f"cancel_{kind}"):
        st.session_state.editing = None
        st.rerun()


def _join(parts):
    return " · ".join(part for part in parts if part)


def when(years_from_now, age=None):
    """
    Une année comptée depuis aujourd'hui, traduite en année civile et, si l'âge
    est connu, en âge : 3 donne « 2029, à 43 ans ».
    """
    if age is None and st.session_state.get('form'):
        age = st.session_state.form.get('age')
    year = date.today().year + int(years_from_now)
    return str(year) if age is None else f"{year}, à {int(age) + int(years_from_now)} ans"


def years_hint():
    """Rappel sous un formulaire : à quoi correspond l'année 0 des champs « dans n ans »."""
    st.caption(f"Les années se comptent depuis aujourd'hui : 0 = {when(0)}, 5 = {when(5)}.")


def _budget_with_loans():
    budget = st.session_state.budget
    if budget is None:
        return None
    return {**budget, 'loans': st.session_state.loans,
            'properties': st.session_state.properties,
            'work_changes': st.session_state.work_changes,
            'divorce': st.session_state.divorce,
            'rental_regime': st.session_state.rental_regime}


def independence_inputs():
    """Ce que la page Indépendance lit de la saisie ; ``None`` sans profil ou sans budget."""
    form, budget = st.session_state.form, _budget_with_loans()
    if form is None or budget is None:
        return None
    return independence_page.IndependenceInputs(
        form=form, budget=budget, holdings=st.session_state.holdings,
        projects=build_projects(st.session_state.projects),
        available_savings=st.session_state.available_savings,
        risk_aversion=risk_aversion(st.session_state.risk)[0],
        retirement_profile=(st.session_state.risk or {}).get('retirement_profile'),
        num_scenarios=st.session_state.num_scenarios, catalog_id=st.session_state.catalog_id,
        fingerprint=inputs_fingerprint(),
    )


def inputs_fingerprint():
    """
    Empreinte de tout ce qui entre dans le calcul : la saisie, telle qu'on la
    télécharge, et les réglages du panneau. Un résultat garde celle de sa saisie.
    """
    settings = {key: st.session_state.get(key) for key in CALC_SETTINGS}
    link = st.session_state.get('family_link')
    if link is not None and link['counted']:
        # Une vue comptée entre dans le calcul : la retirer rend le résultat périmé.
        settings['family_view'] = link['json']
        settings['family_from_parents'] = link['from_parents']
    # Le carbone n'entre pas dans la projection (ADR 0011) : y répondre ne rend
    # aucun résultat périmé.
    state = {**{key: st.session_state.get(key) for key in SAVED_KEYS}, 'carbon': None}
    state['projects'] = [{k: v for k, v in project.items() if k != 'carbon'}
                         for project in state['projects'] or []]
    return dump_inputs(state) + json.dumps(settings, sort_keys=True)


def run_analysis(form):
    """
    Lancer le calcul pour la saisie enregistrée ; afficher l'erreur s'il échoue.
    Le résultat garde la saisie qui l'a produit : affiché après une
    modification, il se lit avec ses propres hypothèses, pas avec les nouvelles.
    """
    inputs = {
        'fingerprint': inputs_fingerprint(),
        'form': copy.deepcopy(form),
        'risk_aversion': risk_aversion(st.session_state.risk)[0],
        'retirement_profile': (st.session_state.risk or {}).get('retirement_profile'),
        'available_savings': st.session_state.available_savings,
        'budget': copy.deepcopy(_budget_with_loans()),
    }
    try:
        inflows, scenario_years, link_info = family_inflow(form)
        results = project(form, inputs['budget'], inputs['risk_aversion'],
                          inputs['retirement_profile'], scenario_inflows=inflows,
                          scenario_years=scenario_years)
        return results | {'inputs': inputs, 'family_link': link_info}
    except (ValueError, NotImplementedError) as error:
        st.error(f"Calcul impossible : {error}")
        return None


def family_inflow(form):
    """
    Sommes d'une vue associée et comptée (ADR 0009) : héritage reçu et reste à
    charge payé, scénario par scénario, la durée commune des scénarios et ce qu'en
    dira l'écran. Sans vue comptée : rien, scénarios de la seule projection.
    """
    link = st.session_state.get('family_link')
    if link is None or not link['counted']:
        return None, None, None
    view = link['view']
    if st.session_state.num_scenarios != len(view.scenario_ids):
        raise ValueError(
            f"La vue de votre proche porte sur {len(view.scenario_ids)} scénarios, ce "
            f"calcul sur {st.session_state.num_scenarios} : réglez le nombre de scénarios "
            f"du panneau sur {len(view.scenario_ids)}, ou ne comptez pas la vue."
        )
    check_view(view, num_scenarios=st.session_state.num_scenarios,
               catalog_id=st.session_state.catalog_id, today=date.today())
    end = form.get('death_age') or form['retirement_age']
    flows, info = family_flows(view, int(end) - int(form['age']),
                               from_parents=link['from_parents'])
    return flows, FAMILY_SCENARIO_YEARS, {**info, 'from_parents': link['from_parents']}


def project(form, budget, risk_aversion, retirement_profile=None, macro_scenario=None,
            scenario_inflows=None, scenario_years=None, care_home_until_end=False,
            shortfall_years=False, projects=None):
    """
    La projection d'un profil, d'un budget et d'une aversion, avec le reste de la
    saisie ; ``scenario_inflows`` (héritage attendu, scénario par scénario),
    ``scenario_years`` (durée commune des scénarios) et ``care_home_until_end``
    (séjour en Ehpad jusqu'au décès, vue partagée) pour une projection associée
    (ADR 0009). ``projects`` remplace les projets saisis (« Et si… »).
    """
    # Le revenu du profil est celui du budget, l'année 0 : il n'est saisi qu'une fois.
    income = sum(float(e['taxable_income']) for e in budget['earners'])
    profile_config = build_profile_config({**form, 'annual_income': income,
                                           'holdings': st.session_state.holdings})
    return run_projection(
        profile_config,
        num_scenarios=st.session_state.num_scenarios,
        catalog_id=st.session_state.catalog_id,
        risk_aversion=risk_aversion,
        retirement_profile=retirement_profile,
        couple=form['couple'],
        projects=build_projects(st.session_state.projects if projects is None else projects),
        available_savings=st.session_state.available_savings,
        budget=budget,
        macro_scenario=macro_scenario,
        scenario_years=scenario_years,
        care_home_until_end=care_home_until_end,
        shortfall_years=shortfall_years,
        scenario_inflows=scenario_inflows,
    )


# « Et si… » : une hypothèse changée à la fois, sur une copie de la saisie.
WHAT_IFS = {
    'spend_less': "Je dépense 100 € de moins par mois",
    'retire_later': "Je pars à la retraite 2 ans plus tard",
    'less_risk': "Je prends moins de risque (aversion doublée)",
    'more_risk': "Je prends plus de risque (aversion divisée par deux)",
    'no_glide': "Sans prudence liée à la retraite",
    'no_divorce': "Sans le divorce",
}
# Scénarios macro (chantier GSE, phase C) : même saisie, autre économie. Un
# facteur est décalé, les autres suivent par la corrélation des chocs.
MACRO_PREFIX = 'macro:'
MACRO_SCENARIOS = {s.id: s for s in load_macro_scenarios()}
WHAT_IFS.update({f"{MACRO_PREFIX}{s.id}": f"Économie : {s.label.lower()}"
                 for s in MACRO_SCENARIOS.values()})


def macro_scenario_of(what_if):
    """Le scénario macro d'une hypothèse « Et si… », ``None`` si elle porte sur la saisie."""
    if not what_if.startswith(MACRO_PREFIX):
        return None
    return MACRO_SCENARIOS[what_if.removeprefix(MACRO_PREFIX)]


# « Sans le projet X » : proposé pour chaque projet dont le carbone est renseigné,
# pour lire ensemble son effet en euros et en CO₂.
PROJECT_PREFIX = 'project:'


def removed_project(what_if):
    """Position du projet retiré par une hypothèse, ``None`` si elle n'en retire aucun."""
    if not what_if.startswith(PROJECT_PREFIX):
        return None
    return int(what_if.removeprefix(PROJECT_PREFIX))


def what_if_labels():
    """Libellé de chaque hypothèse : les générales, puis une par projet au carbone renseigné."""
    labels = dict(WHAT_IFS)
    if st.session_state.carbon is not None and carbon_factors() is not None:
        labels |= {f"{PROJECT_PREFIX}{k}": f"Sans le projet « {row['name']} »"
                   for k, row in enumerate(st.session_state.projects) if row.get('carbon')}
    return labels


def apply_what_if(what_if, form, budget, risk_aversion, retirement_profile=None):
    """
    Copie de la saisie avec une seule hypothèse changée ; la saisie d'origine
    n'est pas touchée. Rend ``(form, budget, risk_aversion, retirement_profile)``.
    """
    form, budget = copy.deepcopy(form), copy.deepcopy(budget)
    if what_if == 'spend_less':
        budget['current_expenses'] = max(float(budget['current_expenses']) - 1_200.0, 0.0)
    elif what_if == 'retire_later':
        form['retirement_age'] = int(form['retirement_age']) + 2
        for earner in budget['earners']:
            if earner.get('retirement_year') is not None:
                earner['retirement_year'] = int(earner['retirement_year']) + 2
    elif what_if == 'less_risk':
        risk_aversion = min(risk_aversion * 2, RISK_AVERSION_STEPS[-1])
    elif what_if == 'more_risk':
        risk_aversion = max(risk_aversion / 2, RISK_AVERSION_STEPS[0])
    elif what_if == 'no_glide':
        retirement_profile = None
    elif what_if == 'no_divorce':
        budget['divorce'] = None
    elif macro_scenario_of(what_if) is not None or removed_project(what_if) is not None:
        pass  # L'économie, ou la liste des projets, change : pas ces quatre valeurs.
    else:
        raise ValueError(f"Hypothèse inconnue : {what_if!r}. Choisissez parmi {list(WHAT_IFS)}.")
    return form, budget, risk_aversion, retirement_profile


def display_what_if(results):
    """Comparer le calcul affiché à la même saisie avec une hypothèse changée."""
    st.caption("Une seule hypothèse change, sur une copie de votre saisie.")
    what_ifs = what_if_labels()
    choices = [k for k in what_ifs
               if (k != 'no_glide' or results['inputs'].get('retirement_profile'))
               and (k != 'no_divorce' or results.get('divorce') is not None)]
    what_if = st.radio("Hypothèse", choices, format_func=what_ifs.get,
                       key="what_if_choice", label_visibility="collapsed")
    if is_stale(results):
        st.info("Votre saisie a changé depuis ce calcul : recalculez d'abord, puis "
                "comparez.")
        return
    inputs = results['inputs']
    stored = st.session_state.get('what_if')
    if stored and (stored['fingerprint'] != inputs['fingerprint']
                   or stored['what_if'] != what_if):
        stored = None
    if stored is None and st.button("Comparer", type="primary", key="what_if_run"):
        form, budget, aversion, profile = apply_what_if(
            what_if, inputs['form'], inputs['budget'], inputs['risk_aversion'],
            inputs.get('retirement_profile'))
        try:
            with st.spinner("Calcul de l'hypothèse en cours..."):
                # Même vue associée que le calcul affiché, recomptée pour l'hypothèse.
                inflows, years, _ = family_inflow(form)
                removed = removed_project(what_if)
                projects = None if removed is None else [
                    row for k, row in enumerate(st.session_state.projects) if k != removed]
                other = project(form, budget, aversion, profile, macro_scenario_of(what_if),
                                scenario_inflows=inflows, scenario_years=years,
                                projects=projects)
        except (ValueError, NotImplementedError) as error:
            st.error(f"Calcul impossible avec cette hypothèse : {error}")
            return
        stored = {'fingerprint': inputs['fingerprint'], 'what_if': what_if,
                  'results': other, 'age': int(form['age'])}
        st.session_state.what_if = stored
    if stored is None:
        return
    other = stored['results']
    age = int(inputs['form']['age'])
    unit = display_unit()
    st.caption(f"Montants en {UNITS[unit].lower()}, comme le résultat principal.")
    scenario = macro_scenario_of(what_if)
    if scenario is not None:
        st.caption(f"{scenario.label} : {scenario.effect} Les autres grandeurs suivent par "
                   "les corrélations du modèle ; c'est un « et si », pas une prévision.")
    label = what_ifs[what_if]
    st.markdown(what_if_table(results, other, age, label, unit), unsafe_allow_html=True)
    removed = removed_project(what_if)
    if removed is not None:
        try:
            st.markdown(carbon_page.what_if_carbon(
                st.session_state.carbon, st.session_state.projects, removed,
                horizon=results['plan']['horizon'], factors=carbon_factors()))
        except ValueError as error:
            st.error(f"Budget carbone impossible à calculer : {error}")
    st.plotly_chart(what_if_chart(in_unit(results, unit)['wealth_bands'],
                                  in_unit(other, unit)['wealth_bands'], age,
                                  label),
                    use_container_width=True, config=PLOTLY_CONFIG)
    st.caption("Courbes : médiane et 9 scénarios sur 10, avant impôt de sortie. Tableau : "
               "à l'horizon de chaque calcul, après impôt de sortie.")
    if other['plan']['horizon'] == results['plan']['horizon']:
        st.caption("Même horizon, mêmes scénarios économiques (graine fixe) : l'écart vient "
                   "de l'hypothèse, pas du hasard des tirages.")
    else:
        st.caption("L'horizon change : les scénarios économiques sont tirés à nouveau sur la "
                   "nouvelle durée, et une partie de l'écart vient de ces tirages.")


def what_if_table(base, other, age, label, unit=DEFAULT_UNIT):
    """Médiane, fourchette et rendement des deux calculs, et l'écart de médiane."""
    def column(results):
        plan = results['plan']
        statistics = in_unit(results, unit)['statistics']
        irr = plan['internal_rate_of_return']['median']
        return [f"{age + plan['horizon']} ans", fr_euros(statistics['median_terminal_wealth']),
                f"{fr_euros(statistics['percentiles']['5'])} à "
                f"{fr_euros(statistics['percentiles']['95'])}",
                "" if irr is None else f"{fr_percent(irr)} par an"]

    gap = (in_unit(other, unit)['statistics']['median_terminal_wealth']
           - in_unit(base, unit)['statistics']['median_terminal_wealth'])
    rows = ["Horizon", "Patrimoine net médian", "9 scénarios sur 10",
            "Rendement net, avant inflation"]
    table = pd.DataFrame({"Votre calcul": column(base), label: column(other)}, index=rows)
    return (table.to_html(classes="fy-compare", border=0)
            + f"<p><b>Écart de médiane : {'+' if gap >= 0 else '−'}"
            f"{fr_euros(abs(gap))}</b></p>")


def what_if_chart(base, other, age, label):
    """Médianes et bandes 5–95 % des deux calculs, par âge."""
    fig = go.Figure()
    for bands, name, color in ((base, "Votre calcul", PRIMARY), (other, label, TIMELINE_LINE)):
        ages = bands.index + age
        fig.add_scatter(x=ages, y=bands['p95'], mode='lines', line={'width': 0},
                        showlegend=False, hoverinfo='skip')
        fig.add_scatter(x=ages, y=bands['p5'], mode='lines', line={'width': 0},
                        fill='tonexty', fillcolor=_with_alpha(color, 0.15), showlegend=False,
                        hoverinfo='skip')
        fig.add_scatter(x=ages, y=bands['p50'], mode='lines', name=name,
                        line={'color': color, 'width': 3},
                        hovertemplate="%{y:,.0f} €<extra>" + name + "</extra>")
    fig.update_xaxes(title="Âge")
    fig.update_yaxes(ticksuffix=" €", tickformat=",.0f", rangemode='tozero')
    fig.update_layout(legend={'orientation': 'h', 'yanchor': 'top', 'y': -0.2, 'x': 0},
                      margin={'t': 8}, height=380)
    return fig


def main():
    """Point d'entrée de l'application."""
    init_session_state()
    apply_theme()
    require_password()
    render_navigation()
    render_sidebar()
    page = st.session_state.get('page', 'Home')
    if page == 'Assistant' and assistant_page.enabled():
        assistant_page.page_assistant(replace_inputs)
    elif page == 'Profile':
        page_profile()
    elif page == 'Holdings':
        page_holdings()
    elif page == 'Carbon':
        carbon_page.page_carbon(carbon_factors(), optional='Carbon' in OPTIONAL_PAGES)
    elif page == 'Projects':
        page_projects()
    elif page == 'Budget':
        page_budget()
    elif page == 'Rentals':
        page_rentals()
    elif page == 'Projection':
        page_projection()
    elif page == 'Separation':
        page_separation(st.session_state, when, rentals_shown='Rentals' in PAGES.values())
    elif page == 'Independence':
        independence_page.page_independence(independence_inputs())
    else:
        page_home()
    render_next_step()
    render_site_notes()


if __name__ == "__main__":
    main()
