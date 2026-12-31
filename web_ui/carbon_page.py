"""
Budget carbone à l'écran (ADR 0011) : la page « Énergie et transport », les
questions carbone d'un projet et l'onglet « Carbone » des résultats.

Le calcul est dans :mod:`web_ui.carbon_view` ; ici, rien que la saisie et
l'affichage. Le carbone se recalcule à chaque affichage, sur la saisie en cours :
il ne passe pas par la projection financière et ne la modifie pas.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import date
from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from investment_calculator.carbon_factors import CarbonFactors
from investment_calculator.financed_emissions import FinancedEmissions
from investment_calculator.modules.household_footprint import Footprint, household_footprint
from investment_calculator.modules.savings_footprint import savings_footprint
from web_ui.carbon_view import (
    CARBON_KINDS,
    KG_PER_TONNE,
    POWERS,
    PROJECT_KINDS,
    SCOPE3_MISSING,
    SCREEN_GAPS,
    CarbonOutlook,
    abatement_text,
    carbon_outlook,
    group_rows,
    household_from,
    item_labels,
    missing_answers,
    savings_amounts,
)
from web_ui.theme import (
    MUTED,
    PLOTLY_CONFIG,
    PRIMARY,
    fr_amount,
    fr_euros,
    page_header,
)

__all__ = [
    "carbon_questions",
    "display_carbon",
    "display_savings_carbon",
    "page_carbon",
    "what_if_carbon",
]

NO_FACTORS = ("Aucun facteur d'émission validé n'existe pour ce pays : le budget carbone n'est "
              "pas calculé.")
UNKNOWN = "Je ne sais pas"
MAX_CARS = 6
REFERENCE_FILL = "rgba(31, 157, 107, 0.16)"
REFERENCE_LABEL = "Repère national"


def tonnes(value: float, *, signed: bool = False) -> str:
    """« 2,6 t », ou « +0,4 t » et « −2,4 t » pour un écart ; un petit reste est dit tel."""
    text = fr_amount(abs(value), 1)
    zero = text == fr_amount(0.0, 1)
    if zero and value:
        return "moins de 0,1 t"
    sign = "" if zero else ("−" if value < 0 else ("+" if signed else ""))
    return f"{sign}{text} t"


# --- Page « Énergie et transport » ---------------------------------------------------


def page_carbon(factors: CarbonFactors | None, *, optional: bool = True) -> None:
    """Saisie de la situation du foyer, puis son empreinte d'aujourd'hui."""
    page_header(
        "Énergie et transport", eyebrow="Facultatif" if optional else "Votre foyer", page='Carbon',
        lead="Votre logement et vos déplacements, pour lire l'effet carbone de vos projets.",
    )
    with st.expander("En savoir plus"):
        st.markdown(
            "Ces réponses servent seulement au budget carbone : elles ne changent aucun "
            "résultat financier. Répondez pour tout le foyer. Une consommation laissée vide "
            "est remplacée par une moyenne nationale, signalée à côté du résultat."
        )
    if factors is None:
        st.info(NO_FACTORS)
        return
    saved: dict[str, Any] = st.session_state.get('carbon') or {}
    car_count = st.number_input(
        "Nombre de voitures du foyer", 0, MAX_CARS,
        len(saved['cars']) if saved else None, 1, key="carbon_car_count",
    )
    with st.form("household_carbon"):
        residents, home, home_missing = _home_fields(saved, factors)
        cars, cars_missing = _car_fields(saved, factors, int(car_count or 0))
        travel, travel_missing = _travel_fields(saved)
        submitted = st.form_submit_button("Enregistrer", type="primary")
    if submitted:
        missing = [*(["nombre de voitures"] if car_count is None else []),
                   *home_missing, *cars_missing, *travel_missing]
        if missing:
            st.error(f"À renseigner (0 si sans objet) : {', '.join(missing)}.")
        else:
            carbon = {'residents': int(residents or 0), 'home': home, 'cars': cars,
                      'travel': travel}
            try:
                household_footprint(household_from(carbon), factors)
            except ValueError as error:
                st.error(str(error))
            else:
                st.session_state.carbon = carbon
                st.session_state.example = False
                st.success("Énergie et transport enregistrés.")
    if st.session_state.get('carbon') is not None:
        _display_footprint(st.session_state.carbon, factors)
        if st.button("Effacer ces réponses", key="carbon_clear"):
            st.session_state.carbon = None
            for key in [k for k in st.session_state if str(k).startswith('carbon_')]:
                del st.session_state[key]
            st.rerun()


def _energy_field(factors: CarbonFactors, value: str | None, key: str, label: str) -> str | None:
    energies = factors.document['energies']
    options = list(energies)
    return st.selectbox(label, options, index=options.index(value) if value else None,
                        format_func=lambda e: energies[e]['label'], key=key,
                        placeholder="Choisissez une énergie")


def _consumption_fields(column: Any, factors: CarbonFactors, saved: Mapping[str, Any],
                        prefix: str, after: bool) -> tuple[float | None, str | None]:
    """Consommation facturée, puis DPE à défaut ; les deux peuvent rester vides."""
    when = " après travaux" if after else ""
    kwh = column.number_input(
        f"Consommation annuelle{when} de cette énergie (kWh)", 0.0, None,
        saved.get('annual_kwh'), 500.0, format="%.0f", key=f"{prefix}_kwh",
        help="Lisez-la sur la facture annuelle. Au chauffage électrique, retirez les autres "
             "usages (éclairage, appareils), demandés à part.",
    )
    classes = [None, *factors.document['dpe_kwh_per_m2']]
    dpe = column.selectbox(
        f"Sinon, classe du DPE{when}", classes, index=classes.index(saved.get('dpe')),
        format_func=lambda c: UNKNOWN if c is None else c, key=f"{prefix}_dpe",
        help="Utilisée seulement si la consommation est vide.",
    )
    return kwh, dpe


def _home_fields(
    saved: Mapping[str, Any], factors: CarbonFactors
) -> tuple[int | None, dict[str, Any], list[str]]:
    st.markdown("### Votre logement")
    home = saved.get('home') or {}
    left, right = st.columns(2)
    residents = left.number_input("Nombre d'habitants, enfants compris", 1, 20,
                                  saved.get('residents'), 1, key="carbon_residents")
    surface = left.number_input("Surface habitable (m²)", 1.0, None, home.get('surface_m2'),
                                5.0, format="%.0f", key="carbon_surface")
    with left:
        energy = _energy_field(factors, home.get('energy'), "carbon_energy",
                               "Énergie principale (chauffage, eau chaude, cuisson)")
    kwh, dpe = _consumption_fields(right, factors, home, "carbon_home", after=False)
    other = right.number_input(
        "Électricité des autres usages (kWh par an, facultatif)", 0.0, None,
        home.get('other_electricity_kwh'), 100.0, format="%.0f", key="carbon_other_kwh",
        help="Éclairage, appareils, informatique. Vide : moyenne nationale au m².",
    )
    answers = {'energy': energy, 'surface_m2': surface, 'annual_kwh': kwh, 'dpe': dpe,
               'other_electricity_kwh': other}
    missing = missing_answers({**answers, 'residents': residents}, {
        'residents': "nombre d'habitants", 'surface_m2': "surface habitable",
        'energy': "énergie principale"})
    return residents, answers, missing


def _power_and_size(column: Any, saved: Mapping[str, Any], factors: CarbonFactors,
                    prefix: str) -> tuple[str | None, str | None]:
    powers, sizes = list(POWERS), factors.document['cars']['sizes']
    power = column.selectbox(
        "Motorisation", powers,
        index=powers.index(saved['power']) if saved.get('power') else None,
        format_func=POWERS.get, key=f"{prefix}_power", placeholder="Choisissez",
        help="Les hybrides ne sont pas encore calculées.",
    )
    size = column.selectbox(
        "Taille", list(sizes),
        index=list(sizes).index(saved['size']) if saved.get('size') else None,
        format_func=lambda s: sizes[s]['label'], key=f"{prefix}_size", placeholder="Choisissez",
    )
    return power, size


def _use_fields(column: Any, saved: Mapping[str, Any],
                prefix: str) -> tuple[float | None, float | None]:
    km = column.number_input("Kilomètres par an", 0.0, None, saved.get('annual_km'), 500.0,
                             format="%.0f", key=f"{prefix}_km")
    consumption = column.number_input(
        "Consommation aux 100 km (litres ou kWh, facultatif)", 0.0, 100.0,
        saved.get('consumption_per_100km'), 0.1, key=f"{prefix}_consumption",
        help="Vide : moyenne pour cette taille et cette motorisation.",
    )
    return km, consumption


CAR_REQUIRED = {'power': "motorisation", 'size': "taille", 'annual_km': "kilomètres par an"}


def _car_fields(saved: Mapping[str, Any], factors: CarbonFactors,
                count: int) -> tuple[list[dict[str, Any]], list[str]]:
    cars, missing = [], []
    known = saved.get('cars') or []
    for k in range(count):
        car = known[k] if k < len(known) else {}
        st.markdown(f"### Voiture {k + 1}")
        left, right = st.columns(2)
        name = left.text_input("Nom", car.get('name', f"Voiture {k + 1}"),
                               key=f"carbon_car{k}_name")
        power, size = _power_and_size(left, car, factors, f"carbon_car{k}")
        km, consumption = _use_fields(right, car, f"carbon_car{k}")
        row = {'name': name.strip(), 'power': power, 'size': size, 'annual_km': km,
               'consumption_per_100km': consumption}
        missing += [f"{m} de la voiture {k + 1}"
                    for m in missing_answers(row, {'name': "nom", **CAR_REQUIRED})]
        cars.append(row)
    return cars, missing


TRAVEL_FIELDS = {
    'short_haul_hours': "Heures de vol court-courrier par an",
    'long_haul_hours': "Heures de vol long-courrier par an",
    'train_km': "Kilomètres en train par an",
    'bus_km': "Kilomètres en bus par an",
    'metro_km': "Kilomètres en métro ou tramway par an",
}


def _hours_fields(columns: Sequence[Any], saved: Mapping[str, Any], prefix: str,
                  suffix: str = "") -> dict[str, float | None]:
    """Heures de vol ; la limite entre court et long courrier est celle du modèle ADEME."""
    helps = {'short_haul_hours': "Trajets de moins de 1 500 km. Comptez l'aller et le retour, "
                                 "pour chaque voyageur.",
             'long_haul_hours': "Trajets de plus de 1 500 km. Comptez l'aller et le retour, "
                                "pour chaque voyageur."}
    return {
        key: column.number_input(TRAVEL_FIELDS[key].removesuffix(" par an") + suffix, 0.0, None,
                                 saved.get(key), 1.0, format="%.1f", key=f"{prefix}_{key}",
                                 help=text)
        for column, (key, text) in zip(columns, helps.items(), strict=True)
    }


def _travel_fields(saved: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    st.markdown("### Vos autres déplacements")
    st.caption("Une année habituelle, toutes les personnes du foyer additionnées. Saisissez 0 "
               "si vous n'en faites pas. Un voyage exceptionnel se saisit dans vos projets.")
    known = saved.get('travel') or {}
    left, right = st.columns(2)
    travel: dict[str, Any] = _hours_fields((left, left), known, "carbon", " par an")
    for key in ('train_km', 'bus_km', 'metro_km'):
        travel[key] = right.number_input(TRAVEL_FIELDS[key], 0.0, None, known.get(key), 100.0,
                                         format="%.0f", key=f"carbon_{key}")
    names = {k: label[0].lower() + label[1:] for k, label in TRAVEL_FIELDS.items()}
    return travel, missing_answers(travel, names)


def _display_footprint(carbon: Mapping[str, Any], factors: CarbonFactors) -> None:
    household = household_from(carbon)
    footprint = household_footprint(household, factors)
    st.markdown("### Votre empreinte aujourd'hui")
    _footprint_chart(footprint, household.residents, factors)


# --- Questions carbone d'un projet ----------------------------------------------------


def carbon_kind(template_id: str, saved: Mapping[str, Any] | None, key: str) -> str | None:
    """L'effet du projet sur l'empreinte, choisi avant le formulaire qui en dépend."""
    kinds = PROJECT_KINDS.get(template_id)
    if not kinds:
        return None
    options = [None, *kinds]
    current = (saved or {}).get('kind')
    choice: str | None = st.selectbox(
        "Effet de ce projet sur votre budget carbone", options,
        index=options.index(current) if current in options else 0,
        format_func=lambda k: "Non renseigné" if k is None else CARBON_KINDS[k], key=key,
    )
    return choice


def carbon_questions(
    kind: str, saved: Mapping[str, Any] | None, carbon: Mapping[str, Any],
    factors: CarbonFactors, key: Callable[[str], str],
) -> tuple[dict[str, Any], list[str]]:
    """Questions carbone d'un projet, dans son formulaire : ``(réponses, manquantes)``."""
    known = saved if saved and saved.get('kind') == kind else {}
    left, right = st.columns(2)
    prefix = key(f"project_carbon_{kind}")
    if kind == 'heating':
        with left:
            energy = _energy_field(factors, known.get('energy') or carbon['home']['energy'],
                                   f"{prefix}_energy", "Énergie principale après travaux")
        kwh, dpe = _consumption_fields(right, factors, known, prefix, after=True)
        return {'kind': kind, 'energy': energy, 'annual_kwh': kwh, 'dpe': dpe}, []
    if kind == 'car':
        power, size = _power_and_size(left, known, factors, prefix)
        km, consumption = _use_fields(right, known, prefix)
        names = [None, *(car['name'] for car in carbon['cars'])]
        replaces = left.selectbox(
            "Voiture remplacée", names,
            index=names.index(known.get('replaces')) if known.get('replaces') in names else 0,
            format_func=lambda n: "Aucune, elle s'ajoute" if n is None else n,
            key=f"{prefix}_replaces",
        )
        is_new = right.radio(
            "Neuve ou d'occasion", [True, False], horizontal=True,
            index=None if 'is_new' not in known else (0 if known['is_new'] else 1),
            format_func=lambda v: "Neuve" if v else "Occasion", key=f"{prefix}_is_new",
            help="La fabrication d'une voiture neuve compte l'année de l'achat.",
        )
        row = {'kind': kind, 'power': power, 'size': size, 'annual_km': km,
               'consumption_per_100km': consumption, 'replaces': replaces, 'is_new': is_new}
        return row, missing_answers(row, {**CAR_REQUIRED, 'is_new': "neuve ou d'occasion"})
    hours = _hours_fields((left, right), known, prefix)
    return {'kind': kind, **hours}, missing_answers(hours, {
        'short_haul_hours': "heures de vol court-courrier",
        'long_haul_hours': "heures de vol long-courrier"})


