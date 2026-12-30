"""
Bilan de la projection en PDF, en pages A4 : la réponse et ses graphiques,
puis les hypothèses saisies et les limites connues.

Toutes les valeurs viennent du résultat affiché (``run_projection`` et la saisie
qui l'a produit) : rien n'est recalculé ni estimé ici. Le PDF est dessiné avec
matplotlib, déjà requis par le moteur.
"""

from __future__ import annotations

import io
import re
import textwrap
from collections.abc import Callable, Mapping
from datetime import date
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.backends.backend_pdf import PdfPages  # noqa: E402
from matplotlib.ticker import FuncFormatter, MaxNLocator  # noqa: E402

from investment_calculator.placement_catalog import load_placement_catalog  # noqa: E402
from web_ui.projection_view import (  # noqa: E402
    DEFAULT_UNIT,
    UNITS,
    headline,
    in_unit,
    unit_explanation,
)
from web_ui.theme import (  # noqa: E402
    BAND_COLORS,
    INK,
    MUTED,
    NEGATIVE,
    POSITIVE,
    PRIMARY,
    TIMELINE_LINE,
    fr_amount,
    fr_euros,
    fr_percent,
)

__all__ = ["projection_pdf"]

A4 = (8.27, 11.69)
WRAP = 95


def _plain(html: str) -> str:
    """Texte sans balises HTML (la phrase-réponse de l'écran est en HTML court)."""
    return re.sub(r"<[^>]+>", "", html)


def _euro_axis(value: float, _position: float) -> str:
    return f"{fr_amount(value / 1000)} k€"


def _wrapped(text: str, width: int = WRAP) -> str:
    return "\n".join(textwrap.fill(line, width) if line else "" for line in text.split("\n"))


def _fan(ax: Any, results: Mapping[str, Any], age: int, unit: str) -> None:
    view = in_unit(results, unit)
    bands = view['wealth_bands']
    ages = bands.index + age
    ax.fill_between(ages, bands['p5'], bands['p95'], color=BAND_COLORS['5 %'], alpha=0.6,
                    linewidth=0, label="9 scénarios sur 10")
    ax.fill_between(ages, bands['p10'], bands['p90'], color=BAND_COLORS['10 %'], alpha=0.6,
                    linewidth=0, label="8 scénarios sur 10")
    ax.plot(ages, bands['p50'], color=PRIMARY, linewidth=2.2, label="Médiane")
    paid = view['paid_in']
    if paid is not None:
        ax.plot(paid.index + age, paid, color=TIMELINE_LINE, linewidth=1.5, linestyle="--",
                label="Ce que vous avez versé")
    median = view['statistics']['median_terminal_wealth']
    ax.scatter([ages[-1]], [median], marker="D", color=INK, zorder=5,
               label="Médiane après impôt de sortie")
    ax.yaxis.set_major_formatter(FuncFormatter(_euro_axis))
    ax.xaxis.set_major_locator(MaxNLocator(integer=True))
    ax.set_xlim(ages[0], ages[-1] + 0.5)
    ax.set_xlabel("Âge")
    ax.set_ylim(bottom=min(0.0, float(bands.to_numpy().min())))
    ax.legend(fontsize=7, loc="upper left", frameon=False)
    ax.set_title(f"Comment il évolue (avant impôt de sortie, {UNITS[unit].lower()})",
                 loc="left", fontsize=10)


def _allocation(ax: Any, plan: Mapping[str, Any]) -> None:
    catalog = load_placement_catalog(plan['placement_catalog'])
    labels = {pid: catalog.placement(pid)['label'] for pid in catalog.placement_ids}
    today = plan['amounts'].iloc[0].rename(index=labels)
    today = today[today >= 1.0].sort_values()
    total = float(today.sum())
    ax.barh(list(today.index), list(today.values), color=PRIMARY)
    for k, value in enumerate(today.values):
        ax.text(value, k, f"  {fr_percent(value / total, 0)} · {fr_euros(value)}",
                va="center", fontsize=7, color=INK)
    ax.set_xlim(0, float(today.max()) * 1.6 if total > 0 else 1)
    ax.xaxis.set_visible(False)
    ax.tick_params(axis="y", labelsize=7)
    ax.set_title(f"Où placer votre épargne cette année ({fr_euros(total)})", loc="left",
                 fontsize=10)


