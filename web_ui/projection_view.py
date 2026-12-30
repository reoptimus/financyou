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

import numpy as np
import pandas as pd

from investment_calculator.modules.purchasing_power import CASH
from web_ui.theme import fr_amount, fr_euros, fr_percent

__all__ = [
    "DEFAULT_UNIT", "ROUNDING", "UNITS", "describe_example", "family_inflow_text",
    "family_view_summary", "headline", "in_unit",
    "heirs_optimization_gain", "real_values_table",
    "rounded_euros", "transmission_summary", "unit_explanation",
]

# Arrondi de lecture des montants de la phrase-réponse, en euros.
ROUNDING = 1_000

# Unités d'affichage du patrimoine. Les euros de l'époque (euros courants)
# sont ceux de chaque année future ; les euros d'aujourd'hui (euros constants)
# ont le pouvoir d'achat d'aujourd'hui.
UNITS = {'today': "Euros d'aujourd'hui", 'current': "Euros de l'époque"}
DEFAULT_UNIT = 'today'

# L'unité, dite dans la phrase-réponse à côté du chiffre.
UNIT_NOTES = {
    'today': "en euros d'aujourd'hui",
    'current': "en euros de l'époque",
}


def in_unit(results: Mapping[str, Any], unit: str) -> dict[str, Any]:
    """
    Statistiques, bandes et versements du résultat dans l'unité choisie, sans
    recalcul : les euros d'aujourd'hui sont calculés par le moteur
    (``plan['todays_euros']``), scénario par scénario.

    Returns:
        ``statistics`` (patrimoine net à l'horizon), ``wealth_bands``, ``paid_in``.
    """
    if unit not in UNITS:
        raise ValueError(f"Unité inconnue : {unit!r}. Choisissez parmi {list(UNITS)}.")
    plan = results['plan']
    if unit == 'current':
        return {'statistics': plan['statistics'], 'wealth_bands': results['wealth_bands'],
                'paid_in': results.get('paid_in')}
    todays = results['todays_euros']
    return {'statistics': plan['todays_euros']['statistics'],
            'wealth_bands': todays['wealth_bands'], 'paid_in': todays['paid_in']}


def unit_explanation(plan: Mapping[str, Any], *, age: int) -> str:
    """
    Ce que veut dire « euros d'aujourd'hui » pour ce calcul, chiffres du
    moteur à l'appui (indice des prix médian à l'horizon, inflation médiane).
    """
    todays = plan['todays_euros']
    prices = float(np.median(np.asarray(todays['price_index'])[:, -1]))
    return (
        f"D'ici vos {age + int(plan['horizon'])} ans, les prix seraient multipliés par "
        f"{fr_amount(prices, 2)} dans le scénario médian (inflation simulée de "
        f"{fr_percent(todays['median_inflation'], 1)} par an). En euros d'aujourd'hui, chaque "
        "scénario est corrigé de sa propre inflation : le montant se compare à ce que "
        "vous pouvez acheter aujourd'hui. En euros de l'époque, rien n'est corrigé."
    )


def rounded_euros(value: float) -> str:
    """Montant arrondi au millier d'euros, à la française (237 917 donne « 238 000 € »)."""
    return fr_euros(round(value / ROUNDING) * ROUNDING)


