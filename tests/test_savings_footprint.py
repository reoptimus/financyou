"""Émissions financées par l'épargne : donnée validée, calcul par émetteur (ADR 0016)."""

from __future__ import annotations

import ast
import copy
import json
from pathlib import Path

import jsonschema
import pytest

from investment_calculator import carbon_factors as cf
from investment_calculator import financed_emissions as fe
from investment_calculator.modules import savings_footprint as engine
from investment_calculator.modules.savings_footprint import savings_footprint
from investment_calculator.placement_catalog import load_placement_catalog

EMISSIONS = fe.load_financed_emissions("fr-2026")


def _write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, document: dict) -> None:
    document["id"] = "zz-2026"
    (tmp_path / "zz-2026.json").write_text(json.dumps(document), encoding="utf-8")
    monkeypatch.setattr(fe, "PACKAGE_EMISSIONS_DIR", tmp_path)


# --- La donnée ------------------------------------------------------------------------


def test_le_schema_et_le_jeu_livre_sont_valides() -> None:
    jsonschema.Draft202012Validator.check_schema(
        json.loads(fe.SCHEMA_PATH.read_text(encoding="utf-8")))
    assert fe.list_financed_emissions() == ["fr-2026"]
    assert EMISSIONS.document["validation"]["validated_by"] == "Sébastien Gallet"
    assert EMISSIONS.known_gaps


def test_chaque_placement_du_catalogue_est_decrit_et_chaque_emetteur_source() -> None:
    catalog = load_placement_catalog(EMISSIONS.document["placement_catalog"])
    assert set(EMISSIONS.document["placements"]) == set(catalog.placement_ids)
    covered = {c for s in EMISSIONS.document["sources"] for c in s["covers"]}
    assert {f"issuers.{name}" for name in EMISSIONS.document["issuers"]} <= covered


def test_un_brouillon_est_refuse(tmp_path, monkeypatch) -> None:
    document = copy.deepcopy(EMISSIONS.document)
    document["status"] = "draft"
    _write(tmp_path, monkeypatch, document)
    with pytest.raises(cf.DraftCarbonFactorsError, match="allow_draft=True"):
        fe.load_financed_emissions("zz-2026")
    assert fe.list_financed_emissions() == []
    assert fe.load_financed_emissions("zz-2026", allow_draft=True).status == "draft"
    with pytest.raises(cf.CarbonFactorsNotFoundError, match="Disponibles"):
        fe.load_financed_emissions("xx-1999")


@pytest.mark.parametrize(("path", "value", "message"), [
    (("validation", "validated_by"), None, "validated_by"),
    (("placements", "av_fonds_euros", "uncounted_share"), 0.5, "au lieu de 1"),
    (("placements", "livret_a", "issuers"), {"inconnu": 1}, "absents de issuers"),
    (("issuers", "scpi_buildings", "scope3_status"), "published", "se contredisent"),
    (("issuers", "world_companies", "with_scope3_kg_per_1000_eur"), 1, "inférieur"),
    (("issuers", "euro_area_states", "direct_range"), {"low": 1, "high": 2}, "fourchette"),
    (("issuers", "euro_area_states", "group"), "banks", "issuers/euro_area_states/group"),
])
def test_un_jeu_incoherent_est_refuse(tmp_path, monkeypatch, path, value, message) -> None:
    document = copy.deepcopy(EMISSIONS.document)
    node = document
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    _write(tmp_path, monkeypatch, document)
    with pytest.raises(cf.CarbonFactorsValidationError, match=message):
        fe.load_financed_emissions("zz-2026")


def test_aucun_facteur_dans_le_moteur() -> None:
    tree = ast.parse(Path(engine.__file__).read_text(encoding="utf-8"))
    literals = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)
                and isinstance(n.value, (int, float)) and not isinstance(n.value, bool)}
    assert literals <= {0, 1000}


# --- Le calcul ------------------------------------------------------------------------


def test_fonds_en_euros_verifie_a_la_main() -> None:
    footprint = savings_footprint({"av_fonds_euros": 10_000.0}, EMISSIONS)
    (states,) = footprint.group("states")
    (companies,) = footprint.group("companies")
    # 2 790 € × 112 kg / 1 000 ; 5 730 € × 32,4 puis 457,6 kg / 1 000.
    assert states.direct_kg == pytest.approx(312.48)
    assert states.with_scope3_kg is None and states.scope3_status == "not_applicable"
    assert companies.direct_kg == pytest.approx(185.652)
    assert companies.with_scope3_kg == pytest.approx(2_622.048)
    assert footprint.uncounted == {"av_fonds_euros": pytest.approx(780.0)}
    assert footprint.groups == ["companies", "states", "real_estate"]


def test_chaque_euro_est_compte_ou_declare() -> None:
    amounts = {p: 1_000.0 for p in EMISSIONS.document["placements"]}
    footprint = savings_footprint({**amounts, "crypto": 50.0, "vide": 0.0}, EMISSIONS)
    counted = sum(s.euros for s in footprint.shares)
    assert counted + sum(footprint.uncounted.values()) == pytest.approx(8_050.0)
    assert footprint.uncounted["crypto"] == 50.0 and "vide" not in footprint.uncounted


def test_un_montant_negatif_est_refuse() -> None:
    with pytest.raises(ValueError, match="Montant négatif"):
        savings_footprint({"livret_a": -1.0}, EMISSIONS)
