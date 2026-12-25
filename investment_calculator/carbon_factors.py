"""
Facteurs d'émission — chargement et validation.

Comme un régime fiscal (ADR 0001) ou un catalogue de placements (ADR 0002), un
jeu de facteurs est une donnée versionnée par pays et millésime, validée par
``carbon_factors/schema.json``. Un jeu ``draft`` est refusé par défaut ; un jeu
``validated`` ne contient aucune valeur inconnue (``null``) et nomme la personne
qui l'a validé. Voir l'ADR 0011.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "PACKAGE_FACTORS_DIR",
    "SCHEMA_PATH",
    "CarbonFactors",
    "CarbonFactorsError",
    "CarbonFactorsNotFoundError",
    "CarbonFactorsValidationError",
    "DraftCarbonFactorsError",
    "list_carbon_factors",
    "load_carbon_factors",
]

PACKAGE_FACTORS_DIR = Path(__file__).parent / "carbon_factors"
SCHEMA_PATH = PACKAGE_FACTORS_DIR / "schema.json"


class CarbonFactorsError(Exception):
    """Erreur générique liée aux facteurs d'émission."""


class CarbonFactorsNotFoundError(CarbonFactorsError):
    """Aucun jeu de facteurs ne correspond à l'identifiant demandé."""


class CarbonFactorsValidationError(CarbonFactorsError):
    """Le jeu de facteurs ne respecte pas le schéma ou se contredit."""


class DraftCarbonFactorsError(CarbonFactorsError):
    """Le jeu est au statut ``draft`` et n'a pas été explicitement autorisé."""


def _null_paths(value: Any, prefix: str) -> list[str]:
    """Chemins des valeurs ``null``, pour les nommer dans une erreur."""
    if value is None:
        return [prefix]
    if isinstance(value, dict):
        return [p for k, v in value.items() for p in _null_paths(v, f"{prefix}.{k}")]
    return []


def _validate(document: dict[str, Any], origin: Path) -> None:
    import jsonschema

    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    errors = sorted(
        jsonschema.Draft202012Validator(schema).iter_errors(document),
        key=lambda e: [str(p) for p in e.path],
    )
    if errors:
        details = "\n".join(
            f"  - {'/'.join(str(p) for p in err.path) or '<racine>'} : {err.message}"
            for err in errors[:10]
        )
        raise CarbonFactorsValidationError(
            f"Le fichier {origin} ne respecte pas le schéma {SCHEMA_PATH.name} :\n{details}"
        )
    problems: list[str] = []
    if document["id"] != origin.stem:
        problems.append(f"l'identifiant {document['id']!r} diffère du nom de fichier")
    if document["electricity_energy"] not in document["energies"]:
        problems.append(
            f"electricity_energy = {document['electricity_energy']!r} n'est pas une clé de energies"
        )
    path = document["reference_path"]
    if path["end_year"] <= path["start_year"]:
        problems.append("reference_path : l'année d'arrivée doit suivre l'année de départ")
    if document["status"] == "validated":
        nulls = [
            p for key, value in document.items() if key != "validation"
            for p in _null_paths(value, key)
        ]
        if nulls:
            problems.append(f"un jeu validé ne peut contenir de valeur inconnue : {nulls}")
        if not document["validation"]["validated_by"]:
            problems.append("un jeu validé doit nommer une personne dans validated_by")
    if problems:
        raise CarbonFactorsValidationError(
            f"Le fichier {origin} est incohérent :\n"
            + "\n".join(f"  - {p}" for p in problems)
            + "\nCorrigez le fichier, ou repassez-le au statut 'draft'."
        )


@dataclass(frozen=True)
class CarbonFactors:
    """Un jeu de facteurs d'émission chargé et validé."""

    document: dict[str, Any] = field(repr=False)
    source: Path

    @property
    def id(self) -> str:
        return str(self.document["id"])

    @property
    def status(self) -> str:
        return str(self.document["status"])

    @property
    def known_gaps(self) -> list[str]:
        return list(self.document["known_gaps"])

    def value(self, *path: str) -> float:
        """
        Valeur numérique au chemin donné, par exemple ``("energies", "gas", "kg_per_kwh")``.

        Raises:
            KeyError: chemin absent ; le message liste les clés disponibles.
            CarbonFactorsValidationError: valeur ``null``, donc pas encore sourcée.
        """
        node: Any = self.document
        for i, key in enumerate(path):
            if not isinstance(node, dict) or key not in node:
                available = sorted(node) if isinstance(node, dict) else []
                raise KeyError(
                    f"{'.'.join(path[: i + 1])} est absent des facteurs {self.id}. "
                    f"Choisissez parmi {available}."
                )
            node = node[key]
        if node is None:
            raise CarbonFactorsValidationError(
                f"{'.'.join(path)} n'est pas renseigné dans les facteurs {self.id} : "
                f"ajoutez sa valeur et sa source."
            )
        return float(node)


def list_carbon_factors(*, include_draft: bool = False) -> list[str]:
    """Identifiants des jeux livrés, triés ; les brouillons sont exclus par défaut."""
    ids = []
    for path in sorted(PACKAGE_FACTORS_DIR.glob("*.json")):
        if path.name == SCHEMA_PATH.name:
            continue
        document = json.loads(path.read_text(encoding="utf-8"))
        if include_draft or document.get("status") == "validated":
            ids.append(path.stem)
    return ids


def load_carbon_factors(factors_id: str = "fr-2026", *, allow_draft: bool = False) -> CarbonFactors:
    """
    Charger un jeu de facteurs d'émission.

    Args:
        factors_id: identifiant du fichier, par exemple ``"fr-2026"``.
        allow_draft: autorise un brouillon. Réservé aux tests et à la mise au
            point : un chiffre non validé ne doit pas atteindre un utilisateur.

    Raises:
        CarbonFactorsNotFoundError: aucun fichier ne correspond.
        DraftCarbonFactorsError: brouillon sans ``allow_draft``.
        CarbonFactorsValidationError: document invalide ou incohérent.
    """
    path = PACKAGE_FACTORS_DIR / f"{factors_id}.json"
    if not path.exists():
        raise CarbonFactorsNotFoundError(
            f"Aucun jeu de facteurs {factors_id!r}. Disponibles : "
            f"{list_carbon_factors(include_draft=True)}. Pour en ajouter un, déposez un "
            f"fichier conforme à {SCHEMA_PATH.name} dans {PACKAGE_FACTORS_DIR}."
        )
    document = json.loads(path.read_text(encoding="utf-8"))
    document.pop("$schema", None)
    _validate(document, path)
    if document["status"] != "validated" and not allow_draft:
        raise DraftCarbonFactorsError(
            f"Les facteurs {factors_id} sont au statut 'draft' : aucune personne ne les a "
            f"validés. Relisez docs/validation/carbone-facteurs-{factors_id}.md et renseignez "
            f"validated_by, ou passez allow_draft=True en développement."
        )
    logger.info("Facteurs d'émission chargés : %s (statut %s)", factors_id, document["status"])
    return CarbonFactors(document=document, source=path)