def carbon_summary(row: Mapping[str, Any]) -> str | None:
    """« carbone renseigné » sur la carte d'un projet qui a ses réponses."""
    return "effet carbone renseigné" if row.get('carbon') else None


# --- Onglet « Carbone » ----------------------------------------------------------------


def display_carbon(carbon: Mapping[str, Any], projects: Sequence[Mapping[str, Any]],
                   *, horizon: int, factors: CarbonFactors) -> None:
    """Trajectoire du foyer, repère national, effet de chaque projet et limites."""
    try:
        outlook = carbon_outlook(carbon, projects, first_year=date.today().year,
                                 n_years=max(horizon, 1), factors=factors)
    except ValueError as error:
        st.error(f"Budget carbone impossible à calculer : {error}")
        return
    st.markdown("### Votre trajectoire carbone")
    st.markdown(_answer(outlook))
    st.caption("Tonnes de CO₂ équivalent par personne et par an. Ce calcul suit votre saisie en "
               "cours et ne change aucun résultat financier. Le carbone financé par votre "
               "épargne n'y est pas : il est compté à part, plus bas.")
    st.plotly_chart(path_chart(outlook), use_container_width=True, config=PLOTLY_CONFIG,
                    key="carbon_path")
    low, high = (float(factors.value('reference_path', k)) / KG_PER_TONNE
                 for k in ('end_low_kg', 'end_high_kg'))
    st.caption(
        f"{REFERENCE_LABEL} : moyenne française de "
        f"{tonnes(factors.value('reference_path', 'start_kg') / KG_PER_TONNE)} en "
        f"{factors.value('reference_path', 'start_year'):.0f}, puis descente en ligne droite "
        f"vers {tonnes(low)} à {tonnes(high)} en "
        f"{factors.value('reference_path', 'end_year'):.0f}. La ligne droite est une hypothèse "
        "de FinancYou."
    )
    with st.expander("Voir les chiffres année par année"):
        st.dataframe(path_table(outlook), use_container_width=True)
    if projects:
        st.markdown("### L'effet de vos projets")
        _display_projects(outlook)
    st.markdown("### Votre empreinte aujourd'hui")
    _footprint_chart(outlook.footprint, outlook.residents, factors)
    with st.expander("Ce que ce calcul ne compte pas"):
        st.markdown("\n".join(f"- {gap}" for gap in [*SCREEN_GAPS, *factors.known_gaps]))
        st.caption(f"Facteurs d'émission {factors.id}, validés par "
                   f"{factors.document['validation']['validated_by']} le "
                   f"{factors.document['validation']['validated_on']}.")