def _waterfall(ax: Any, plan: Mapping[str, Any]) -> None:
    waterfall = plan['waterfall']
    steps = [(label, amount) for label, amount in waterfall.as_steps()]
    labels = [label for label, _ in steps] + ["Patrimoine net"]
    running, lefts, widths, colors = 0.0, [], [], []
    for _, amount in steps:
        lefts.append(running if amount >= 0 else running + amount)
        widths.append(abs(amount))
        colors.append(POSITIVE if amount >= 0 else NEGATIVE)
        running += amount
    lefts.append(0.0)
    widths.append(waterfall.net_wealth)
    colors.append(PRIMARY)
    positions = list(range(len(labels)))[::-1]
    ax.barh(positions, widths, left=lefts, color=colors)
    values = [amount for _, amount in steps] + [waterfall.net_wealth]
    for y, left, width, value in zip(positions, lefts, widths, values, strict=True):
        # Un montant de quelques centimes s'affiche 0 €, pas « -0 € ».
        shown = 0.0 if abs(value) < 0.5 else value
        ax.text(left + width, y, f"  {fr_euros(shown)}", va="center", fontsize=7, color=INK)
    ax.set_yticks(positions, labels, fontsize=7)
    ax.xaxis.set_major_formatter(FuncFormatter(_euro_axis))
    ax.tick_params(axis="x", labelsize=7)
    ax.set_title("D'où vient ce résultat (moyenne des scénarios, euros de l'époque)",
                 loc="left", fontsize=10)


def _first_page(pdf: PdfPages, results: Mapping[str, Any], title: str, unit: str) -> None:
    plan = results['plan']
    age = int(results['inputs']['form']['age'])
    text = headline(in_unit(results, unit)['statistics'], age=age, horizon=plan['horizon'],
                    unit=unit)
    fig = plt.figure(figsize=A4)
    fig.text(0.07, 0.955, title, fontsize=16, weight="bold", color=INK)
    fig.text(0.07, 0.935, f"Bilan du {date.today().strftime('%d/%m/%Y')}", fontsize=9,
             color=MUTED)
    fig.text(0.07, 0.905, _wrapped(_plain(text['answer']), 80), fontsize=12, color=INK,
             va="top")
    fig.text(0.07, 0.858, _wrapped(_plain(text['range']), 100), fontsize=9, color=MUTED,
             va="top")
    _fan(fig.add_axes((0.1, 0.55, 0.84, 0.24)), results, age, unit)
    _allocation(fig.add_axes((0.32, 0.33, 0.6, 0.14)), plan)
    _waterfall(fig.add_axes((0.32, 0.06, 0.55, 0.22)), plan)
    pdf.savefig(fig)
    plt.close(fig)


