"""Carbone financé par l'épargne (ADR 0017) : donnée, calcul, et compteur à part."""

from __future__ import annotations

import ast
import copy
import json
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from streamlit.testing.v1 import AppTest

from investment_calculator import financed_emissions as fe
from investment_calculator.carbon_factors import (
    CarbonFactorsNotFoundError,
    CarbonFactorsValidationError,
    DraftCarbonFactorsError,
)
from investment_calculator.modules.financed_footprint import financed_footprint
from investment_calculator.placement_catalog import load_placement_catalog
from web_ui.savings_carbon import financed_for, savings_footprint, savings_table

ROOT = Path(__file__).resolve().parent.parent
FR_2026 = json.loads((fe.PACKAGE_FINANCED_DIR / "fr-2026.json").read_text(encoding="utf-8"))
CATALOG = load_placement_catalog("fr-2026")
SOMEONE = {"validated_by": "Test", "validated_on": "2026-12-30"}


def _write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **changes: Any) -> None:
    document = {**copy.deepcopy(FR_2026), "id": "fr-2099", **changes}
    (tmp_path / "fr-2099.json").write_text(json.dumps(document), encoding="utf-8")
    monkeypatch.setattr(fe, "PACKAGE_FINANCED_DIR", tmp_path)


def _row(direct: float | None, full: float | None, reason: str | None = None) -> dict[str, Any]:
    return {"reference": "Portefeuille", "as_of": "2025-12-31", "scopes_1_2": direct,
            "scopes_1_2_3": full, "missing_reason": reason}


#: Valeurs rondes, inventées pour le test : elles ne quittent pas ce fichier.
ROWS = {"equity_eu": _row(100, 1000), "real_estate": _row(10, None, "Pas publié."),
        "euro_fund": _row(None, None, "Pas publié.")}


def test_schema_et_jeux_livres() -> None:
    schema = json.loads(fe.SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    for dataset_id in fe.list_financed_emissions(include_draft=True):
        factors = fe.load_financed_emissions(dataset_id, allow_draft=True)
        rows, sources = factors.document["asset_classes"], factors.document["sources"]
        covered = {c for s in sources for c in s["covers"]}
        for name, row in rows.items():
            assert (row["scopes_1_2"] is None) or f"asset_classes.{name}" in covered


def test_chaque_placement_du_catalogue_a_sa_ligne() -> None:
    factors = fe.load_financed_emissions(allow_draft=True)
    for placement_id in CATALOG.placement_ids:
        factors.asset_class(CATALOG.placement(placement_id)["asset_class"])
    with pytest.raises(KeyError, match="equity_eu"):
        factors.asset_class("crypto")


def test_un_brouillon_ne_s_affiche_pas(tmp_path, monkeypatch) -> None:
    _write(tmp_path, monkeypatch, status="draft")
    with pytest.raises(DraftCarbonFactorsError, match="allow_draft=True"):
        fe.load_financed_emissions("fr-2099")
    assert financed_for("FR") is None
    with pytest.raises(CarbonFactorsNotFoundError, match="Disponibles"):
        fe.load_financed_emissions("xx-1999")


@pytest.mark.parametrize(("changes", "message"), [
    ({"status": "validated", "validation": {"validated_by": None, "validated_on": None}},
     "validated_by"),
    ({"asset_classes": {"equity": _row(5, None)}}, "missing_reason"),
    ({"asset_classes": {"equity": _row(5, 4)}}, "inférieur"),
    ({"asset_classes": {"equity": _row(-5, 4)}}, "minimum"),
])
def test_document_incoherent_refuse(tmp_path, monkeypatch, changes, message) -> None:
    _write(tmp_path, monkeypatch, **changes)
    with pytest.raises(CarbonFactorsValidationError, match=message):
        fe.load_financed_emissions("fr-2099", allow_draft=True)


def test_calcul_et_montant_couvert(tmp_path, monkeypatch) -> None:
    _write(tmp_path, monkeypatch, asset_classes=ROWS)
    factors = fe.load_financed_emissions("fr-2099", allow_draft=True)
    result = financed_footprint([("A", "equity_eu", 50_000), ("B", "real_estate", 30_000),
                                 ("C", "euro_fund", 20_000)], factors)
    assert result.amount == 100_000
    direct, full = result.totals["scopes_1_2"], result.totals["scopes_1_2_3"]
    assert (direct.tonnes, direct.covered) == (pytest.approx(5.3), 80_000)
    assert (full.tonnes, full.covered) == (pytest.approx(50.0), 50_000)
    assert result.lines[2].tonnes == {"scopes_1_2": None, "scopes_1_2_3": None}
    nothing = financed_footprint([("C", "euro_fund", 20_000)], factors)
    assert nothing.totals["scopes_1_2"].tonnes is None
    with pytest.raises(ValueError, match="négatif"):
        financed_footprint([("A", "equity_eu", -1)], factors)


def test_une_lacune_s_ecrit_non_calcule(tmp_path, monkeypatch) -> None:
    _write(tmp_path, monkeypatch, asset_classes=ROWS)
    factors = fe.load_financed_emissions("fr-2099", allow_draft=True)
    table = savings_table(savings_footprint(
        [{"placement": "av_fonds_euros", "value": 20_000.0}], CATALOG, factors))
    assert list(table.iloc[0][["Sans le scope 3", "Avec le scope 3"]]) == ["Non calculé"] * 2


def test_aucune_valeur_carbone_dans_le_calcul() -> None:
    path = ROOT / "investment_calculator" / "modules" / "financed_footprint.py"
    found = {n.value for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
             if isinstance(n, ast.Constant) and isinstance(n.value, (int, float))
             and not isinstance(n.value, bool)}
    assert found <= {0, 1_000_000}, "déplacez cette valeur dans financed_emissions/"


def _green(monkeypatch: pytest.MonkeyPatch) -> AppTest:
    monkeypatch.setenv("FINANCYOU_SITE", "green")
    app = AppTest.from_file(str(ROOT / "web_ui" / "app_enhanced.py"), default_timeout=180).run()
    next(b for b in app.button if "exemple" in b.label.lower()).click().run()
    if not any("trajectoire carbone" in m.value for m in app.markdown):
        app.session_state.page = "Projection"
        app.run()
    assert not app.exception
    return app


@pytest.mark.parametrize("status", ["draft", "validated"])
def test_le_site_green_n_affiche_l_epargne_que_validee(tmp_path, monkeypatch, status) -> None:
    validation = SOMEONE if status == "validated" else {"validated_by": None,
                                                        "validated_on": None}
    _write(tmp_path, monkeypatch, status=status, validation=validation, asset_classes=ROWS)
    texts = [m.value for m in _green(monkeypatch).markdown]
    household = next(k for k, t in enumerate(texts) if "Votre trajectoire carbone" in t)
    shown = [k for k, t in enumerate(texts) if "carbone financé par votre épargne" in t
             and t.startswith("###")]
    assert bool(shown) == (status == "validated")
    if shown:
        assert shown[0] > household
        # Exemple : 45 000 € en PEA et 35 000 € en fonds en euros, ce dernier sans valeur.
        total = next(t for t in texts if t.startswith("- Sans le scope 3"))
        assert "4,5" in total and "45,0" in total and "mesurés sur" in total
