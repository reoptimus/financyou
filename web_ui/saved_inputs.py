"""
Sauvegarde de la saisie : le contrat vit désormais dans
:mod:`investment_calculator.saisie`, partagé avec l'assistant de saisie.
Ce module le réexporte pour l'application et les tests existants.
"""

from investment_calculator.saisie import FORMAT, SAVED_KEYS, dump_inputs, load_inputs

__all__ = ["FORMAT", "SAVED_KEYS", "dump_inputs", "load_inputs"]