def _answer(outlook: CarbonOutlook) -> str:
    """La réponse en une phrase : aujourd'hui, puis la dernière année, face au repère."""
    now, last = float(outlook.with_projects[0]), float(outlook.with_projects[-1])
    low, high = float(outlook.reference_low[-1]), float(outlook.reference_high[-1])
    if last > high:
        verdict = "au-dessus du"
    elif last < low:
        verdict = "en dessous du"
    else:
        verdict = "dans le"
    return (f"**{tonnes(now)}** par personne en {outlook.years[0]}, **{tonnes(last)}** en "
            f"{outlook.years[-1]} avec vos projets : {verdict} repère national de cette "
            f"année-là ({tonnes(low)} à {tonnes(high)}).")


def path_chart(outlook: CarbonOutlook) -> go.Figure:
    """Trajectoires avec et sans projets, et la fourchette du repère national."""
    # En marches : chaque valeur est celle d'une année entière, un achat ne déborde
    # pas sur les années voisines.
    fig = go.Figure()
    years = outlook.years
    fig.add_scatter(x=years, y=outlook.reference_high, mode='lines', line={'width': 0},
                    showlegend=False, hoverinfo='skip')
    fig.add_scatter(x=years, y=outlook.reference_low, mode='lines', line={'width': 0},
                    fill='tonexty', fillcolor=REFERENCE_FILL, name=REFERENCE_LABEL,
                    customdata=outlook.reference_high,
                    hovertemplate="%{y:.1f} à %{customdata:.1f} t<extra>" + REFERENCE_LABEL
                                  + "</extra>")
    if outlook.projects:
        fig.add_scatter(x=years, y=outlook.without_projects, mode='lines', name="Sans vos projets",
                        line={'color': MUTED, 'width': 2, 'dash': 'dash', 'shape': 'hvh'},
                        hovertemplate="%{y:.1f} t<extra>Sans vos projets</extra>")
    name = "Avec vos projets" if outlook.projects else "Votre foyer"
    fig.add_scatter(x=years, y=outlook.with_projects, mode='lines+markers' if len(years) == 1
                    else 'lines', name=name, line={'color': PRIMARY, 'width': 3, 'shape': 'hvh'},
                    hovertemplate="%{y:.1f} t<extra>" + name + "</extra>")
    fig.update_xaxes(tickformat='d')
    fig.update_yaxes(ticksuffix=" t", rangemode='tozero')
    fig.update_layout(hovermode='x unified', height=360, margin={'t': 8},
                      legend={'orientation': 'h', 'yanchor': 'top', 'y': -0.12, 'x': 0})
    return fig