def _assumptions(results: Mapping[str, Any], catalog_label: Callable[[str], str]) -> str:
    inputs = results['inputs']
    form, budget = inputs['form'], inputs.get('budget') or {}
    plan = results['plan']
    lines = [
        "Votre saisie",
        f"- Âge : {form['age']} ans ; retraite à {form['retirement_age']} ans ; "
        f"fin de la projection : {form.get('death_age') or form['retirement_age']} ans ; "
        f"{'couple' if form.get('couple') else 'personne seule'}.",
    ]
    for k, earner in enumerate(budget.get('earners', []), start=1):
        lines.append(f"- Adulte {k} : revenu imposable {fr_euros(earner['taxable_income'])} "
                     "par an.")
    if budget.get('current_expenses') is not None:
        lines.append(f"- Dépenses courantes : {fr_euros(budget['current_expenses'])} par an.")
    if budget.get('rent'):
        lines.append(f"- Loyer : {fr_euros(budget['rent'])} par an.")
    for loan in budget.get('loans', []):
        lines.append(f"- Crédit « {loan['name']} » : {fr_euros(loan['annual_payment'])} par an, "
                     f"{loan['years_left']} annuité(s) restante(s).")
    for prop in budget.get('properties', []):
        lines.append(f"- Bien locatif « {prop['name']} » : coût {fr_euros(prop['price'])}.")
    if results.get('divorce') is not None:
        divorce = budget['divorce']
        lines.append(f"- Divorce à {int(form['age']) + divorce['year']} ans : vous gardez "
                     f"{fr_percent(divorce['savings_share'], 0)} de l'épargne. Avant, les "
                     "montants sont ceux du couple ; après, les vôtres.")
    funding = results.get('funding')
    if funding is not None and len(funding):
        for _, row in funding.iterrows():
            lines.append(f"- {row['reason']}, à {int(form['age']) + int(row['year'])} ans : "
                         f"{fr_euros(row['amount'])}, financé dans "
                         f"{fr_percent(row['funded_share'], 0)} des scénarios.")
    if inputs.get('available_savings'):
        lines.append("- Épargne disponible pour les projets : "
                     f"{fr_euros(inputs['available_savings'])}.")
    statistics = plan['statistics']
    irr = plan['internal_rate_of_return']['median']
    lines += [
        "",
        "Réglages du calcul",
        f"- {catalog_label(plan['placement_catalog'])} ; "
        f"{len(plan['net_terminal'])} scénarios économiques ; aversion au risque "
        f"{fr_amount(inputs.get('risk_aversion') or 0, 1)}.",
        "- Épargne : revenus moins impôt, loyer, crédits et dépenses, année par année ; "
        f"{fr_euros(statistics['total_contributions'])} placés au total.",
        "- Rendement net médian de votre épargne : "
        + ("non défini" if irr is None else f"{fr_percent(irr)} par an, avant inflation")
        + ".",
        f"- {unit_explanation(plan, age=int(form['age']))}",
        "- Patrimoine net : après frais, impôts annuels et impôt de sortie, épargne "
        "existante comprise, projets payés.",
        "",
        "Limites connues du calcul",
        *[f"- {gap}" for gap in plan['known_gaps']],
        "",
        "Ce bilan est une projection sur des scénarios simulés, pas un conseil en "
        "investissement.",
    ]
    return "\n".join(lines)


def _text_pages(pdf: PdfPages, text: str) -> None:
    """Le texte des hypothèses, sur autant de pages que nécessaire."""
    lines: list[str] = []
    for line in text.split("\n"):
        lines += textwrap.wrap(line, WRAP, subsequent_indent="  ") or [""]
    per_page = 62
    for start in range(0, len(lines), per_page):
        fig = plt.figure(figsize=A4)
        y = 0.95
        for line in lines[start:start + per_page]:
            heading = line and not line.startswith(("-", " ")) and len(line) < 40
            fig.text(0.07, y, line, fontsize=10.5 if heading else 8.5,
                     weight="bold" if heading else "normal", color=INK, va="top")
            y -= 0.0145
        pdf.savefig(fig)
        plt.close(fig)


def projection_pdf(results: Mapping[str, Any], catalog_label: Callable[[str], str],
                   title: str = "FinancYou : votre projection", *,
                   unit: str = DEFAULT_UNIT) -> bytes:
    """
    Le bilan PDF d'un résultat de :func:`web_ui.pipeline.run_projection`
    complété de la saisie qui l'a produit (``results['inputs']``).

    Args:
        results: le résultat affiché.
        catalog_label: libellé d'un catalogue, comme à l'écran.
        title: titre de la première page.
        unit: unité des montants de la première page (clé de ``UNITS``).
    """
    buffer = io.BytesIO()
    with plt.rc_context({"font.family": "DejaVu Sans", "axes.spines.top": False,
                         "axes.spines.right": False, "axes.edgecolor": MUTED}):
        with PdfPages(buffer) as pdf:
            _first_page(pdf, results, title, unit)
            _text_pages(pdf, _assumptions(results, catalog_label))
            info = pdf.infodict()
            info['Title'] = title
            info['Creator'] = "FinancYou"
    return buffer.getvalue()
