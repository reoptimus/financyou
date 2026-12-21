"""
Page « Assistant » : remplir le profil et le budget en conversation.

Visible seulement avec ``FINANCYOU_ASSISTANT=1``. L'assistant remplit un
brouillon ; rien ne touche la saisie avant « Appliquer à ma saisie », et les
pages Profil et Budget restent l'écran de vérification.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import streamlit as st

from investment_calculator.saisie import FORMAT, dump_inputs, input_errors, load_inputs

ENV_FLAG = "FINANCYOU_ASSISTANT"

# Libellés des champs que l'assistant cite, dans les mots des pages Profil et Budget.
FIELD_LABELS = {
    "age": "Âge",
    "retirement_age": "Âge de départ à la retraite",
    "couple": "Imposition en couple",
    "projection_end_age": "Projection jusqu'à l'âge de",
    "max_equity_pct": "Part maximale d'actions",
    "min_bond_pct": "Part minimale d'obligations",
    "taxable_income": "Revenu net imposable",
    "annual_growth_pct": "Hausse annuelle du revenu",
    "years_to_retirement": "Retraite dans",
    "replacement_rate_pct": "Pension en % du dernier revenu",
    "housing": "Logement",
    "children_ages": "Âges des enfants",
    "children_end_age": "Enfants à charge jusqu'à",
    "future_children_in_years": "Naissances prévues",
    "childcare_cost": "Frais de garde",
    "current_expenses": "Dépenses courantes",
    "expenses_follow_income": "Dépenses qui suivent les revenus",
    "retirement_expenses_pct": "Dépenses à la retraite",
    "placement": "Placement",
    "value": "Valeur",
    "contributions": "Versements",
    "years_held": "Ancienneté",
    "available_savings": "Épargne disponible pour les projets",
    "answers": "Réponses du projet",
    "funding_priority": "Enjeu du projet",
    "payment": "Échéance",
    "rate_pct": "Taux",
    "years_left": "Années restantes",
    "purchase_in_years": "Achat dans",
    "total_cost": "Coût total, frais compris",
    "property_value": "Valeur du bien",
    "down_payment": "Apport",
    "loan_rate_pct": "Taux du crédit",
    "loan_years": "Durée du crédit",
    "rent": "Loyer hors charges",
    "collected_pct": "Part du loyer encaissée",
    "owner_charges": "Charges du propriétaire",
    "rent_growth_pct": "Hausse du loyer",
    "landlord_status": "Conventionnement",
    "housing_type": "Neuf ou ancien rénové",
    "rental_regime": "Régime des loyers",
    "earner": "Adulte concerné",
    "start_in_years": "Début dans",
    "years": "Durée",
    "worked_pct": "Part travaillée",
}
# Rubriques, pour les éléments de liste et pour « rien dans cette rubrique ».
SECTION_LABELS = {
    "holdings": "Placement", "projects": "Projet", "loans": "Crédit",
    "properties": "Bien locatif", "work_changes": "Temps partiel ou congé",
    "risk": "Questionnaire de risque",
}
ADULTS = ("vous", "votre conjoint")


def enabled(environ: Mapping[str, str] | None = None) -> bool:
    """La page n'apparaît que si ``FINANCYOU_ASSISTANT=1``."""
    env = os.environ if environ is None else environ
    return env.get(ENV_FLAG) == "1"


def source_rows(sources: Mapping[str, str]) -> list[dict[str, str]]:
    """Chaque valeur remplie, avec la phrase de l'utilisateur qui la justifie."""
    rows = []
    for path, quote in sources.items():
        if path in SECTION_LABELS:
            label = f"{SECTION_LABELS[path]} : aucun"
        elif match := re.fullmatch(r"risk\.answers\[(\d+)\]", path):
            label = f"Question de risque {int(match.group(1)) + 1}"
        else:
            field = path.rsplit(".", 1)[-1]
            label = FIELD_LABELS.get(field, field)
            if match := re.search(r"earners\[(\d)\]", path):
                label += f" ({ADULTS[int(match.group(1))]})"
            elif match := re.match(r"(\w+)\[(\d+)\]", path):
                label = (f"{SECTION_LABELS.get(match.group(1), match.group(1))} "
                         f"{int(match.group(2)) + 1} : {label.lower()}")
        rows.append({"Valeur": label, "Ce que vous avez dit": quote})
    return rows


