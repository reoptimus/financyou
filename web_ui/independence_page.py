"""
Page « Indépendance financière » (ADR 0012) : à partir de quel âge le capital du
foyer paie ses dépenses sans salaire, et ce qu'il faudrait pour y arriver plus tôt.

Le calcul est dans :mod:`web_ui.independence` ; ici, rien que la saisie et
l'affichage. La page reçoit la saisie du foyer en argument et ne lit de la session
que ses propres réponses : elle peut s'afficher dans une autre application.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import plotly.graph_objects as go
import streamlit as st

from investment_calculator.modules.household_cash_flow import Project
from investment_calculator.modules.longevity import prudence_age
from web_ui.independence import (
    DEFAULT_LEVEL,
    LEVELS,
    Conditions,
    IndependencePlan,
    conditions,
    draw_multiple,
    earliest_age,
    independence_gaps,
    last_stop_year,
    prepare_independence,
    success_by_year,
)
from web_ui.pipeline import MAX_PROJECTION_AGE
from web_ui.theme import (
    MUTED,
    PLOTLY_CONFIG,
    PRIMARY,
    fr_amount,
    fr_euros,
    fr_percent,
    page_header,
)

__all__ = ["IndependenceInputs", "answer_text", "calculate_example", "condition_rows",
           "page_independence"]

STATE = 'independence'
OUT_OF_REACH = "Hors d'atteinte par ce seul moyen"


@dataclass(frozen=True)
class IndependenceInputs:
    """Saisie du foyer et réglages dont la page a besoin."""

    form: Mapping[str, Any]
    budget: Mapping[str, Any]
    holdings: Sequence[Mapping[str, Any]]
    projects: Sequence[Project]
    available_savings: float | None
    risk_aversion: float
    retirement_profile: str | None
    num_scenarios: int
    catalog_id: str
    fingerprint: str


def page_independence(inputs: IndependenceInputs | None) -> None:
    """Questions propres à l'indépendance, puis résultat ; ``None`` : saisie incomplète."""
    page_header(
        "Indépendance financière", eyebrow="Vivre sans salaire", page='Independence',
        lead="L'âge où votre capital peut payer vos dépenses à la place de votre salaire, "
             "et ce qu'il faudrait pour y arriver plus tôt.",
    )
    if inputs is None:
        st.warning("Enregistrez d'abord votre profil et votre budget : l'indépendance dépend "
                   "de vos revenus et de vos dépenses.")
        return
    answers = _questions(inputs)
    if answers is not None:
        _calculate(inputs, answers)
    stored = st.session_state.get(STATE)
    if stored is None:
        return
    if stored['fingerprint'] != inputs.fingerprint:
        st.warning("Votre saisie a changé depuis ce calcul : relancez-le pour mettre à jour "
                   "le résultat.")
        return
    _display(stored['plan'], stored['success'], stored['level'])


def suggested_end_age(inputs: IndependenceInputs) -> int | None:
    """Âge de fin proposé : celui du Profil, sinon un âge prudent d'après l'Insee."""
    age = int(inputs.form['age'])
    suggested = inputs.form.get('death_age') or prudence_age(
        age, couple=bool(inputs.form.get('couple')))
    lowest = age + last_stop_year(inputs.form, inputs.budget) + 1
    return None if suggested is None else max(int(suggested), lowest)


def _questions(inputs: IndependenceInputs) -> dict[str, Any] | None:
    """Formulaire de la page ; ses réponses quand il est envoyé, sinon ``None``."""
    age = int(inputs.form['age'])
    earners = inputs.budget['earners']
    lowest = age + last_stop_year(inputs.form, inputs.budget) + 1
    with st.form("independence_form", border=True):
        left, right = st.columns(2)
        end_age = left.number_input(
            "Votre capital doit tenir jusqu'à (âge)", lowest, MAX_PROJECTION_AGE,
            suggested_end_age(inputs), 1,
            key="independence_end_age",
            help="L'âge de fin de votre Profil s'il est saisi ; sinon celui que vous (ou l'un "
                 "de vous deux) n'atteindrez qu'une fois sur dix, d'après l'Insee.")
        level = right.radio("Il doit tenir au moins", list(LEVELS), format_func=LEVELS.__getitem__,
                            index=list(LEVELS).index(DEFAULT_LEVEL), key="independence_level")
        counted = st.checkbox(
            "Compter ma pension de retraite, réduite aux années travaillées", value=True,
            key="independence_pension")
        worked: list[float | None] = []
        for k, earner in enumerate(earners):
            who = f" (adulte {k + 1})" if len(earners) > 1 else ""
            if earner.get('retirement_year') is None:
                st.caption(f"Pas de date de retraite au Budget{who} : aucune pension n'est "
                           "comptée.")
                worked.append(None)
                continue
            worked.append(st.number_input(
                f"Années déjà travaillées{who}", 0, 60, None, 1, key=f"independence_worked{k}",
                help="Vides, aucune pension n'est comptée. Votre relevé de carrière est sur "
                     "info-retraite.fr."))
        sent = st.form_submit_button("Calculer", type="primary")
    if not sent:
        return None
    if end_age is None:
        st.error("Indiquez l'âge jusqu'auquel votre capital doit tenir.")
        return None
    return {'end_age': int(end_age), 'level': level,
            'years_worked': [w if counted else None for w in worked]}


