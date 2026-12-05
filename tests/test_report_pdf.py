"""
Bilan PDF de la projection (audit UI/UX du 2026-12-03, point 20) : il reprend le
résultat affiché, sans rien recalculer, et ne se propose que pour un résultat à
jour.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from web_ui.app_enhanced import catalog_label
from web_ui.report_pdf import _assumptions, projection_pdf
from web_ui.theme import fr_euros, fr_percent

APP = str(Path(__file__).parent.parent / "web_ui" / "app_enhanced.py")


REPORT = "Télécharger le bilan (PDF)"


def _report_offered(app: AppTest) -> bool:
    return any(element.proto.label == REPORT for element in app.get("download_button"))


@pytest.fixture(scope="module")
def example() -> AppTest:
    app = AppTest.from_file(APP, default_timeout=300)
    app.run()
    next(b for b in app.button if b.label == "Essayer avec un exemple").click().run()
    assert not app.exception
    return app


def test_le_bilan_est_un_pdf_de_plusieurs_pages(example: AppTest) -> None:
    pdf = projection_pdf(example.session_state.results, catalog_label)
    assert pdf.startswith(b"%PDF")
    assert len(re.findall(rb"/Type /Page\b", pdf)) >= 2


def test_les_hypotheses_reprennent_la_saisie_et_le_calcul(example: AppTest) -> None:
    results = example.session_state.results
    text = _assumptions(results, catalog_label)
    budget = results['inputs']['budget']
    plan = results['plan']
    assert f"Dépenses courantes : {fr_euros(budget['current_expenses'])}" in text
    assert f"{len(plan['net_terminal'])} scénarios économiques" in text
    assert fr_percent(plan['internal_rate_of_return']['median']) in text
    for gap in plan.get('known_gaps', []):
        assert gap.split(" ")[0] in text
    assert "pas un conseil en investissement" in text


def test_le_bouton_disparait_quand_la_saisie_change(example: AppTest) -> None:
    assert _report_offered(example)
    example.session_state.holdings = [*example.session_state.holdings, {
        'placement': 'livret_a', 'value': 5_000.0, 'contributions': 5_000.0,
        'years_held': 1.0,
    }]
    example.run()
    assert not example.exception
    assert not _report_offered(example), "pas de bilan d'un résultat périmé"
