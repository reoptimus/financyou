"""
Validation du brouillon en trois couches, avant tout affichage à l'utilisateur.

1. Provenance : chaque valeur cite une phrase que l'utilisateur a vraiment écrite.
2. Forme : la saisie respecte le schéma ``financyou-saisie/1`` (types, bornes,
   listes fermées), jusqu'aux sous-champs.
3. Cohérence : les règles qui lient plusieurs champs, celles que la page Profil
   et la page Budget de l'application appliquent.

Chaque problème est une phrase qui dit quoi corriger : elle est renvoyée au
modèle, qui doit corriger ou poser la question, jamais deviner.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from typing import Any

from investment_calculator.saisie import input_errors

__all__ = ["coherence_errors", "form_errors", "missing_quotes", "normalize"]


def normalize(text: str) -> str:
    """Texte comparable : minuscules, espaces réduites, apostrophes unifiées."""
    text = unicodedata.normalize("NFKC", text).replace("’", "'").lower()
    return re.sub(r"\s+", " ", text).strip()


def missing_quotes(sources: Mapping[str, str], user_messages: Iterable[str]) -> list[str]:
    """
    Couche 1. Les champs dont la citation est vide ou introuvable dans les
    messages de l'utilisateur, chacun avec la consigne de correction.
    """
    said = normalize("\n".join(user_messages))
    problems = []
    for path, quote in sources.items():
        if not normalize(quote):
            problems.append(f"{path} : citation vide. Citez la phrase de l'utilisateur, "
                            "ou demandez-lui la valeur.")
        elif normalize(quote) not in said:
            problems.append(f"{path} : la citation « {quote} » ne figure pas dans les "
                            "messages de l'utilisateur. Citez ses mots exacts, ou "
                            "demandez-lui la valeur.")
    return problems


def incomplete(error: str) -> bool:
    """
    Vrai pour un écart de schéma qui dit seulement qu'une valeur manque encore :
    champ absent, ou aucun adulte saisi pour l'instant.
    """
    return "is a required property" in error or (
        error.startswith("budget/earners :") and "should be non-empty" in error)


def form_errors(inputs: Mapping[str, Any]) -> list[str]:
    """Couche 2. Écarts au schéma de saisie, un par champ."""
    return input_errors(dict(inputs))


def coherence_errors(inputs: Mapping[str, Any]) -> list[str]:
    """Couche 3. Règles entre champs ; liste vide quand tout est cohérent."""
    problems: list[str] = []
    form = inputs.get("form") or {}
    budget = inputs.get("budget") or {}
    age, retirement = form.get("age"), form.get("retirement_age")
    if age is not None and retirement is not None and retirement <= age:
        problems.append(f"form : retraite à {retirement} ans pour un âge de {age} ans. "
                        "Vérifiez l'âge et l'âge de départ avec l'utilisateur.")
    death = form.get("death_age")
    if death is not None and retirement is not None and death <= retirement:
        problems.append(f"form.death_age : projection jusqu'à {death} ans, avant ou à la "
                        f"retraite ({retirement} ans). Laissez-la vide ou demandez un âge "
                        "postérieur.")
    earners = budget.get("earners") or []
    if "couple" in form and earners:
        expected = 2 if form["couple"] else 1
        if len(earners) != expected:
            problems.append(f"budget.earners : {len(earners)} adulte(s) pour un foyer "
                            f"{'en couple' if form['couple'] else 'seul'} ({expected} "
                            "attendu(s)). Renseignez chaque adulte du foyer.")
    if budget.get("retirement_expenses_ratio") is not None:
        if budget.get("expenses_follow_income"):
            problems.append("budget.retirement_expenses_ratio : dépenses à la retraite "
                            "saisies alors que les dépenses suivent les revenus. Gardez "
                            "l'un ou l'autre, selon ce qu'a dit l'utilisateur.")
        if any(e.get("retirement_year") is None for e in earners):
            problems.append("budget.retirement_expenses_ratio : indiquez dans combien "
                            "d'années chaque adulte part à la retraite.")
    for i, earner in enumerate(earners):
        if earner.get("retirement_year") is not None and earner.get("replacement_rate") is None:
            problems.append(f"budget.earners[{i}] : départ à la retraite sans taux de "
                            "remplacement de la pension. Demandez ce taux à l'utilisateur, "
                            "ou remettez years_to_retirement à null s'il n'en a pas parlé.")
    if (budget.get("children_ages") or budget.get("future_children")) and \
            budget.get("children_end_age") is None:
        problems.append("budget.children_end_age : enfants saisis sans l'âge auquel ils "
                        "cesseront d'être à charge. Demandez-le à l'utilisateur.")
    home = budget.get("home") or {}
    if home.get("owner") and budget.get("rent"):
        problems.append("budget.rent : loyer saisi pour un propriétaire de sa résidence "
                        "principale. Vérifiez le statut du logement.")
    if home and not home.get("owner") and (home.get("value") is not None or home.get("loan")):
        problems.append("budget.home : valeur ou crédit saisis pour un locataire. "
                        "Vérifiez le statut du logement.")
    adults = len(earners) if earners else (2 if form.get("couple") else 1)
    for i, change in enumerate(inputs.get("work_changes") or []):
        if change.get("earner", 0) >= adults:
            problems.append(f"work_changes[{i}] : changement pour l'adulte "
                            f"{change['earner'] + 1}, le foyer en compte {adults}. "
                            "Vérifiez de qui il s'agit.")
    for i, prop in enumerate(inputs.get("properties") or []):
        if prop.get("down_payment", 0) > prop.get("price", 0):
            problems.append(f"properties[{i}] : apport supérieur au coût total. Vérifiez les "
                            "deux montants avec l'utilisateur.")
        if prop.get("landlord_status") and inputs.get("rental_regime") != "real_regime":
            problems.append(f"properties[{i}] : statut de bailleur conventionné au "
                            "micro-foncier ; l'application ne l'accepte qu'au régime réel. "
                            "Vérifiez le régime avec l'utilisateur.")
    return problems
