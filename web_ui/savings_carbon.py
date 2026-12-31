"""
Carbone financé par l'épargne, à l'écran (ADR 0017).

Un compteur à part, sous celui du foyer : les deux ne s'additionnent pas
(ADR 0011, point 2). Il porte sur l'épargne existante, telle que saisie
aujourd'hui, et montre toujours les deux mesures, sans et avec le scope 3.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import pandas as pd
import streamlit as st

from investment_calculator.financed_emissions import (
    FinancedEmissions,
    list_financed_emissions,
    load_financed_emissions,
)
from investment_calculator.modules.financed_footprint import (
    FinancedFootprint,
    MeasuredTotal,
    financed_footprint,
)
from web_ui.carbon_page import tonnes
from web_ui.theme import fr_euros

__all__ = ["display_savings_carbon", "financed_for", "savings_footprint", "savings_table"]

NOT_COMPUTED = "Non calculé"
DIRECT = "Sans le scope 3"
FULL = "Avec le scope 3"


def financed_for(country: str) -> FinancedEmissions | None:
    """Jeu validé le plus récent d'un pays, ou ``None`` s'il n'y en a pas."""
    candidates = [load_financed_emissions(i) for i in list_financed_emissions()]
    own = [f for f in candidates if f.document['country'] == country]
    return max(own, key=lambda f: f.id) if own else None


def savings_footprint(holdings: Sequence[Mapping[str, Any]], catalog: Any,
                      factors: FinancedEmissions) -> FinancedFootprint:
    """Émissions financées par l'épargne existante saisie."""
    rows = [(catalog.placement(h['placement']), float(h['value'])) for h in holdings]
    return financed_footprint([(p['label'], p['asset_class'], value) for p, value in rows],
                              factors)


def _cell(value: float | None) -> str:
    return NOT_COMPUTED if value is None else tonnes(value)


def savings_table(footprint: FinancedFootprint) -> pd.DataFrame:
    """Un avoir par ligne, les deux mesures côte à côte."""
    return pd.DataFrame([{
        "Placement": line.label, "Montant": fr_euros(line.amount),
        DIRECT: _cell(line.tonnes['scopes_1_2']), FULL: _cell(line.tonnes['scopes_1_2_3']),
    } for line in footprint.lines])


def _total(total: MeasuredTotal, amount: float) -> str:
    """« **3,4 t** par an », et le montant mesuré s'il ne couvre pas toute l'épargne."""
    if total.tonnes is None:
        return "non calculé"
    partial = ("" if total.covered == amount
               else f", pour {fr_euros(total.covered)} mesurés sur {fr_euros(amount)}")
    return f"**{tonnes(total.tonnes)}** par an{partial}"


def display_savings_carbon(holdings: Sequence[Mapping[str, Any]], catalog: Any,
                           factors: FinancedEmissions) -> None:
    """Les deux totaux, le détail par placement et les limites."""
    st.markdown("### Le carbone financé par votre épargne")
    if not holdings:
        st.info("Aucune épargne existante saisie : rien à compter. Ajoutez vos placements à la "
                "page « Épargne existante ».")
        return
    footprint = savings_footprint(holdings, catalog, factors)
    st.markdown(
        f"- {DIRECT} : {_total(footprint.totals['scopes_1_2'], footprint.amount)}\n"
        f"- {FULL} : {_total(footprint.totals['scopes_1_2_3'], footprint.amount)}")
    st.caption(
        "Sans le scope 3 : ce que les entreprises et les immeubles financés émettent "
        "directement, et leur énergie achetée. Avec le scope 3 : on ajoute leurs fournisseurs "
        "et l'usage de leurs produits, par exemple l'essence vendue par un pétrolier. Les "
        "mêmes tonnes y sont comptées plusieurs fois.")
    st.caption("Ce compteur est à part : ne l'additionnez pas à l'empreinte de votre foyer, qui "
               "contient déjà une partie de ces émissions.")
    st.markdown('<div style="overflow-x: auto">'
                f'{savings_table(footprint).to_html(classes="fy-compare", border=0, index=False)}'
                '</div>', unsafe_allow_html=True)
    st.caption("Tonnes de CO₂ équivalent par an, pour votre épargne existante d'aujourd'hui. "
               "L'épargne disponible à placer n'est pas comptée.")
    with st.expander("D'où viennent ces chiffres, et leurs limites"):
        seen = dict.fromkeys(
            f"{line.label} : mesuré sur « {line.reference} »."
            + (f" {line.missing_reason}" if line.missing_reason else "")
            for line in footprint.lines)
        st.markdown("\n".join(f"- {text}" for text in [*seen, *factors.known_gaps]))
        validation = factors.document['validation']
        st.caption(f"Émissions financées {factors.id}, validées par "
                   f"{validation['validated_by']} le {validation['validated_on']}.")
