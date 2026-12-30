"""
Divorce ou séparation à l'écran (ADR 0013) : les questions, la carte de la page
Projets et ce que le divorce change dans les résultats.

Le calcul est dans :mod:`investment_calculator.modules.divorce` et
:mod:`web_ui.pipeline` ; ici, rien que la saisie et l'affichage, dans un fichier
à part pour qu'un autre site bâti sur le même moteur puisse les reprendre.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

import numpy as np
import pandas as pd
import streamlit as st

from investment_calculator.modules.divorce import DIVORCE_GAPS, parse_divorce
from web_ui.projection_view import rounded_euros
from web_ui.theme import fr_euros, fr_percent, page_header

__all__ = ["divorce_changes", "divorce_summary", "display_divorce", "page_separation",
           "render_divorce"]

RESIDENCE_LABELS = {'me': "Chez vous", 'shared': "En résidence alternée",
                    'other': "Chez l'autre parent"}
HOME_LABELS = {True: "Vous le gardez et rachetez la part de l'autre",
               False: "Il est vendu, ou l'autre le garde"}
DIRECTIONS = {0: "Aucune", -1: "Vous la versez", 1: "Vous la recevez"}


def divorce_summary(row: Mapping[str, Any], when: Callable[[int], str], *, owner: bool,
                    children: bool) -> str:
    """Le divorce saisi en une ligne."""
    parts = [when(row['year']), f"vous gardez {fr_percent(row['savings_share'], 0)} de l'épargne"]
    if owner:
        parts.append("vous gardez le logement" if row['keeps_home']
                     else f"{fr_percent(row['home_share'], 0)} du logement vous revient")
    if row['rent']:
        parts.append(f"loyer {fr_euros(row['rent'] / 12)} par mois")
    if children:
        parts.append("enfants " + RESIDENCE_LABELS[row['children_residence']].lower())
    for key, label, divisor, suffix in (
        ('child_support', "pension alimentaire", 12, " par mois et par enfant"),
        ('compensatory_payment', "prestation compensatoire", 1, ""),
    ):
        if row[key]:
            way = "reçue" if row[key] > 0 else "versée"
            parts.append(f"{label} {way} {fr_euros(abs(row[key]) / divisor)}{suffix}")
    return " · ".join(parts)


def page_separation(state: Any, when: Callable[[int], str], *, rentals_shown: bool) -> None:
    """
    La séparation sur sa propre page, pour un site qui en fait son sujet.
    ``rentals_shown`` : ce site a la page Locatif, où retirer un bien loué.
    """
    page_header(
        "Séparation", eyebrow="Le partage", page='Separation',
        lead="La date, ce que vous gardez, votre logement et les enfants. Essayez plusieurs "
             "hypothèses : rien n'est définitif.",
    )
    if state.properties and not rentals_shown:
        st.warning("Votre saisie contient des biens loués, dont le partage n'est pas encore "
                   "calculé : la projection les refuse avec un divorce. Téléchargez votre "
                   "saisie si vous voulez les garder, puis retirez-les ici.")
        if st.button("Retirer les biens loués", key="separation_drop_rentals"):
            state.properties = []
            st.rerun()
    render_divorce(state, when, alone=True)


def render_divorce(state: Any, when: Callable[[int], str], *, alone: bool = False) -> None:
    """
    Section « Divorce ou séparation » : la carte du divorce saisi, puis ses
    questions, qui suivent la situation du foyer (logement, enfants, crédits).
    ``alone`` : la section a sa page, son titre y est déjà et ses questions ouvertes.
    """
    if not alone:
        st.markdown("### Divorce ou séparation")
    budget, form, saved = state.budget, state.form, state.divorce
    couple = bool(form and form.get('couple')) and budget is not None and len(
        budget['earners']) == 2
    home = (budget or {}).get('home') or {}
    owner = bool(home.get('owner'))
    children = bool(budget and (budget.get('children_ages') or budget.get('future_children')))
    if saved is not None:
        with st.container(border=True, key="fy_card_divorce"):
            st.markdown("**Divorce ou séparation**")
            st.caption(divorce_summary(saved, when, owner=owner, children=children))
            if st.button("Supprimer", key="remove_divorce"):
                state.divorce = None
                _forget_answers(state)
                st.rerun()
    if not couple:
        st.caption("Pour un couple marié ou pacsé : cochez l'imposition en couple (page "
                   "Profil) et saisissez les deux revenus (page Budget).")
        return
    title = "Simuler un divorce" if saved is None else "Modifier le divorce"
    with st.expander(title, expanded=bool(state.get('divorce_open')) or (alone and saved is None)):
        _questions(state, saved or {}, when, owner=owner, children=children)


def _forget_answers(state: Any) -> None:
    for key in [k for k in state if str(k).startswith('divorce_')]:
        del state[key]


def _questions(state: Any, saved: Mapping[str, Any], when: Callable[[int], str], *,
               owner: bool, children: bool) -> None:
    st.caption("La projection devient la vôtre : après cette date, elle ne compte plus que "
               "l'adulte 1 du budget, avec sa part du patrimoine. Montants en euros "
               "d'aujourd'hui.")
    left, right = st.columns(2)
    year = left.number_input(f"Dans combien d'années (1 = {when(1)})", 1, 60,
                             saved.get('year'), 1, key="divorce_year")
    savings = right.number_input(
        "Part de l'épargne que vous gardez (%)", 1.0, 100.0,
        _percent_of(saved, 'savings_share', 50.0), 5.0, key="divorce_savings", format="%.0f",
        help="50 % : partage par moitié de la communauté, le régime légal sans contrat de "
             "mariage. En séparation de biens, ou si une partie vous appartenait avant le "
             "mariage ou vient d'un héritage, saisissez la part de l'ensemble qui vous revient.",
    )
    keeps_home, home_share, loan, loan_missing = False, 50.0, None, False
    if owner:
        keeps_home = st.radio(
            "Le logement du couple", [False, True], format_func=HOME_LABELS.get,
            index=int(bool(saved.get('keeps_home'))), key="divorce_home",
        )
        home_share = st.number_input(
            "Votre part du logement (%)", 0.0, 100.0, _percent_of(saved, 'home_share', 50.0),
            5.0, key="divorce_home_share", format="%.0f",
            help="Votre part de sa valeur nette, crédit déduit. Si vous le gardez, vous "
                 "versez à l'autre le reste et continuez seul le crédit.",
        )
    if keeps_home:
        previous = saved.get('buyout_loan')
        if st.radio("Comment payez-vous ce rachat ?", [True, False], horizontal=True,
                    format_func={True: "Avec un nouveau crédit",
                                 False: "Avec votre épargne"}.get,
                    index=1 if saved.get('keeps_home') and previous is None else 0,
                    key="divorce_buyout"):
            col1, col2 = st.columns(2)
            rate = col1.number_input(
                "Taux du nouveau crédit (%)", 0.0, 30.0,
                None if previous is None else round(previous['rate'] * 100, 10), 0.1,
                key="divorce_buyout_rate")
            years = col2.number_input("Durée du nouveau crédit (ans)", 1, 50,
                                      None if previous is None else previous['years'], 1,
                                      key="divorce_buyout_years")
            if rate is None or years is None:
                loan_missing = True
            else:
                loan = {'rate': rate / 100, 'years': int(years)}
    rent: float | None = 0.0
    if not keeps_home:
        rent = st.number_input(
            "Votre loyer mensuel ensuite, charges comprises (€, 0 si aucun)", 0.0, None,
            _monthly(saved, 'rent'), 50.0, key="divorce_rent", format="%.0f",
            help="Pour racheter un logement, mettez 0 et ajoutez l'achat comme un projet.",
        )
    residence = 'shared'
    support: float | None = 0.0
    if children:
        residences = list(RESIDENCE_LABELS)
        residence = st.radio(
            "Résidence des enfants", residences, format_func=RESIDENCE_LABELS.get,
            index=residences.index(saved.get('children_residence', 'shared')),
            horizontal=True, key="divorce_residence",
        )
        ways = {'me': [0, 1], 'other': [0, -1], 'shared': [0, -1, 1]}[residence]
        support = _signed_amount(
            "Pension alimentaire", "Montant par mois et par enfant (€)", ways,
            saved.get('child_support', 0.0), 12, f"divorce_support_{residence}")
    payment = _signed_amount(
        "Prestation compensatoire, en capital", "Montant (€)", [0, -1, 1],
        saved.get('compensatory_payment', 0.0), 1, "divorce_payment",
        help_text="Compense l'écart de niveau de vie entre les époux. Fixée par le juge ou "
                  "par votre convention ; elle est supposée versée dans les douze mois.")
    loans_share = 50.0
    if state.loans:
        loans_share = st.number_input(
            "Part des autres crédits que vous continuez de rembourser (%)", 0.0, 100.0,
            _percent_of(saved, 'loans_share', 50.0), 5.0, key="divorce_loans",
            format="%.0f")
    label = "Enregistrer le divorce" if saved else "Ajouter le divorce"
    if not st.button(label, type="primary", key="divorce_save"):
        return
    if (loan_missing or year is None or savings is None or home_share is None or rent is None
            or support is None or payment is None or loans_share is None):
        st.error("Répondez à toutes les questions affichées : la date, votre part, votre loyer "
                 "(0 si aucun), le crédit de rachat et les montants des pensions choisies.")
        return
    row = {
        'year': int(year), 'savings_share': savings / 100, 'home_share': home_share / 100,
        'keeps_home': keeps_home, 'rent': 12 * rent, 'children_residence': residence,
        'child_support': support, 'compensatory_payment': payment,
        'loans_share': loans_share / 100, 'buyout_loan': loan,
    }
    try:
        parse_divorce(row)
    except ValueError as error:
        st.error(str(error))
        return
    state.divorce = row
    st.rerun()


def _percent_of(saved: Mapping[str, Any], key: str, default: float) -> float:
    return default if key not in saved else round(saved[key] * 100, 10)


def _monthly(saved: Mapping[str, Any], key: str) -> float | None:
    return None if key not in saved else saved[key] / 12


def _signed_amount(question: str, label: str, ways: list[int], saved: float, periods: int,
                   key: str, help_text: str | None = None) -> float | None:
    """Sens puis montant : positif s'il est reçu, négatif s'il est versé, par an."""
    current = int(np.sign(saved))
    way = st.radio(question, ways, format_func=DIRECTIONS.get,
                   index=ways.index(current) if current in ways else 0, horizontal=True,
                   key=f"{key}_way", help=help_text)
    if not way:
        return 0.0
    amount = st.number_input(label, 0.0, None, abs(saved) / periods if current == way else None,
                             10.0 if periods > 1 else 1_000.0, key=f"{key}_amount",
                             format="%.0f")
    return None if amount is None else way * amount * periods


def divorce_changes(results: Mapping[str, Any]) -> list[tuple[str, str]]:
    """
    Ce que le divorce change, médianes en euros d'aujourd'hui : une ligne par
    grandeur, tirée du résultat du calcul.
    """
    divorce = results['divorce']
    year = int(divorce['year'])
    wealth = results['todays_euros']['wealth_bands']['p50']
    free = results['budget']['table']['free_savings']
    level = (1 + divorce['inflation']) ** np.arange(len(free))
    rows = []
    if divorce['shows_household']:
        rows.append(("Placements du couple, un an avant", rounded_euros(wealth[year - 1])))
    else:
        rows.append(("Votre part des placements, un an avant", rounded_euros(wealth[year - 1])))
    if divorce['home_settlement'] is not None:
        amount = float(np.median(divorce['home_settlement']))
        label = ("Partage du logement : vous recevez" if amount >= 0
                 else "Partage du logement : vous empruntez pour le racheter"
                 if divorce['borrowed'] else "Partage du logement : vous versez")
        rows.append((label, rounded_euros(abs(amount))))
    rows += [
        ("Vos placements, l'année du divorce, sommes versées et reçues comprises",
         rounded_euros(wealth[year])),
        ("Épargne du couple, un an avant", _yearly(free[year - 1] / level[year - 1])),
        ("Votre épargne, un an après" if year + 1 < len(free) else "Votre épargne ensuite",
         _yearly(free[min(year + 1, len(free) - 1)] / level[min(year + 1, len(free) - 1)])),
    ]
    return rows


def _yearly(amount: float) -> str:
    text = fr_euros(round(abs(amount) / 100) * 100)
    return f"{text} par an" if amount >= 0 else f"{text} par an puisés dans vos placements"


def display_divorce(results: Mapping[str, Any], when: Callable[[int], str]) -> None:
    """Section « Ce que change le divorce » des résultats."""
    divorce = results['divorce']
    st.markdown("### Ce que change le divorce")
    st.table(pd.DataFrame(divorce_changes(results),
                          columns=["Scénario médian, en euros d'aujourd'hui", "Montant"])
             .set_index("Scénario médian, en euros d'aujourd'hui"))
    st.caption(
        f"Divorce : {when(divorce['year'])}. "
        + ("Avant cette date, la courbe est celle du couple ; après, la vôtre. "
           if divorce['shows_household'] else
           "Une somme reçue d'un proche avant le divorce reste à vous : la courbe montre "
           "votre seule part du début à la fin. ")
        + "Le détail « D'où vient ce résultat » porte sur votre part. L'onglet « Et si… » "
          "compare avec la même vie sans divorce."
    )
    with st.expander("Ce que ce calcul ne compte pas, pour le divorce"):
        st.markdown("\n".join(f"- {gap}" for gap in DIVORCE_GAPS))
