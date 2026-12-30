"""
Contrat de saisie FinancYou : le format ``financyou-saisie/1``.

Sauvegarde de la saisie dans un fichier, puis rechargement.

Les prototypes R gardaient la saisie sous un pseudo, sur un serveur. Ici rien
n'est gardé côté serveur : l'utilisateur télécharge sa saisie (JSON) et la
recharge plus tard. Seule la saisie est sauvegardée, jamais un résultat :
une simulation se relance à partir de la saisie.

Le format est décrit champ par champ dans ``saisie.schema.json`` : c'est la
seule pièce partagée entre l'application et l'assistant de saisie, qui en tire
ses outils et sa validation. :func:`load_inputs` garde le contrôle rubrique par
rubrique qu'il a toujours fait ; :func:`validate_inputs` applique le schéma
complet, jusqu'aux sous-champs.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from functools import cache
from pathlib import Path
from typing import Any

__all__ = [
    "FORMAT", "SAVED_KEYS", "SCHEMA_PATH", "dump_inputs", "input_errors", "load_inputs",
    "load_schema", "validate_inputs",
]

SCHEMA_PATH = Path(__file__).with_name("saisie.schema.json")

FORMAT = "financyou-saisie/1"

# Clés de l'état de session qui portent la saisie, et le type attendu de chacune.
SAVED_KEYS: dict[str, tuple[type, ...]] = {
    'form': (dict, type(None)),
    'holdings': (list,),
    'projects': (list,),
    'available_savings': (int, float, type(None)),
    'budget': (dict, type(None)),
    'loans': (list,),
    'properties': (list,),
    'work_changes': (list,),
    'rental_regime': (str,),
    # Rapport au risque (ADR 0006) : réponses au questionnaire, curseur expert,
    # profil de l'épargne retraite. Absent des fichiers plus anciens.
    'risk': (dict, type(None)),
    # Budget carbone (ADR 0011) : logement, voitures et déplacements du foyer.
    # Facultatif, absent des fichiers plus anciens.
    'carbon': (dict, type(None)),
    # Divorce ou séparation (ADR 0013). Facultatif, absent des fichiers plus anciens.
    'divorce': (dict, type(None)),
}


def dump_inputs(state: Mapping[str, Any]) -> str:
    """Saisie de la session, en JSON lisible, avec son format."""
    payload = {'format': FORMAT, **{key: state.get(key) for key in SAVED_KEYS}}
    return json.dumps(payload, ensure_ascii=False, indent=2)


def load_inputs(text: str | bytes) -> dict[str, Any]:
    """
    Saisie relue depuis un fichier produit par :func:`dump_inputs`.

    Raises:
        ValueError: fichier illisible, d'un autre format, ou dont une rubrique
            n'a pas le type attendu ; le message dit laquelle.
    """
    try:
        payload = json.loads(text)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise ValueError(
            f"Fichier de saisie illisible ({error}) : rechargez un fichier "
            "téléchargé depuis FinancYou."
        ) from error
    if not isinstance(payload, dict) or payload.get('format') != FORMAT:
        found = payload.get('format') if isinstance(payload, dict) else None
        raise ValueError(
            f"Format de saisie {found!r} au lieu de {FORMAT!r} : ce fichier ne vient "
            "pas de cette version de FinancYou."
        )
    inputs = {}
    for key, types in SAVED_KEYS.items():
        value = payload.get(key)
        if value is None and key in ('holdings', 'projects', 'loans', 'properties', 'work_changes'):
            value = []
        if value is None and key == 'rental_regime':
            value = 'micro_foncier'
        if not isinstance(value, types) or isinstance(value, bool):
            raise ValueError(
                f"Rubrique « {key} » invalide dans le fichier de saisie : "
                f"{type(value).__name__} au lieu de {' ou '.join(t.__name__ for t in types)}."
            )
        inputs[key] = value
    for key in ('carbon', 'divorce'):
        if inputs[key] is not None:
            # Rubrique toujours écrite en entier : on peut la contrôler jusqu'au champ.
            validate_inputs({'format': FORMAT, key: inputs[key]})
    return inputs


@cache
def load_schema() -> dict[str, Any]:
    """Schéma JSON du format de saisie (chargé une fois)."""
    schema: dict[str, Any] = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return schema


def input_errors(payload: Any) -> list[str]:
    """
    Écarts d'une saisie au schéma, un par ligne, au format « chemin : message »,
    dans l'ordre des chemins. Liste vide : la saisie respecte le schéma.
    """
    import jsonschema

    validator = jsonschema.Draft202012Validator(load_schema())
    # Une rubrique facultative (« null ou objet ») échoue en bloc : on descend
    # jusqu'au sous-champ fautif, pour que le message le nomme.
    errors = sorted(
        (_deepest(error) for error in validator.iter_errors(payload)),
        key=lambda e: [str(p) for p in e.absolute_path],
    )
    return [
        f"{'/'.join(str(p) for p in error.absolute_path) or '<racine>'} : {error.message}"
        for error in errors
    ]


def _deepest(error: Any) -> Any:
    """L'erreur la plus précise sous une alternative (``oneOf``) qui a échoué en bloc."""
    while error.context:
        # La branche « null » est écartée : c'est l'autre que l'utilisateur visait.
        branches = [e for e in error.context if e.validator_value != "null"] or error.context
        error = max(branches, key=lambda e: len(e.absolute_path))
    return error


def validate_inputs(payload: Any) -> None:
    """
    Vérifie une saisie complète (avec sa clé ``format``) contre le schéma.

    Raises:
        ValueError: la saisie s'écarte du schéma ; le message nomme chaque champ
            fautif (dix au plus) et renvoie au schéma pour la forme attendue.
    """
    errors = input_errors(payload)
    if errors:
        details = "\n".join(f"  - {line}" for line in errors[:10])
        more = f"\n  ... et {len(errors) - 10} autre(s)" if len(errors) > 10 else ""
        raise ValueError(
            f"Saisie non conforme au format {FORMAT} :\n{details}{more}\n"
            f"Corrigez ces champs ; la forme attendue est décrite dans {SCHEMA_PATH.name}."
        )
