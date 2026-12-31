"""
Émissions financées par l'épargne — chargement et validation (ADR 0018).

Comme les facteurs du foyer (:mod:`investment_calculator.carbon_factors`), c'est
une donnée versionnée par pays et millésime, validée par un schéma, dont un jeu
``draft`` est refusé et dont ``validated_by`` nomme une personne. Elle donne les
émissions de chaque émetteur pour 1 000 € placés, et les émetteurs que finance
chaque placement du catalogue.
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
    "PACKAGE_EMISSIONS_DIR",
    "SCHEMA_PATH",
    "FinancedEmissions",
    "list_financed_emissions",
    "load_financed_emissions",
]

PACKAGE_EMISSIONS_DIR = Path(__file__).parent / "financed_emissions"
SCHEMA_PATH = PACKAGE_EMISSIONS_DIR / "schema.json"
SHARE_TOLERANCE = 1e-9


@dataclass(frozen=True)
class FinancedEmissions:
    """Un jeu d'émissions financées chargé et validé."""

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


def _problems(document: dict[str, Any], origin: Path) -> list[str]:
    """Incohérences que le schéma ne voit pas."""
    problems = []
    if document["id"] != origin.stem:
        problems.append(f"l'identifiant {document['id']!r} diffère du nom de fichier")
    issuers = document["issuers"]
    for name, issuer in issuers.items():
        published = issuer["scope3_status"] == "published"
        total, direct = issuer["with_scope3_kg_per_1000_eur"], issuer["direct_kg_per_1000_eur"]
        if published != (total is not None):
            problems.append(f"{name} : scope3_status et la valeur avec scope 3 se contredisent")
        elif published and total < direct:
            problems.append(f"{name} : le total avec scope 3 est inférieur aux émissions directes")
        spread = issuer["direct_range"]
        if spread and not spread["low"] <= direct <= spread["high"]:
            problems.append(f"{name} : la valeur retenue sort de sa fourchette")
    for name, placement in document["placements"].items():
        unknown = sorted(set(placement["issuers"]) - set(issuers))
        if unknown:
            problems.append(f"{name} : émetteurs absents de issuers : {unknown}")
        total = sum(placement["issuers"].values()) + placement["uncounted_share"]
        if abs(total - 1) > SHARE_TOLERANCE:
            problems.append(f"{name} : les parts font {total:.3f} au lieu de 1")
    if document["status"] == "validated" and not all(document["validation"].values()):
        problems.append("un jeu validé doit renseigner validated_by et validated_on")
    return problems


def _validate(document: dict[str, Any], origin: Path) -> None:
    import jsonschema

    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    errors = [
        f"{'/'.join(str(p) for p in error.path) or '<racine>'} : {error.message}"
        for error in jsonschema.Draft202012Validator(schema).iter_errors(document)
    ]
    problems = errors or _problems(document, origin)
    if problems:
        raise CarbonFactorsValidationError(
            f"Le fichier {origin} est invalide :\n"
            + "\n".join(f"  - {p}" for p in problems)
            + f"\nCorrigez-le d'après {SCHEMA_PATH.name}, ou repassez-le au statut 'draft'."
        )


def list_financed_emissions(*, include_draft: bool = False) -> list[str]:
    """Identifiants des jeux livrés, triés ; les brouillons sont exclus par défaut."""
    return [
        path.stem for path in sorted(PACKAGE_EMISSIONS_DIR.glob("*.json"))
        if path.name != SCHEMA_PATH.name
        and (include_draft
             or json.loads(path.read_text(encoding="utf-8")).get("status") == "validated")
    ]


def load_financed_emissions(
    emissions_id: str = "fr-2026", *, allow_draft: bool = False
) -> FinancedEmissions:
    """
    Charger un jeu d'émissions financées.

    Args:
        emissions_id: identifiant du fichier, par exemple ``"fr-2026"``.
        allow_draft: autorise un brouillon, pour les tests et la mise au point.

    Raises:
        CarbonFactorsNotFoundError: aucun fichier ne correspond.
        DraftCarbonFactorsError: brouillon sans ``allow_draft``.
        CarbonFactorsValidationError: document invalide ou incohérent.
    """
    path = PACKAGE_EMISSIONS_DIR / f"{emissions_id}.json"
    if not path.exists():
        raise CarbonFactorsNotFoundError(
            f"Aucun jeu d'émissions financées {emissions_id!r}. Disponibles : "
            f"{list_financed_emissions(include_draft=True)}. Pour en ajouter un, déposez un "
            f"fichier conforme à {SCHEMA_PATH.name} dans {PACKAGE_EMISSIONS_DIR}."
        )
    document = json.loads(path.read_text(encoding="utf-8"))
    _validate(document, path)
    if document["status"] != "validated" and not allow_draft:
        raise DraftCarbonFactorsError(
            f"Les émissions financées {emissions_id} sont au statut 'draft' : aucune personne "
            f"ne les a validées. Renseignez validated_by après relecture, ou passez "
            f"allow_draft=True en développement."
        )
    logger.info("Émissions financées chargées : %s (statut %s)", emissions_id, document["status"])
    return FinancedEmissions(document=document, source=path)