def path_table(outlook: CarbonOutlook) -> pd.DataFrame:
    """Le graphique en chiffres, tonnes par personne."""
    return pd.DataFrame({
        "Avec vos projets": [tonnes(v) for v in outlook.with_projects],
        "Sans vos projets": [tonnes(v) for v in outlook.without_projects],
        REFERENCE_LABEL: [f"{tonnes(a)} à {tonnes(b)}" for a, b in
                          zip(outlook.reference_low, outlook.reference_high, strict=True)],
    }, index=pd.Index([str(y) for y in outlook.years], name="Année"))


def _display_projects(outlook: CarbonOutlook) -> None:
    if outlook.projects:
        beyond = "Au-delà de l'horizon"
        table = pd.DataFrame([{
            "Projet": p.name + (" *" if p.estimated else ""),
            "Début": str(outlook.years[0] + p.start_year),
            "La première année": beyond if p.first_year is None
            else tonnes(p.first_year, signed=True),
            "Chaque année ensuite": beyond if p.yearly is None else tonnes(p.yearly, signed=True),
            f"Cumul jusqu'en {outlook.years[-1]}": tonnes(p.total, signed=True),
            "Coût par tonne évitée": abatement_text(p.cost, fr_euros),
        } for p in outlook.projects]).set_index("Projet")
        st.caption("Tonnes de CO₂ équivalent pour tout le foyer. Chaque projet est comparé à la "
                   "situation d'aujourd'hui, pris seul.")
        st.markdown(f'<div style="overflow-x: auto">'
                    f'{table.reset_index().to_html(classes="fy-compare", border=0, index=False)}'
                    '</div>', unsafe_allow_html=True)
        if any(p.estimated for p in outlook.projects):
            st.caption("\\* Repose en partie sur une moyenne nationale ou une classe de DPE : "
                       "saisissez les consommations pour un effet plus sûr.")
        if any(p.cost is not None for p in outlook.projects):
            st.caption("Coût par tonne évitée : coût des travaux moins les économies saisies, "
                       "sur la durée de vie, en euros d'aujourd'hui et sans les aides. Il n'est "
                       "calculé que pour le modèle « Travaux d'économie d'énergie ».")
    if outlook.uncounted:
        names = ", ".join(f"« {name} »" for name in outlook.uncounted)
        st.info(f"Effet carbone non calculé : {names}. Pour un projet de travaux, de voiture ou "
                "de voyage, renseignez-le en modifiant le projet.")