def with_draft(current: Mapping[str, Any], draft_inputs: Mapping[str, Any],
               scope: Sequence[str] = ("form", "budget")) -> dict[str, Any]:
    """
    La saisie de la session, dont les rubriques de ``scope`` sont remplacées
    par celles du brouillon ; les autres sont gardées. Le régime des loyers
    suit les biens locatifs.

    Raises:
        ValueError: la saisie obtenue ne respecte pas le contrat ; le message
            liste les écarts.
    """
    inputs = load_inputs(dump_inputs(current))
    for section in scope:
        inputs[section] = draft_inputs[section]
    if "properties" in scope:
        inputs["rental_regime"] = draft_inputs["rental_regime"]
    if errors := input_errors({"format": FORMAT, **inputs}):
        raise ValueError("Brouillon incomplet ou incohérent : " + " ; ".join(errors))
    return inputs


def _session() -> Any:
    """La conversation de la session, créée au premier message."""
    if "assistant_session" not in st.session_state:
        from financyou_assistant.draft import FULL, Draft
        from financyou_assistant.llm import LLMConfig, make_client
        from financyou_assistant.session import Session

        st.session_state.assistant_session = Session(make_client(LLMConfig.from_env()),
                                                     draft=Draft(scope=FULL))
        st.session_state.assistant_chat = []
    return st.session_state.assistant_session


def page_assistant(replace_inputs: Callable[[dict[str, Any]], None]) -> None:
    """La conversation, puis le brouillon et son application à la saisie."""
    st.markdown("## Remplir avec l'assistant")
    st.caption("Décrivez votre situation avec vos mots. L'assistant remplit votre saisie "
               "(profil, budget, épargne, projets, crédits, biens locatifs, rapport au "
               "risque) et pose ses questions s'il manque une information. Il ne "
               "calcule rien et ne donne aucun conseil. Vos messages sont transmis à "
               "Anthropic (Claude) pour être interprétés.")
    from financyou_assistant import KNOWN_GAPS

    for gap in KNOWN_GAPS:
        st.warning(f"Limitation connue : {gap}", icon=":material/gavel:")
    try:
        session = _session()
    except (ImportError, ValueError) as error:
        st.error(f"L'assistant n'est pas disponible : {error}")
        return
    for role, text in st.session_state.assistant_chat:
        with st.chat_message(role):
            st.markdown(text)
    if text := st.chat_input("Votre message"):
        st.session_state.assistant_chat.append(("user", text))
        with st.chat_message("user"):
            st.markdown(text)
        with st.chat_message("assistant"), st.spinner("L'assistant réfléchit..."):
            reply = session.send(text)
            st.markdown(reply.text)
        st.session_state.assistant_chat.append(("assistant", reply.text))
    _render_draft(session, replace_inputs)


def _render_draft(session: Any, replace_inputs: Callable[[dict[str, Any]], None]) -> None:
    from financyou_assistant.tools import draft_missing

    if not session.draft.sources:
        return
    with st.expander("Ce que l'assistant a noté", expanded=session.is_complete()):
        st.dataframe(source_rows(session.draft.sources), hide_index=True,
                     use_container_width=True)
        missing = draft_missing(session.draft)
        if missing:
            st.info(f"Encore à obtenir : {len(missing)} information(s). Continuez la "
                    "conversation.")
        for problem in session.problems():
            st.warning(problem)
    if not session.is_complete():
        return
    if st.button("Appliquer à ma saisie et vérifier", type="primary",
                 icon=":material/check:", use_container_width=True):
        try:
            inputs = with_draft(st.session_state.to_dict(), session.draft.inputs(),
                                session.draft.scope)
        except ValueError as error:
            st.error(str(error))
            return
        replace_inputs(inputs)
        # Les pages Profil et Budget servent d'écran de vérification.
        st.session_state.page = "Profile"
        st.rerun()
