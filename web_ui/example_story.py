"""
Récit de la saisie d'exemple « foyer à contraintes multiples » : ce que le
foyer prévoit, ce que cela pèse sur son épargne année par année, et comment le
plan par tranches y répond.

Tout est lu dans la saisie et dans le résultat du calcul : aucun montant n'est
écrit ici. Changer la saisie d'exemple change le récit.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from web_ui.theme import fr_euros, fr_percent

__all__ = ["SMALL_WITHDRAWAL", "example_story"]

# Seuil de lecture : les retraits plus petits sont comptés, pas détaillés. Ce
# n'est qu'un choix d'affichage ; le détail reste dans l'onglet « Vos projets ».
SMALL_WITHDRAWAL = 1_000.0


def _situation(inputs: Mapping[str, Any], when: Callable[[int], str]) -> list[str]:
    """Ce que le foyer prévoit, lu dans la saisie."""
    form, budget = inputs['form'], inputs['budget']
    income = sum(float(e['taxable_income']) for e in budget['earners'])
    adults = "Un couple" if form.get('couple') else "Une personne seule"
    lines = [
        f"{adults} de {form['age']} ans, retraite à {form['retirement_age']} ans"
        + ("" if form.get('death_age') is None
           else f", projection jusqu'à {form['death_age']} ans") + " : "
        f"{fr_euros(income)} de revenus imposables, {fr_euros(budget['current_expenses'])} "
        "de dépenses courantes par an."
    ]
    ages = budget.get('children_ages') or []
    if ages:
        listed = " et ".join(f"{a} ans" for a in sorted(ages))
        lines.append(
            f"{len(ages)} enfant(s) de {listed}, à charge jusqu'à "
            f"{budget['children_end_age']} ans : les dépenses suivent la taille du foyer, "
            "puis baissent quand chacun part."
        )
    for project in inputs.get('projects') or []:
        answers = project.get('answers') or {}
        if project.get('template') == 'studies':
            lines.append(
                f"{project['name']} : {fr_euros(answers['annual_cost'])} par an pendant "
                f"{int(answers['years'])} ans, à partir de {when(project['start_year'])}."
            )
        else:
            lines.append(f"{project['name']} : à partir de {when(project['start_year'])}.")
    for change in inputs.get('work_changes') or []:
        lines.append(
            f"{change['name']} de l'adulte {change['earner'] + 1} en "
            f"{when(change['start_year'])}, pendant {change['years']} an(s), "
            f"{fr_percent(change['worked_share'], 0)} travaillé : son salaire baisse "
            "d'autant cette année-là."
        )
    home = budget.get('home') or {}
    if home.get('owner') and home.get('loan'):
        lines.append(
            f"Résidence principale de {fr_euros(home['value'])}, crédit de "
            f"{fr_euros(home['loan']['annual_payment'] / 12)} par mois pendant encore "
            f"{home['loan']['years_left']} ans."
        )
    for prop in inputs.get('properties') or []:
        rented = ("" if prop['gross_yield']
                  else " Sans loyer : ce bien est saisi dans la page Locatif.")
        lines.append(
            f"{prop['name']}, achat en {when(prop['purchase_year'])} : "
            f"{fr_euros(prop['price'])} frais compris, {fr_euros(prop['down_payment'])} "
            f"d'apport, crédit à {fr_percent(prop['loan_rate'])} sur {prop['loan_years']} ans, "
            f"{fr_euros(prop['annual_charges'])} de charges par an.{rented}"
        )
    return lines


def _constraints(inputs: Mapping[str, Any], results: Mapping[str, Any],
                 when: Callable[[int], str]) -> list[str]:
    """Ce que ces projets pèsent sur l'épargne, lu dans le budget calculé."""
    table = results['budget']['table']
    savings = table['free_savings']
    lines = []
    for change in inputs.get('work_changes') or []:
        year = int(change['start_year'])
        lines.append(
            f"{change['name']} ({when(year)}) : l'épargne de l'année passe de "
            f"{fr_euros(savings.loc[year - 1])} à {fr_euros(savings.loc[year])}."
            if year >= 1 else
            f"{change['name']} ({when(year)}) : épargne de l'année {fr_euros(savings.loc[year])}."
        )
    for prop in inputs.get('properties') or []:
        year = int(prop['purchase_year'])
        lines.append(
            f"Achat de « {prop['name']} » ({when(year)}) : l'apport de "
            f"{fr_euros(table.loc[year, 'down_payments'])}, la première annuité et les "
            f"charges laissent une épargne de {fr_euros(savings.loc[year])} cette année-là ; "
            f"les annuités des crédits du foyer atteignent "
            f"{fr_euros(table.loc[year, 'loan_payments'])} par an."
        )
    funding = results['funding']
    small = funding[funding['amount'] < SMALL_WITHDRAWAL]
    for row in funding[funding['amount'] >= SMALL_WITHDRAWAL].itertuples():
        lines.append(
            f"{when(row.year)} : {fr_euros(row.amount)} à retirer ({row.reason}). La tranche "
            f"placée pour cette date suffit dans {fr_percent(row.funded_share, 0)} des scénarios."
        )
    if len(small):
        lines.append(f"{len(small)} autre(s) retrait(s) de moins de "
                     f"{fr_euros(SMALL_WITHDRAWAL)} : détail dans l'onglet « Vos projets ».")
    return lines


def _answer(results: Mapping[str, Any]) -> list[str]:
    """Comment le plan par tranches répond, lu dans la courbe de capital."""
    tranches = results['capital_timeline']['tranches']
    dated = [t for t in tranches if t.withdrawal_year is not None]
    kept = [t for t in tranches if t.withdrawal_year is None]
    lines = [
        f"L'épargne cumulée est découpée en {len(tranches)} tranches : {len(dated)} "
        f"seront retirées avant la retraite pour payer ces dépenses, {len(kept)} restent "
        "placées jusqu'à la retraite.",
        "Chaque tranche est placée selon sa propre durée : une somme retirée dans "
        "quelques années n'est pas placée comme celle de la retraite. Un calcul sur un "
        "seul horizon ne voit pas cette différence. La répartition de chaque durée est "
        "dans l'onglet « Vos placements ».",
    ]
    low = float(results['capital_timeline']['capital'].min())
    lines.append(
        f"Au plus bas, l'épargne cumulée descend à {fr_euros(low)} : avancer une dépense, "
        "par exemple l'achat du bien, peut rendre le plan impossible à financer. "
        "Essayez : l'application refuse alors le calcul et dit combien il manque."
    )
    return lines


def example_story(inputs: Mapping[str, Any], results: Mapping[str, Any] | None,
                  when: Callable[[int], str]) -> list[tuple[str, list[str]]]:
    """
    Récit de la saisie d'exemple, en sections ``(titre, lignes)``.

    Sans résultat, seule la situation est décrite : les contraintes et la
    réponse se lisent dans le calcul.

    Args:
        inputs: la saisie (format de :mod:`web_ui.saved_inputs`).
        results: le résultat de ``run_projection`` sur cette saisie, ou ``None``.
        when: traduit une année « dans n ans » en année civile et en âge.
    """
    sections = [("La situation", _situation(inputs, when))]
    if results is not None and 'budget' in results:
        sections.append(("Ce que cela pèse, année par année", _constraints(inputs, results, when)))
        sections.append(("Comment FinancYou y répond", _answer(results)))
    return sections
