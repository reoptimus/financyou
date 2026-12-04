"""
Aucun texte technique à l'écran : identifiants traduits en libellés, montants
et taux au format français (audit UI/UX du 2026-12-03, points 4 et 12).
"""

from __future__ import annotations

import ast
from pathlib import Path

import pandas as pd
from streamlit.testing.v1 import AppTest

from web_ui.app_enhanced import (
    EURO_FORMAT,
    catalog_label,
    fr_table_style,
    free_savings_chart,
)

APP_PATH = Path(__file__).parent.parent / "web_ui" / "app_enhanced.py"


def test_le_catalogue_s_affiche_par_son_pays_et_son_millesime() -> None:
    assert catalog_label("fr-2026") == "France, fiscalité 2026"


def test_chaque_montant_en_euros_se_saisit_sans_decimales() -> None:
    """Tout champ dont le libellé contient « € » porte le format sans décimales."""
    source = APP_PATH.read_text(encoding="utf-8")
    missing = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "number_input"):
            continue
        label = node.args[0] if node.args else None
        if isinstance(label, ast.Constant) and "€" in str(label.value):
            if not any(k.arg == "format" for k in node.keywords):
                missing.append(f"ligne {node.lineno} : {label.value}")
    assert not missing, missing
    assert EURO_FORMAT == "%.0f"


def test_l_epargne_libre_a_un_axe_en_euros() -> None:
    fig = free_savings_chart(pd.Series([22_000.0, -3_700.0], index=[0, 1]))
    assert fig.layout.yaxis.ticksuffix == " €"
    assert fig.layout.xaxis.title.text == "Année"


def test_l_exemple_ne_montre_aucun_identifiant_technique() -> None:
    """Panneau, repères et tableau de l'épargne : libellés, pas d'identifiants."""
    app = AppTest.from_file(str(APP_PATH), default_timeout=300)
    app.run()
    assert app.sidebar.selectbox[0].format_func("fr-2026") == "France, fiscalité 2026"
    next(b for b in app.button if b.label == "Essayer avec un exemple").click().run()
    assert not app.exception
    html = " ".join(m.value for m in app.markdown)
    assert "France, fiscalité 2026" in html
    assert "fr-2026" not in html
    texts = " ".join(c.value for c in app.caption)
    assert "livret_a" not in texts


def test_les_tableaux_de_saisie_sont_au_format_francais() -> None:
    table = pd.DataFrame({"Crédit": ["Auto"], "Annuité (€)": [12_500.0], "Taux": [0.035],
                          "Revente (€)": [None], "Années": [6.0]})
    html = fr_table_style(table, euros=["Annuité (€)", "Revente (€)"],
                          percents=["Taux"]).to_html()
    assert "12\u202f500" in html
    assert "3,5\u202f%" in html
    assert "nan" not in html and "None" not in html
    assert ">6<" in html and "6.0" not in html