def headline(
    statistics: Mapping[str, Any], *, age: int, horizon: int, unit: str = DEFAULT_UNIT
) -> dict[str, str]:
    """
    Phrase-réponse et fourchette, en HTML court.

    Args:
        statistics: ``plan['statistics']`` (patrimoine net à l'horizon, après
            impôt de sortie).
        age: âge actuel saisi au profil.
        horizon: durée de la projection, en années.
        unit: unité des montants de ``statistics`` (clé de :data:`UNITS`),
            dite dans la phrase.

    Returns:
        ``answer`` (la médiane) et ``range`` (5 % à 95 % des scénarios, soit
        9 scénarios sur 10).
    """
    percentiles = statistics['percentiles']
    answer = (
        f"À {age + horizon} ans, votre patrimoine net serait d'environ "
        f"<b>{rounded_euros(statistics['median_terminal_wealth'])}</b> "
        f"{UNIT_NOTES[unit]}, dans le scénario médian."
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
        f"{form['age']} ans, retraite à {form['retirement_age']} ans"
        + ("" if form.get('death_age') is None
           else f", projection jusqu'à {form['death_age']} ans"),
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
    if inputs.get('divorce'):
        parts.append(f"un divorce dans {inputs['divorce']['year']} ans")
    household = "couple imposé ensemble" if form.get('couple') else "personne seule"
    return (f"Exemple fictif : {household}, " + ", ".join(parts)
            + ". L'épargne en découle. Saisissez votre profil pour remplacer l'exemple.")


# Somme d'aujourd'hui dont :func:`real_values_table` montre ce qu'elle devient.
REFERENCE_AMOUNT = 1_000.0


def real_values_table(values: pd.DataFrame, labels: Mapping[str, str]) -> pd.DataFrame:
    """
    Ce que deviennent 1 000 € d'aujourd'hui dans chaque placement, en euros
    d'aujourd'hui : médiane, 9 scénarios sur 10 et part des scénarios où le
    pouvoir d'achat baisse. Lignes triées par médiane décroissante.

    Args:
        values: :func:`purchasing_power.real_values`, un euro d'aujourd'hui.
        labels: libellé de chaque placement ; l'argent non placé a le sien.
    """
    rows = []
    for column in values.columns:
        amounts = values[column].to_numpy(dtype=float) * REFERENCE_AMOUNT
        rows.append({
            'Placement': "Argent non placé" if column == CASH else labels[column],
            'median': float(np.median(amounts)),
            'Médiane': fr_euros(float(np.median(amounts))),
            '9 scénarios sur 10': (f"{fr_euros(float(np.percentile(amounts, 5)))} à "
                                   f"{fr_euros(float(np.percentile(amounts, 95)))}"),
            "Perd du pouvoir d'achat": (
                f"{fr_percent(float((amounts < REFERENCE_AMOUNT).mean()), 0)} des scénarios"),
        })
    table = pd.DataFrame(rows).sort_values('median', ascending=False)
    return table.drop(columns='median').reset_index(drop=True)


def transmission_summary(heirs: Any, *, age: int, horizon: int,
                         draw: Any = None) -> dict[str, Any]:
    """
    Ce que chaque enfant recevrait, en euros d'aujourd'hui (ADR 0007).

    Args:
        heirs: :class:`~investment_calculator.modules.transmission.Transmission`,
            ``results['transmission']``.
        age: âge actuel saisi au profil.
        horizon: durée de la projection, en années.
        draw: :class:`~investment_calculator.modules.transmission.DeathYearTransmission`
            quand l'âge de décès est tiré dans chaque scénario
            (``results['death_draw']``) ; ``heirs`` porte alors les scénarios où
            le décès survient avant la fin du plan.

    Returns:
        ``answer`` (net médian), ``range`` (9 scénarios sur 10) et ``rows`` :
        le détail du scénario dont le net est la médiane, pour que les lignes
        s'additionnent (des médianes prises une à une ne s'additionnent pas).
    """
    net = np.asarray(heirs.net_per_child)
    middle = int(np.argsort(net)[(net.size - 1) // 2])
    low, high = np.percentile(net, [5, 95])
    who = "chaque enfant" if heirs.children > 1 else "votre enfant"
    when = (f"À vos {age + horizon} ans," if draw is None else
            "Au décès, à un âge tiré au hasard dans chaque scénario,")
    answer = (
        f"{when} {who} recevrait environ "
        f"<b>{rounded_euros(float(net[middle]))}</b> en euros d'aujourd'hui, après droits "
        "de succession, dans le scénario médian."
    )
    spread = (
        f"Dans 9 scénarios sur 10, entre <strong>{rounded_euros(float(low))}</strong> et "
        f"<strong>{rounded_euros(float(high))}</strong>."
    )
    if draw is not None:
        died = draw.death_years[~draw.outlived] + age
        spread += (
            f" Âge du décès : {int(np.median(died))} ans dans le scénario médian "
            "(table de l'Insee)."
        )
        if draw.outlived.any():
            spread += (
                f" Dans <strong>{fr_percent(draw.outlived_share, 0)}</strong> des scénarios, "
                f"la vie dure au-delà de {age + horizon} ans, l'âge jusqu'auquel le plan "
                "finance vos dépenses : l'argent serait épuisé avant le décès. Ces "
                "scénarios ne sont pas comptés ici."
            )
    exhausted = getattr(heirs, 'exhausted', None)
    if exhausted is not None and np.any(exhausted):
        share = float(np.mean(exhausted))
        spread += (
            f" Dans <strong>{fr_percent(share, 0)}</strong> des scénarios, vos placements "
            "sont épuisés avant : retraits et projets ont coûté plus qu'ils ne valaient, et "
            "vos enfants n'en reçoivent rien" + (", hors immobilier." if
                                                 heirs.real_estate_per_child is not None
                                                 else ".")
        )
    life = float(heirs.life_insurance_per_child[middle])
    gross = float(heirs.gross_per_child[middle])
    taxes = float(heirs.taxes_per_child[middle])
    social = float(heirs.social_contributions_per_child[middle])
    if social > 0:
        rows = [("Reçu avant prélèvements et droits", rounded_euros(gross + social)),
                ("Prélèvements sociaux dus au décès", rounded_euros(social)),
                ("dont assurance-vie, après prélèvements", rounded_euros(life))]
    else:
        rows = [("Reçu avant droits", rounded_euros(gross)),
                ("dont assurance-vie", rounded_euros(life))]
    estate = getattr(heirs, 'real_estate_per_child', None)
    if estate is not None:
        rows.append(("dont résidence principale et biens loués, valeur nette",
                     rounded_euros(float(estate[middle]))))
    rows += [
        ("Droits de succession et prélèvement sur l'assurance-vie", rounded_euros(taxes)),
        ("Reçu après droits", rounded_euros(gross - taxes)),
    ]
    return {'answer': answer, 'range': spread, 'rows': rows}


def heirs_optimization_gain(heirs: Any, before: Any) -> str:
    """
    Ce que l'optimisation des sommes transmises fait gagner à chaque enfant,
    par rapport au même plan où elles sont placées sans tenir compte des droits.

    Args:
        heirs: ``results['transmission']`` (plan optimisé).
        before: ``results['transmission_before_heirs']``.
    """
    after = np.asarray(heirs.net_per_child)
    previous = np.asarray(before.net_per_child)
    gap = float(np.median(after)) - float(np.median(previous))
    better = float(np.mean(after > previous))
    direction = "de plus" if gap >= 0 else "de moins"
    return (
        "Les sommes gardées jusqu'au bout sont placées selon ce que vos enfants recevront, "
        "droits et prélèvements déduits (l'assurance-vie jusqu'à son abattement, par "
        f"exemple) : chaque enfant reçoit environ <b>{rounded_euros(abs(gap))}</b> {direction} "
        "que si elles étaient placées comme le reste, dans le scénario médian, et davantage "
        f"dans {fr_percent(better, 0)} des scénarios."
    )


def family_view_summary(view: Any, *, recipient_age: int | None = None) -> list[str]:
    """
    Ce que dit une vue partagée (ADR 0009), en phrases courtes : qui l'a
    produite, ce que ses enfants recevraient en tout et chacun, quand, et son
    reste à charge, présenté en total.

    Args:
        view: :class:`~investment_calculator.modules.family_view.FamilyView`.
        recipient_age: âge de la personne qui lit la vue, pour dater les
            sommes à son âge ; ``None`` pour l'auteur.
    """
    received = np.asarray(view.received)
    couple = bool(getattr(view, 'couple', False))
    who = "Un couple" if couple else "Une personne"
    lines = [f"{who} de {view.author_age} ans, projection créée le "
             f"{view.created_on.strftime('%d/%m/%Y')}. Décès fixé à {view.end_age} ans : "
             "l'âge médian de la table de l'Insee plus un écart type"
             + (" (dernier des deux)." if couple else ".")]

    def at(year: int) -> str:
        return (f"dans {year} ans" if recipient_age is None
                else f"dans {year} ans, à vos {recipient_age + year} ans")

    children = int(view.children)
    if received.any() and children >= 1:
        year = int(np.median(np.asarray(view.transmission_years)[received]))
        net = np.asarray(view.net_per_child)
        low, middle, high = np.percentile(net, [5, 50, 95])
        lines.append(
            f"Transmission {at(year)} : environ {rounded_euros(float(middle) * children)} "
            f"d'aujourd'hui en tout, après droits de succession, dans le scénario médian, "
            + (f"soit {rounded_euros(float(middle))} pour chacun des {children} enfants ; "
               if children > 1 else "pour l'enfant ; ")
            + f"par enfant, entre {rounded_euros(float(low))} et {rounded_euros(float(high))} "
            "dans 9 scénarios sur 10."
        )
    else:
        lines.append("Pas d'enfant héritier dans cette projection : aucune transmission.")
    by_year = np.asarray(view.shortfall_by_year, dtype=float)
    total = by_year.sum(axis=1)
    short = total > 0
    if short.any():
        first = int(np.median([np.flatnonzero(row)[0] for row in by_year[short]]))
        lines.append(
            f"Reste à charge dans {short.mean():.0%} des scénarios : les dépenses, maison "
            f"de retraite comprise, épuisent l'épargne liquide ; il commence {at(first)} "
            f"(médiane). Environ {rounded_euros(float(np.median(total[short])))} "
            "d'aujourd'hui en tout dans ces scénarios (médiane), payés par le proche qui "
            "associe cette vue."
        )
    else:
        lines.append("Aucun reste à charge : l'épargne liquide couvre les dépenses, maison "
                     "de retraite comprise, dans tous les scénarios.")
    return lines


def family_inflow_text(info: Mapping[str, Any], *, age: int, from_parents: bool) -> str:
    """
    Ce que le calcul a fait d'une vue associée (ADR 0009) : l'héritage reçu,
    et le reste à charge payé, clairement identifié.
    """
    texts = []
    inheritance = info.get('inheritance')
    if inheritance is not None:
        year = inheritance['median_year']
        if inheritance['within'] <= 0:
            when = "" if year is None else f" (dans {int(year)} ans, à vos {age + int(year)} ans)"
            texts.append(f"Héritage attendu non compté : il arriverait après la fin de votre "
                         f"projection{when}.")
        else:
            year = int(year)
            texts.append(
                f"Héritage attendu compté : il arrive dans {year} ans, à vos {age + year} "
                f"ans, environ {rounded_euros(float(inheritance['median_amount']))} "
                "d'aujourd'hui (scénario médian), placés jusqu'à la fin de votre projection."
            )
            if inheritance['within'] < 1:
                texts.append(f"Dans {1 - inheritance['within']:.0%} des scénarios, rien ne "
                             "serait transmis.")
    whose = "de vos parents" if from_parents else "de votre enfant"
    cost = info['cost']
    if cost['share'] > 0:
        first = int(cost['first_year'])
        texts.append(
            f"Reste à charge {whose} payé par vous dans {cost['share']:.0%} des "
            f"scénarios, à partir de vos {age + first} ans (médiane) : environ "
            f"{rounded_euros(float(cost['median_total']))} d'aujourd'hui en tout dans ces "
            "scénarios (médiane), prélevés sur vos placements."
        )
    else:
        texts.append(f"Aucun reste à charge {whose} pendant votre projection.")
    if cost['beyond'] > 0:
        texts.append(f"Dans {cost['beyond']:.0%} des scénarios, une partie tombe après la "
                     "fin de votre projection : elle n'y est pas comptée.")
    return " ".join(texts) + (" Vos placements d'aujourd'hui et le financement de vos "
                              "projets ne dépendent pas de ces sommes.")
