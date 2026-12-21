"""
Accès protégé par mot de passe, pour un site en ligne non encore ouvert au public.

Sans ``FINANCYOU_PASSWORD``, l'application s'ouvre comme avant. Avec, elle
demande ce mot de passe une fois par session de navigateur.
"""

from __future__ import annotations

import hmac
import os

import streamlit as st

ENV_PASSWORD = "FINANCYOU_PASSWORD"


def password_ok(typed: str, expected: str) -> bool:
    """Compare en temps constant le mot de passe saisi à celui attendu."""
    return hmac.compare_digest(typed.encode(), expected.encode())


def require_password() -> None:
    """Arrête la page tant que le bon mot de passe n'a pas été saisi."""
    expected = os.environ.get(ENV_PASSWORD, "")
    if not expected or st.session_state.get("access_granted"):
        return
    st.markdown("## FinancYou")
    typed = st.text_input("Mot de passe", type="password")
    if typed and password_ok(typed, expected):
        st.session_state.access_granted = True
        st.rerun()
    if typed:
        st.error("Mot de passe incorrect. Vérifiez-le auprès de la personne qui vous l'a donné.")
    st.stop()