def _footprint_chart(footprint: Footprint, residents: int, factors: CarbonFactors) -> None:
    """Un poste par barre, valeurs écrites ; les moyennes nationales sont nommées."""
    labels = item_labels(factors)
    items = sorted(((k, kg / residents / KG_PER_TONNE) for k, kg in footprint.items.items()),
                   key=lambda item: item[1])
    total = footprint.total / residents / KG_PER_TONNE
    st.markdown(f"**{tonnes(total)}** de CO₂ équivalent par personne et par an.")
    fig = go.Figure(go.Bar(
        x=[v for _, v in items],
        y=[labels[k] + (" *" if k in footprint.estimated else "") for k, _ in items],
        orientation='h', marker={'color': PRIMARY, 'cornerradius': 4},
        text=[tonnes(v) for _, v in items], textposition='outside', cliponaxis=False,
        hovertemplate="%{y} : %{x:.2f} t<extra></extra>",
    ))
    fig.update_xaxes(visible=False, rangemode='tozero')
    fig.update_yaxes(ticksuffix="  ")
    fig.update_layout(height=380, margin={'t': 8, 'r': 48}, bargap=0.35)
    st.plotly_chart(fig, use_container_width=True, config=PLOTLY_CONFIG, key="carbon_items")
    st.caption("\\* Repose en tout ou partie sur une moyenne nationale, faute de réponse ou de "
               "question.")


