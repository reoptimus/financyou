"""Contrat des facteurs d'émission : une donnée validée, jamais du code (ADR 0011)."""

from __future__ import annotations

import ast
import copy
import json
from pathlib import Path

import jsonschema
import pytest

from investment_calculator import carbon_factors as cf

REPO_ROOT = Path(__file__).resolve().parent.parent
ENGINE = [
    REPO_ROOT / "investment_calculator" / "modules" / "household_footprint.py",
    REPO_ROOT / "investment_calculator" / "modules" / "project_footprint.py",
]
#: Nombres sans contenu carbone : indices, 100 km, kg par tonne.
ALLOWED_LITERALS = {0, 1, 100, 1000}
FR_2026 = json.loads((cf.PACKAGE_FACTORS_DIR / "fr-2026.json").read_text(encoding="utf-8"))


def _write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **changes: object) -> dict:
    document = copy.deepcopy(FR_2026)
    document.update(id="zz-2026", **changes)
    (tmp_path / "zz-2026.json").write_text(json.dumps(document), encoding="utf-8")
    monkeypatch.setattr(cf, "PACKAGE_FACTORS_DIR", tmp_path)
    return document


def test_le_schema_est_un_json_schema_valide() -> None:
    schema = json.loads(cf.SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)


def test_chaque_jeu_livre_est_coherent_et_source() -> None:
    for factors_id in cf.list_carbon_factors(include_draft=True):
        factors = cf.load_carbon_factors(factors_id, allow_draft=True)
        assert factors.known_gaps
        assert all(s.get("url") and s.get("covers") for s in factors.document["sources"])


def test_brouillon_refuse_par_defaut(tmp_path, monkeypatch) -> None:
    draft = {"validated_by": None, "validated_on": None}
    _write(tmp_path, monkeypatch, status="draft", validation=draft)
    with pytest.raises(cf.DraftCarbonFactorsError, match="allow_draft=True"):
        cf.load_carbon_factors("zz-2026")
    assert cf.list_carbon_factors() == []
    assert cf.load_carbon_factors("zz-2026", allow_draft=True).status == "draft"


def test_un_jeu_valide_nomme_une_personne(tmp_path, monkeypatch) -> None:
    nobody = {"validated_by": None, "validated_on": None}
    _write(tmp_path, monkeypatch, status="validated", validation=nobody)
    with pytest.raises(cf.CarbonFactorsValidationError, match="validated_by"):
        cf.load_carbon_factors("zz-2026")


def test_un_jeu_valide_refuse_une_valeur_inconnue(tmp_path, monkeypatch) -> None:
    transport = {**FR_2026["transport"], "bus_kg_per_km": None}
    someone = {"validated_by": "Test", "validated_on": "2026-12-25"}
    _write(tmp_path, monkeypatch, status="validated", validation=someone, transport=transport)
    with pytest.raises(cf.CarbonFactorsValidationError, match="bus_kg_per_km"):
        cf.load_carbon_factors("zz-2026")


def test_une_valeur_inconnue_ne_devient_pas_zero(tmp_path, monkeypatch) -> None:
    transport = {**FR_2026["transport"], "bus_kg_per_km": None}
    _write(tmp_path, monkeypatch, status="draft", transport=transport)
    factors = cf.load_carbon_factors("zz-2026", allow_draft=True)
    with pytest.raises(cf.CarbonFactorsValidationError, match="bus_kg_per_km"):
        factors.value("transport", "bus_kg_per_km")


def test_champ_inconnu_et_fichier_absent(tmp_path, monkeypatch) -> None:
    with pytest.raises(cf.CarbonFactorsNotFoundError, match="Disponibles"):
        cf.load_carbon_factors("xx-1999")
    _write(tmp_path, monkeypatch, facteur_surprise=1)
    with pytest.raises(cf.CarbonFactorsValidationError, match="facteur_surprise"):
        cf.load_carbon_factors("zz-2026", allow_draft=True)


def test_cle_absente_dit_quoi_choisir() -> None:
    factors = cf.load_carbon_factors("fr-2026", allow_draft=True)
    with pytest.raises(KeyError, match="heat_pump"):
        factors.value("energies", "charbon", "kg_per_kwh")


@pytest.mark.parametrize("path", ENGINE, ids=lambda p: p.stem)
def test_aucun_facteur_dans_le_moteur(path: Path) -> None:
    """Un facteur écrit dans le code échapperait à la validation humaine."""
    literals = {
        node.value: node.lineno
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Constant)
        and isinstance(node.value, (int, float)) and not isinstance(node.value, bool)
    }
    found = {v: line for v, line in literals.items() if v not in ALLOWED_LITERALS}
    assert not found, f"{path.name} : déplacez ces valeurs dans carbon_factors/ : {found}"
