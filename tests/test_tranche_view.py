"""
Répartition réduite et plan par tranches lisible (audit UI/UX du 2026-12-03,
points 7 et 17) : seuls les placements retenus, une couleur franche par
placement, les poids par durée en carte de chaleur.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
from streamlit.testing.v1 import AppTest

from investment_calculator.placement_catalog import load_placement_catalog
from web_ui.app_enhanced import (
    horizon_weights_chart,
    placement_colors,
    today_allocation_chart,
)

APP = str(Path(__file__).parent.parent / "web_ui" / "app_enhanced.py")


def test_chaque_placement_a_sa_propre_couleur() -> None:
    colors = placement_colors(load_placement_catalog("fr-2026"))
    assert len(set(colors.values())) == len(colors)


def test_la_repartition_du_jour_montre_part_et_montant() -> None:
    today = pd.Series({"Livret A": 1_000.0, "Actions en PEA": 3_000.0})
    fig = today_allocation_chart(today, {"Livret A": "#000000"})
    bar = fig.data[0]
    assert list(bar.y) == ["Livret A", "Actions en PEA"]
    assert bar.text[1] == "75 % · 3 000 €"


def test_les_poids_par_duree_une_ligne_par_duree() -> None:
    weights = pd.DataFrame({1: [0.25, 0.75], 2: [0.0, 1.0]},
                           index=["Livret A", "Actions européennes en PEA"])
    heat = horizon_weights_chart(weights).data[0]
    assert list(heat.y) == ["1", "2"]
    assert heat.x[1] == "Actions<br>européennes en<br>PEA"
    assert heat.text[1][0] == "", "une part nulle ne s'écrit pas"


def test_l_onglet_placements_commence_par_la_repartition_du_jour() -> None:
    app = AppTest.from_file(APP, default_timeout=300)
    app.run()
    next(b for b in app.button if b.label == "Essayer avec un exemple").click().run()
    assert not app.exception
    titles = [m.value for m in app.markdown if m.value.startswith("###")]
    assert titles.index("### Où placer votre épargne aujourd'hui") < titles.index(
        "### Où va votre épargne, année par année")
    assert any(c.value.startswith("Plafonds pris en compte : ") for c in app.caption)