# --- Compteur de l'épargne (ADR 0018) --------------------------------------------------

NO_SAVINGS_EMISSIONS = ("Aucun chiffre validé n'existe pour ce catalogue de placements : le "
                        "carbone financé par votre épargne n'est pas calculé.")


def mass(kg: float | str) -> str:
    """« 312 kg » sous la tonne, « 2,6 t » au-delà ; un texte reste tel quel."""
    if isinstance(kg, str):
        return kg
    if kg and round(kg) == 0:
        return "moins de 1 kg"
    return tonnes(kg / KG_PER_TONNE) if round(kg) >= KG_PER_TONNE else f"{fr_amount(kg, 0)} kg"


def _html_table(rows: Sequence[Mapping[str, str]]) -> None:
    html = pd.DataFrame(rows).to_html(classes="fy-compare", border=0, index=False)
    st.markdown(f'<div style="overflow-x: auto">{html}</div>', unsafe_allow_html=True)


def display_savings_carbon(plan: Mapping[str, Any], labels: Mapping[str, str],
                           emissions: FinancedEmissions | None) -> None:
    """
    Émissions financées par l'épargne d'aujourd'hui, une ligne par type
    d'émetteur et sans total : elles se recoupent entre elles et avec le foyer.
    """
    st.markdown("### Ce que finance votre épargne")
    if emissions is None:
        st.info(NO_SAVINGS_EMISSIONS)
        return
    amounts = savings_amounts(plan)
    if not amounts:
        st.caption("Rien n'est placé cette année : votre épargne ne finance aucune émission.")
        return
    footprint = savings_footprint(amounts, emissions)
    direct, full = "Émissions directes", "Avec fournisseurs et usage des produits"
    st.caption(f"Vos {fr_euros(sum(amounts.values()))} placés aujourd'hui, selon à qui ils sont "
               "prêtés ou confiés. CO₂ équivalent par an, pour tout le foyer.")
    _html_table([{"Émetteur": r.label, "Montant placé": fr_euros(r.euros),
                  direct: mass(r.direct_kg), full: mass(r.with_scope3_kg)}
                 for r in group_rows(footprint)])
    st.caption("Ces lignes ne s'additionnent pas : les émissions d'un pays contiennent déjà celles "
               "de ses entreprises. Elles ne s'ajoutent pas non plus à l'empreinte de votre foyer.")
    if footprint.uncounted:
        parts = ", ".join(f"{fr_euros(v)} en {labels.get(p, p)}"
                          for p, v in footprint.uncounted.items())
        st.caption(f"Non calculé, faute de chiffre : {parts}.")
    issuers = emissions.document['issuers']
    with st.expander("Voir le détail par placement"):
        _html_table([{"Placement": labels.get(s.placement, s.placement),
                      "Émetteur": issuers[s.issuer]['label'], "Montant placé": fr_euros(s.euros),
                      direct: mass(s.direct_kg),
                      full: mass(SCOPE3_MISSING[s.scope3_status] if s.with_scope3_kg is None
                                 else s.with_scope3_kg)}
                     for s in footprint.shares])
    with st.expander("Chiffres utilisés, sources et limites"):
        used = {s.issuer for s in footprint.shares}
        _html_table([_issuer_row(issuer) for name, issuer in issuers.items() if name in used])
        st.markdown("\n".join(f"- {gap}" for gap in emissions.known_gaps))
        st.markdown("**Sources**\n\n" + "\n".join(
            f"- [{s['label']}]({s['url']})" for s in emissions.document['sources']))
        validation = emissions.document['validation']
        st.caption(f"Émissions financées {emissions.id}, validées par "
                   f"{validation['validated_by']} le {validation['validated_on']}.")


