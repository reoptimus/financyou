"""
Émissions financées par l'épargne : chargement et validation.

Même contrat que les facteurs d'émission du foyer (ADR 0011, ADR 0017) : une
donnée par pays et millésime, un brouillon refusé par défaut, une personne
nommée pour toute valeur affichée. Une classe d'actifs sans valeur sourcée
garde ``null`` et dit pourquoi : elle s'affiche « non calculé », jamais zéro.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from investment_calculator.carbon_factors import (
    CarbonFactorsNotFoundError,
    CarbonFactorsValidationError,
    DraftCarbonFactorsError,
)

logger = logging.getLogger(__name__)

__all__ = [
    "MEASURES",
    "PACKAGE_FINANCED_DIR",
    "FinancedEmissions",
    "list_financed_emissions",
    "load_financed_emissions",
]

PACKAGE_FINANCED_DIR = Path(__file__).parent / "financed_emissions"
SCHEMA_PATH = PACKAGE_FINANCED_DIR / "schema.json"

#: Les deux mesures affichées : sans, puis avec le scope 3.
MEASURES = ("scopes_1_2", "scopes_1_2_3")


def _problems(document: dict[str, Any], origin: Path) -> list[str]:
    problems = []
    if document["id"] != origin.stem:
        problems.append(f"l'identifiant {document['id']!r} diffère du nom de fichier")
    for name, row in document["asset_classes"].items():
        direct, full = (row[m] for m in MEASURES)
        if (direct is None or full is None) and not row["missing_reason"]:
            problems.append(f"{name} : une valeur absente doit être expliquée par missing_reason")
        if direct is not None and full is not None and full < direct:
            problems.append(f"{name} : le total avec scope 3 est inférieur aux scopes 1 et 2")
    if document["status"] == "validated" and not document["validation"]["validated_by"]:
        problems.append("un jeu validé doit nommer une personne dans validated_by")
    return problems


@dataclass(frozen=True)
class FinancedEmissions:
    """Tonnes de CO2 équivalent par an et par million d'euros, par classe d'actifs."""

    document: dict[str, Any] = field(repr=False)

    @property
    def id(self) -> str:
        return str(self.document["id"])

    @property
    def known_gaps(self) -> list[str]:
        return list(self.document["known_gaps"])

    def asset_class(self, name: str) -> dict[str, Any]:
        """
        Les deux mesures d'une classe d'actifs et leur portefeuille de référence.

        Raises:
            KeyError: classe absente ; le message liste celles qui existent.
        """
        rows = self.document["asset_classes"]
        if name not in rows:
            raise KeyError(
                f"La classe d'actifs {name!r} est absente des émissions financées {self.id}. "
                f"Ajoutez-la au fichier, ou choisissez parmi {sorted(rows)}."
            )
        return dict(rows[name])


def list_financed_emissions(*, include_draft: bool = False) -> list[str]:
    """Identifiants des jeux livrés, triés ; les brouillons sont exclus par défaut."""
    return [
        path.stem for path in sorted(PACKAGE_FINANCED_DIR.glob("*.json"))
        if path.name != SCHEMA_PATH.name
        and (include_draft
             or json.loads(path.read_text(encoding="utf-8")).get("status") == "validated")
    ]


def load_financed_emissions(
    dataset_id: str = "fr-2026", *, allow_draft: bool = False
) -> FinancedEmissions:
    """
    Charger un jeu d'émissions financées.

    Args:
        dataset_id: identifiant du fichier, par exemple ``"fr-2026"``.
        allow_draft: autorise un brouillon. Réservé aux tests et à la mise au
            point : un chiffre non validé ne doit pas atteindre un utilisateur.

    Raises:
        CarbonFactorsNotFoundError: aucun fichier ne correspond.
        DraftCarbonFactorsError: brouillon sans ``allow_draft``.
        CarbonFactorsValidationError: document invalide ou incohérent.
    """
    import jsonschema

    path = PACKAGE_FINANCED_DIR / f"{dataset_id}.json"
    if not path.exists():
        raise CarbonFactorsNotFoundError(
            f"Aucun jeu d'émissions financées {dataset_id!r}. Disponibles : "
            f"{list_financed_emissions(include_draft=True)}. Pour en ajouter un, déposez un "
            f"fichier conforme à {SCHEMA_PATH.name} dans {PACKAGE_FINANCED_DIR}."
        )
    document = json.loads(path.read_text(encoding="utf-8"))
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    problems = [
        f"{'/'.join(str(p) for p in error.path) or '<racine>'} : {error.message}"
        for error in jsonschema.Draft202012Validator(schema).iter_errors(document)
    ] or _problems(document, path)
    if problems:
        raise CarbonFactorsValidationError(
            f"Le fichier {path} est incohérent :\n" + "\n".join(f"  - {p}" for p in problems)
            + "\nCorrigez le fichier, ou repassez-le au statut 'draft'."
        )
    if document["status"] != "validated" and not allow_draft:
        raise DraftCarbonFactorsError(
            f"Les émissions financées {dataset_id} sont au statut 'draft' : aucune personne ne "
            f"les a validées. Relisez docs/validation/emissions-financees-{dataset_id}.md et "
            "renseignez validated_by, ou passez allow_draft=True en développement."
        )
    logger.info("Émissions financées chargées : %s (statut %s)", dataset_id, document["status"])
    return FinancedEmissions(document)
