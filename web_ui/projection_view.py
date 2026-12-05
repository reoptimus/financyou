"""
Textes de l'écran Projection, tirés des résultats sans aucun recalcul.

Le haut de l'écran répond en une phrase à la question de l'utilisateur :
combien aurai-je à l'âge de la retraite ? Les montants sont ceux de
``plan_tranches`` (patrimoine net de frais et d'impôts, projets payés),
arrondis au millier d'euros pour la lecture : la valeur exacte reste affichée
dans « Méthode et limites ».
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from web_ui.theme import fr_euros

__all__ = ["ROUNDING", "describe_example", "headline", "rounded_euros"]

# Arrondi de lecture des montants de la phrase-réponse, en euros.
ROUNDING = 1_000


def rounded_euros(value: float) -> str:
    """Montant arrondi au millier d'euros, à la française (237 917 donne « 238 000 € »)."""
    return fr_euros(round(value / ROUNDING) * ROUNDING)


def headline(statistics: Mapping[str, Any], *, age: int, horizon: int) -> dict[str, str]:
    """
    Phrase-réponse et fourchette, en HTML court.

    Args:
        statistics: ``plan['statistics']`` (patrimoine net à l'horizon, après
            impôt de sortie).
        age: âge actuel saisi au profil.
        horizon: durée de la projection, en années.

    Returns:
        ``answer`` (la médiane) et ``range`` (5 % à 95 % des scénarios, soit
        9 scénarios sur 10).
    """
    percentiles = statistics['percentiles']
    answer = (
        f"À {age + horizon} ans, votre patrimoine net serait d'environ "
        f"<b>{rounded_euros(statistics['median_terminal_wealth'])}</b> "
        "dans le scénario médian."
    )
    spread = (
        "Dans 9 scénarios sur 10, il serait compris entre "
        f"<strong>{rounded_euros(percentiles['5'])}</strong> et "
        f"<strong>{rounded_euros(percentiles['95'])}</strong>, après frais et impôts, "
        "épargne existante comprise, projets payés."
    )
    return {'answer': answer, 'range': spread}


def describe_example(inputs: Mapping[str, Any]) -> str:
    """
    Résumé en une phrase d'une saisie d'exemple, lu dans la saisie elle-même
    pour ne jamais décrire autre chose que ce qui est projeté.
    """
    form = inputs['form']
    budget = inputs['budget']
    income = sum(float(e['taxable_income']) for e in budget['earners'])
    parts = [
        f"{form['age']} ans, retraite à {form['retirement_age']} ans",
        f"{fr_euros(income)} de revenus imposables",
        f"{fr_euros(budget['current_expenses'])} de dépenses courantes par an",
    ]
    if budget.get('rent'):
        parts.append(f"un loyer de {fr_euros(float(budget['rent']) / 12)} par mois")
    placed = sum(float(h['value']) for h in inputs.get('holdings') or [])
    if placed:
        parts.append(f"{fr_euros(placed)} déjà placés")
    for project in inputs.get('projects') or []:
        parts.append(f"{project['name'].lower()} de {fr_euros(project['initial_payment'])} "
                     f"dans {project['start_year']} ans")
    household = "couple imposé ensemble" if form.get('couple') else "personne seule"
    return (f"Exemple fictif : {household}, " + ", ".join(parts)
            + ". L'épargne en découle. Saisissez votre profil pour remplacer l'exemple.")
