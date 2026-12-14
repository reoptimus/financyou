"""
Contrat de saisie ``financyou-saisie/1`` (investment_calculator/saisie.schema.json).

Le schéma doit accepter tout ce que l'application écrit et relit, refuser une
valeur hors de sa forme (un pourcentage saisi en points, un placement inconnu,
un champ en trop), et ses listes fermées doivent rester celles du catalogue,
des modèles de projet et du régime fiscal.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from investment_calculator.modules.risk_preferences import load_glide_path
from investment_calculator.placement_catalog import list_placement_catalogs, load_placement_catalog
from investment_calculator.saisie import (
    FORMAT,
    dump_inputs,
    input_errors,
    load_inputs,
    load_schema,
    validate_inputs,
)
from tests.test_projection_jusqu_au_deces import SAISIE_DECES
from tests.test_saved_inputs import STATE
from web_ui.pipeline import FUNDING_LEVELS
from web_ui.project_templates import TEMPLATES, project_row

DATA = Path(__file__).parents[1] / "web_ui" / "data"
EXAMPLES = sorted(DATA.glob("saisie-*.json"))
DEFS = load_schema()["$defs"]


def _example(name: str) -> dict[str, Any]:
    payload: dict[str, Any] = json.loads((DATA / name).read_text(encoding="utf-8"))
    return payload


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.name)
def test_les_saisies_d_exemple_respectent_le_schema(path: Path) -> None:
    assert len(EXAMPLES) >= 2
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert input_errors(payload) == []
    load_inputs(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("payload", [
    json.loads(dump_inputs(STATE)), SAISIE_DECES, {"format": FORMAT},
], ids=["ancien-profil", "jusqu-au-deces", "vide"])
def test_les_saisies_des_tests_respectent_le_schema(payload: dict[str, Any]) -> None:
    validate_inputs(payload)


@pytest.mark.parametrize("template_id", list(TEMPLATES))
def test_chaque_modele_de_projet_produit_une_ligne_conforme(template_id: str) -> None:
    values = {f.key: 1.0 for f in TEMPLATES[template_id].fields}
    row = {**project_row(template_id, "Projet", values), 'funding_priority': 'important',
           'template': template_id, 'answers': values}
    payload = {**_example("saisie-exemple.json"), 'projects': [row]}
    assert input_errors(payload) == []


@pytest.mark.parametrize("path, value, champ", [
    (("budget", "earners", 0, "annual_growth"), 1.5, "budget/earners/0/annual_growth"),
    (("holdings", 0, "placement"), "assurance_vie", "holdings/0/placement"),
    (("form", "age"), "quarante", "form/age"),
    (("form", "salaire"), 3000, "form"),
    (("properties",), [{"name": "Studio"}], "properties/0"),
    (("work_changes",), [{"name": "Congé", "earner": 0, "start_year": 1, "years": 1,
                          "worked_share": 80}], "work_changes/0/worked_share"),
])
def test_une_valeur_hors_forme_est_refusee_avec_son_chemin(
    path: tuple[Any, ...], value: Any, champ: str,
) -> None:
    payload = _example("saisie-foyer-complexe.json")
    target = payload
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ValueError, match=f"(?m)^  - {champ} :"):
        validate_inputs(payload)


def test_le_message_renvoie_au_schema() -> None:
    with pytest.raises(ValueError, match="saisie.schema.json"):
        validate_inputs({"format": "autre"})


def test_les_placements_sont_ceux_des_catalogues() -> None:
    ids = {p for c in list_placement_catalogs() for p in load_placement_catalog(c).placement_ids}
    assert set(DEFS["holding"]["properties"]["placement"]["enum"]) == ids


def test_les_modeles_de_projet_et_les_enjeux_sont_ceux_de_l_application() -> None:
    project = DEFS["project"]["properties"]
    assert project["template"]["enum"] == list(TEMPLATES)
    assert project["funding_priority"]["enum"] == [*FUNDING_LEVELS, None]


def test_les_statuts_du_bailleur_sont_ceux_du_regime() -> None:
    catalog = load_placement_catalog(list_placement_catalogs()[0])
    rates = catalog.regime.document["rental_income_regimes"][
        "private_landlord_amortization"]["rates"]
    prop = DEFS["rental_property"]["properties"]
    assert prop["housing_type"]["enum"] == [*rates, None]
    for statuses in rates.values():
        assert prop["landlord_status"]["enum"] == [*statuses, None]


def test_les_profils_retraite_sont_ceux_de_la_gestion_pilotee() -> None:
    enum = DEFS["risk"]["properties"]["retirement_profile"]["enum"]
    assert set(enum) - {None} == set(load_glide_path().profiles)


def test_le_schema_n_altere_pas_la_saisie() -> None:
    payload = _example("saisie-foyer-complexe.json")
    before = copy.deepcopy(payload)
    validate_inputs(payload)
    assert payload == before
