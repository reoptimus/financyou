"""
Assistant de saisie FinancYou.

Transforme une conversation en un brouillon au format ``financyou-saisie/1``
(:mod:`investment_calculator.saisie`), que l'application applique après
validation par l'utilisateur. L'assistant ne calcule rien et ne recommande
rien : le moteur reste seul juge des chiffres.

Ce paquet n'importe pas Streamlit : la page de l'application l'utilise, pas
l'inverse.
"""

from investment_calculator.saisie import FORMAT

__all__ = ["DRAFT_FORMAT"]

# Format du brouillon produit : celui que l'application sait déjà recharger.
DRAFT_FORMAT = FORMAT
