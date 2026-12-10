"""
Départ à la retraite d'un agent : âge légal par date de naissance et taux de
remplacement médian.

- L'âge légal est une donnée réglementaire, décrite par pays et par millésime
  dans ``investment_calculator/retirement_rules/*.json``, comme la fiscalité
  (ADR 0001). Un fichier ``draft`` est refusé au chargement, sauf demande
  explicite : un âge non validé ne doit pas atteindre un utilisateur.
- Le taux de remplacement est le taux médian publié par la DREES (Études et
  Résultats n° 926, 2015, graphique 3) par sexe et par tranche de salaire net
  mensuel moyen de fin de carrière, en euros 2012. Le salaire de l'agent est
  ramené en euros 2012 par l'indice des prix à la consommation de l'Insee.
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)

__all__ = ["KNOWN_GAPS", "DraftRetirementRulesError", "RetirementRules", "load_retirement_rules",
           "median_replacement_rate", "price_ratio"]

RULES_DIR = Path(__file__).resolve().parents[1] / "retirement_rules"
DATA_DIR = Path(__file__).resolve().parents[2] / "market_data" / "insee"

KNOWN_GAPS = [
    "Taux de remplacement : retraités nés en 1946 (EIR 2012), avant les réformes suivantes ; "
    "taux médian de sa tranche, sans dispersion ; « toutes carrières », carrière complète "
    "ou non.",
    "Hommes sous 1 000 € : case non publiée ; la tranche publiée la plus proche est retenue.",
    "Le départ se fait à l'âge légal : ni départ anticipé, ni décote, ni surcote, ni cumul "
    "emploi-retraite.",
]


class DraftRetirementRulesError(RuntimeError):
    """Les règles demandées sont au statut ``draft`` et n'ont pas été autorisées."""


@dataclass(frozen=True)
class RetirementRules:
    """Âge légal par date de naissance."""

    id: str
    status: str
    bounds: tuple[tuple[date | None, int, int], ...]

    def legal_age(self, birth: date) -> float:
        """Âge légal en années (les mois en douzièmes) pour une date de naissance."""
        for born_before, years, months in self.bounds:
            if born_before is None or birth < born_before:
                return years + months / 12
        raise ValueError(f"Aucune règle pour une naissance le {birth} : le fichier est incomplet.")


def load_retirement_rules(country: str = "FR", year: int = 2026, *,
                          allow_draft: bool = False,
                          rules_dir: Path = RULES_DIR) -> RetirementRules:
    """
    Charge ``retirement_rules/<pays>-<année>.json``.

    Raises:
        DraftRetirementRulesError: fichier ``draft`` sans ``allow_draft=True``.
    """
    path = rules_dir / f"{country.lower()}-{year}.json"
    if not path.exists():
        raise FileNotFoundError(
            f"Règles de retraite {country} {year} absentes : déposez {path.name} dans "
            f"{rules_dir}."
        )
    doc = json.loads(path.read_text(encoding="utf-8"))
    if doc["status"] == "draft" and not allow_draft:
        raise DraftRetirementRulesError(
            f"Les règles {doc['id']} sont au statut draft (validated_by vide) : faites-les "
            "valider par une personne contre le texte officiel, ou passez allow_draft=True "
            "pour une étude qui le déclare."
        )
    bounds = tuple(
        (date.fromisoformat(r["born_before"]) if r["born_before"] else None,
         int(r["years"]), int(r["months"]))
        for r in doc["legal_age"]
    )
    if bounds[-1][0] is not None:
        raise ValueError(f"{path.name} : la dernière règle doit couvrir toutes les naissances "
                         "suivantes (born_before null).")
    return RetirementRules(id=doc["id"], status=doc["status"], bounds=bounds)


@lru_cache(maxsize=2)
def _replacement_table(data_dir: Path) -> pd.DataFrame:
    df = pd.read_csv(data_dir / "agents" / "taux_remplacement_salaire_eir2012.csv")
    bound = df["wage_band"].str.replace(r"[<>\s ]", "", regex=True).astype(float)
    df["upper"] = [b if s.strip().startswith("<") else math.inf
                   for b, s in zip(bound, df["wage_band"], strict=True)]
    return df


@lru_cache(maxsize=2)
def _cpi(data_dir: Path) -> pd.Series:
    df = pd.read_csv(data_dir / "ipc_001759970_annuel.csv")
    return df.set_index("year")["cpi_annual_mean"]


def price_ratio(from_year: int, to_year: int, data_dir: Path = DATA_DIR) -> float:
    """Indice des prix moyen de ``to_year`` sur celui de ``from_year`` (IPC Insee)."""
    cpi = _cpi(data_dir)
    for y in (from_year, to_year):
        if y not in cpi.index:
            raise KeyError(f"Indice des prix {y} absent : la série couvre "
                           f"{cpi.index.min()}-{cpi.index.max()}.")
    return float(cpi[to_year] / cpi[from_year])


def median_replacement_rate(monthly_net_salary_2012: float, sex: str,
                            data_dir: Path = DATA_DIR) -> float:
    """
    Taux de remplacement médian (0,75 pour 75 %) d'un salaire net mensuel de fin
    de carrière exprimé en euros 2012, pour ``sex`` = ``"F"`` ou ``"M"``.
    """
    if sex not in ("F", "M"):
        raise ValueError(f"sex={sex!r} : choisissez 'F' ou 'M'.")
    df = _replacement_table(data_dir)
    col = "women_all" if sex == "F" else "men_all"
    published = df[df[col].notna()]
    row = published[published["upper"] > monthly_net_salary_2012].iloc[0] \
        if (published["upper"] > monthly_net_salary_2012).any() else published.iloc[-1]
    return float(row[col]) / 100