def _calculate(inputs: IndependenceInputs, answers: Mapping[str, Any]) -> None:
    """Calculer et garder le résultat avec la saisie qui l'a produit."""
    st.session_state[STATE] = None
    try:
        with st.spinner("Calcul en cours..."):
            plan = prepare_independence(
                inputs.form, inputs.budget, holdings=inputs.holdings, projects=inputs.projects,
                available_savings=inputs.available_savings, end_age=answers['end_age'],
                years_worked=answers['years_worked'], num_scenarios=inputs.num_scenarios,
                catalog_id=inputs.catalog_id, risk_aversion=inputs.risk_aversion,
                retirement_profile=inputs.retirement_profile)
            success = success_by_year(plan)
    except (ValueError, NotImplementedError) as error:
        st.error(f"Calcul impossible : {error}")
        return
    st.session_state[STATE] = {'fingerprint': inputs.fingerprint, 'plan': plan,
                               'success': success, 'level': answers['level']}


#: Années de travail du couple de l'exemple (``data/saisie-independance.json``) : elles
#: ne font pas partie de la saisie, la page les demande.
EXAMPLE_YEARS_WORKED = 15


def calculate_example(inputs: IndependenceInputs) -> None:
    """
    Calculer la saisie d'exemple avec les réponses que la page propose, comme si
    l'utilisateur avait rempli le formulaire ; il les retrouve à l'écran.
    """
    for k in range(len(inputs.budget['earners'])):
        st.session_state[f"independence_worked{k}"] = EXAMPLE_YEARS_WORKED
    end_age = suggested_end_age(inputs)
    if end_age is None:
        raise ValueError("Exemple sans âge de fin : ajoutez death_age à sa saisie.")
    _calculate(inputs, {
        'end_age': end_age, 'level': DEFAULT_LEVEL,
        'years_worked': [EXAMPLE_YEARS_WORKED] * len(inputs.budget['earners'])})


def answer_text(plan: IndependencePlan, success: Sequence[float], level: float) -> tuple[str, str]:
    """La réponse en une phrase, et ce qu'elle veut dire."""
    reached = earliest_age(plan, success, level)
    pension = any(w is not None for w in plan.years_worked)
    meaning = (
        f"Votre capital paierait vos dépenses jusqu'à {plan.end_age} ans dans au moins "
        f"{fr_percent(level, 0)} des scénarios, "
        + ("pension réduite comprise." if pension else "sans compter de pension.")
    )
    if reached is None:
        last = plan.age + plan.last_stop
        return (
            f"Pas d'indépendance avant <b>{last} ans</b>",
            f"En travaillant jusqu'à {last} ans, votre capital tiendrait jusqu'à "
            f"{plan.end_age} ans dans {fr_percent(success[-1], 0)} des scénarios, moins que les "
            f"{fr_percent(level, 0)} demandés"
            + ("." if pension else ", sans compter de pension."),
        )
    if reached == plan.age:
        return "Vous pourriez arrêter de travailler <b>dès aujourd'hui</b>", meaning
    return f"Vous pourriez arrêter de travailler à <b>{reached} ans</b>", meaning


def success_chart(plan: IndependencePlan, success: Sequence[float], level: float) -> go.Figure:
    """Part des scénarios où le capital tient, selon l'âge d'arrêt."""
    ages = [plan.age + year for year in range(len(success))]
    fig = go.Figure(go.Scatter(
        x=ages, y=list(success), mode='lines+markers', line={'color': PRIMARY, 'width': 3},
        hovertemplate="Arrêt à %{x} ans : le capital tient dans %{y:.0%} des scénarios"
                      "<extra></extra>"))
    fig.add_hline(y=level, line_dash='dash', line_color=MUTED,
                  annotation_text=f"Niveau demandé : {fr_percent(level, 0)}",
                  annotation_position='top left')
    fig.update_xaxes(title="Âge où vous arrêtez de travailler")
    fig.update_yaxes(tickformat='.0%', range=[0, 1.08])
    fig.update_layout(height=340, margin={'t': 16}, showlegend=False)
    return fig