def _issuer_row(issuer: Mapping[str, Any]) -> dict[str, str]:
    """Le facteur d'un émetteur pour 1 000 €, et l'étendue relevée dans les sources."""
    def kg(value: float) -> str:
        return f"{fr_amount(value, 1)} kg"

    total, spread = issuer['with_scope3_kg_per_1000_eur'], issuer['direct_range']
    return {
        "Émetteur": issuer['label'],
        "Émissions directes pour 1\u202f000\u00a0€": kg(issuer['direct_kg_per_1000_eur']),
        "Selon les sources": f"{kg(spread['low'])} à {kg(spread['high'])}" if spread
        else "Une seule source",
        "Avec fournisseurs et usage pour 1\u202f000\u00a0€": SCOPE3_MISSING[issuer['scope3_status']]
        if total is None else kg(total),
    }


def what_if_carbon(carbon: Mapping[str, Any], projects: Sequence[Mapping[str, Any]],
                   without: int, *, horizon: int, factors: CarbonFactors) -> str:
    """Phrase carbone de « Sans le projet X » : écart cumulé du foyer sur l'horizon."""
    def total(rows: Sequence[Mapping[str, Any]]) -> float:
        outlook = carbon_outlook(carbon, rows, first_year=date.today().year,
                                 n_years=max(horizon, 1), factors=factors)
        return float(outlook.with_projects.sum()) * outlook.residents

    base = total(projects)
    gap = total([p for k, p in enumerate(projects) if k != without]) - base
    return (f"**Carbone du foyer sur {max(horizon, 1)} ans : {tonnes(base)} dans votre calcul, "
            f"{tonnes(base + gap)} sans ce projet, soit {tonnes(gap, signed=True)}.**")
