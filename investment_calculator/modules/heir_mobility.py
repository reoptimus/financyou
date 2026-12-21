"""
CSP des enfants d'un foyer retraité : la mobilité sociale entre générations,
d'après les destinées sociales 2024 de l'Insee (France, portrait social 2025,
fiche 11, enquête Emploi ; fils selon le père, filles selon la mère, 35 à 59
ans).

L'Insee publie six groupes ; le générateur d'agents en distingue sept. Le
passage d'une nomenclature à l'autre est un choix de modélisation, listé dans
:data:`KNOWN_GAPS` :

- origine : un ancien employé ou ouvrier part de la moyenne des lignes
  « qualifiés » et « peu qualifiés », pondérée par leurs parts dans
  l'ensemble de la table du même sexe (la qualification du parent n'est pas
  tirée) ;
- destination : les cadres se partagent entre ``cadre`` et
  ``profession_liberale``, et les employés et ouvriers (qualifiés et peu
  qualifiés) entre ``employe`` et ``ouvrier``, au prorata des ménages actifs du
  recensement 2023 (MEN1).
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from investment_calculator.modules import agent_household as ah
from investment_calculator.modules import agent_profiles as ap

logger = logging.getLogger(__name__)

__all__ = ["HEIR_CSP", "KNOWN_GAPS", "draw_heir", "heir_csp_distribution"]

MOBILITY_FILE = ap.DATA_DIR / "destinees_sociales_2024.csv"

KNOWN_GAPS = [
    "Mobilité sociale : destinées 2024 des 35-59 ans en emploi ou ayant travaillé, de "
    "nationalité française (enquête Emploi) ; appliquées à tous les enfants, quelle que "
    "soit leur génération, et à ceux qui n'ont jamais travaillé.",
    "Ancien employé ou ouvrier : moyenne des lignes « qualifiés » et « peu qualifiés », "
    "pondérée par leurs parts dans l'ensemble de la table ; un parent est supposé avoir la "
    "CSP du foyer, la même pour le père et la mère.",
    "Cadres partagés entre cadres et professions libérales, employés et ouvriers (qualifiés "
    "et peu qualifiés) entre employés et ouvriers, au prorata des ménages actifs de MEN1 "
    "2023 : la mobilité propre à chacun de ces sous-groupes n'est pas publiée.",
    "Sexe des enfants : fils ou fille avec une chance sur deux ; un fils suit la table du "
    "père, une fille celle de la mère.",
]

HEIR_CSP = ("agriculteur", "artisan_commercant", "cadre", "profession_liberale",
            "profession_intermediaire", "employe", "ouvrier")

EMPLOYEE_ROWS = ("employe_ouvrier_qualifie", "employe_ouvrier_peu_qualifie")

# CSP d'un ancien actif -> ligne d'origine de la table (None : moyenne des deux
# lignes d'employés et d'ouvriers).
ORIGIN_ROW: dict[str, str | None] = {
    "agriculteur": "agriculteur", "artisan_commercant": "artisan_commercant",
    "cadre": "cadre", "profession_liberale": "cadre",
    "profession_intermediaire": "profession_intermediaire",
    "employe": None, "ouvrier": None,
}


@lru_cache(maxsize=4)
def _table(path: Path) -> pd.DataFrame:
    return pd.read_csv(path).set_index(["sex", "origin"])


@lru_cache(maxsize=4)
def _census_shares(data_dir: Path) -> dict[str, float]:
    men1 = ah._census(data_dir)[0]
    counts = men1.groupby("csp")["Ensemble"].sum()
    return {
        "profession_liberale": float(counts["profession_liberale"]
                                     / (counts["cadre"] + counts["profession_liberale"])),
        "ouvrier": float(counts["ouvrier"] / (counts["employe"] + counts["ouvrier"])),
    }


def heir_csp_distribution(former_csp: str, sex: str, *, path: Path = MOBILITY_FILE,
                          data_dir: Path = ap.DATA_DIR) -> dict[str, float]:
    """
    Probabilité de chaque CSP active (:data:`HEIR_CSP`) pour un enfant de sexe
    ``sex`` (``"F"`` ou ``"M"``) dont le parent avait la CSP ``former_csp``.

    Raises:
        KeyError: CSP d'origine sans ligne dans la table.
        ValueError: sexe inconnu.
    """
    if sex not in ("F", "M"):
        raise ValueError(f"sex={sex!r} : choisissez 'F' ou 'M'.")
    if former_csp not in ORIGIN_ROW:
        raise KeyError(f"CSP d'origine {former_csp!r} sans ligne de mobilité : CSP couvertes "
                       f"{sorted(ORIGIN_ROW)}.")
    df = _table(path).loc[sex]
    groups = [c for c in df.columns if c not in ("origin_label", "total")]
    row = ORIGIN_ROW[former_csp]
    if row is None:
        weights = df.loc["ensemble", list(EMPLOYEE_ROWS)].to_numpy(dtype=float)
        rows = df.loc[list(EMPLOYEE_ROWS), groups].to_numpy(dtype=float)
        dest = pd.Series(weights @ rows / weights.sum(), index=groups)
    else:
        dest = df.loc[row, groups].astype(float)
    dest = dest / dest.sum()  # arrondis publiés à 0,1 près
    shares = _census_shares(data_dir)
    employees = float(dest[list(EMPLOYEE_ROWS)].sum())
    out = {
        "agriculteur": float(dest["agriculteur"]),
        "artisan_commercant": float(dest["artisan_commercant"]),
        "cadre": float(dest["cadre"]) * (1 - shares["profession_liberale"]),
        "profession_liberale": float(dest["cadre"]) * shares["profession_liberale"],
        "profession_intermediaire": float(dest["profession_intermediaire"]),
        "employe": employees * (1 - shares["ouvrier"]),
        "ouvrier": employees * shares["ouvrier"],
    }
    return out


def draw_heir(former_csp: str, rng: np.random.Generator) -> tuple[str, str]:
    """Sexe et CSP d'un enfant tiré : fils ou fille avec une chance sur deux."""
    sex = "M" if rng.random() < 0.5 else "F"
    dist = heir_csp_distribution(former_csp, sex)
    csp = str(rng.choice(HEIR_CSP, p=np.array([dist[c] for c in HEIR_CSP])))
    logger.debug("Héritier d'un ancien %s : %s, %s", former_csp, sex, csp)
    return sex, csp