def condition_rows(found: Conditions, *, age: int) -> list[tuple[str, str]]:
    """Conditions d'un arrêt à un âge donné : une ligne par moyen, en français."""
    def monthly(value: float | None) -> str:
        return OUT_OF_REACH if value is None else f"{fr_euros(value)} de moins par mois"

    rows = [("Votre capital à cet âge", f"{fr_euros(found.median_capital)} (médiane)")]
    if found.required_capital is None:
        rows.append(("Capital nécessaire", OUT_OF_REACH))
    else:
        multiple = draw_multiple(found.required_capital, found.yearly_draw)
        rows.append(("Capital nécessaire", fr_euros(found.required_capital) + (
            "" if multiple is None else
            f", soit {fr_amount(multiple)} fois ce qu'il paie la première année")))
    rows.append(("Ce que le capital paie la première année",
                 fr_euros(found.yearly_draw) if found.yearly_draw > 0
                 else "Rien : vos autres revenus suffisent"))
    if found.less_before is not None or found.stop_year > 0:
        rows.append((f"Ou épargner plus : dépenser moins jusqu'à {age} ans, puis comme "
                     "aujourd'hui", monthly(found.less_before)))
    rows.append((f"Ou vivre avec moins à partir de {age} ans", monthly(found.less_after)))
    rows.append(("Ou dépenser moins dès aujourd'hui et pour toujours",
                 monthly(found.less_always)))
    return rows


def _display(plan: IndependencePlan, success: Sequence[float], level: float) -> None:
    answer, meaning = answer_text(plan, success, level)
    st.markdown(f'<p class="fy-answer">{answer}</p><p class="fy-range">{meaning}</p>',
                unsafe_allow_html=True)
    st.markdown("### Plus vous arrêtez tard, plus le capital tient")
    st.plotly_chart(success_chart(plan, success, level), use_container_width=True,
                    config=PLOTLY_CONFIG)

    st.markdown("### Et pour arrêter à un autre âge ?")
    reached = earliest_age(plan, success, level)
    last = plan.age + plan.last_stop
    # Cinq ans plus tôt que la réponse : la première question qu'on se pose ensuite.
    default = max((last if reached is None else reached) - 5, plan.age)
    target = st.slider("Âge visé", plan.age, last, default, key="independence_target",
                       format="%d ans") if last > plan.age else last
    key = (target, level)
    computed = st.session_state[STATE].setdefault('conditions', {})
    if key not in computed:
        with st.spinner("Recherche des conditions..."):
            computed[key] = conditions(plan, target - plan.age, level)
    found = computed[key]
    if found.success >= level:
        st.success(f"À {target} ans, votre capital tient déjà dans "
                   f"{fr_percent(found.success, 0)} des scénarios : aucun effort de plus.")
        rows = condition_rows(found, age=target)[:3]
    else:
        st.markdown(
            f"À {target} ans, votre capital tiendrait dans "
            f"**{fr_percent(found.success, 0)}** des scénarios. Pour atteindre "
            f"{fr_percent(level, 0)}, un seul de ces moyens suffit :")
        rows = condition_rows(found, age=target)
    st.markdown('<table class="fy-compare"><tbody>' + "".join(
        f"<tr><th>{label}</th><td>{value}</td></tr>" for label, value in rows
    ) + "</tbody></table>", unsafe_allow_html=True)
    st.caption(
        "Montants en euros d'aujourd'hui, impôt des retraits compris. Une règle connue, dite "
        "« des 4 % », demande 25 fois les dépenses annuelles : elle vient de marchés "
        "américains, sur 30 ans, avant impôt. Le multiple ci-dessus est calculé pour vous, "
        "avec votre durée, votre impôt, vos placements et votre prudence (page Profil).")
    with st.expander("Ce que ce calcul suppose et ne compte pas"):
        st.markdown(
            "Tous les adultes du foyer arrêtent la même année. Vos dépenses restent celles du "
            "Budget et suivent les prix de chaque scénario. Chaque année, vos loyers et "
            "pensions paient d'abord ; le capital paie le reste, impôt compris. Si le capital "
            "s'épuise une seule année, le scénario compte comme un échec.")
        for gap in independence_gaps(plan):
            st.markdown(f"- {gap}")
