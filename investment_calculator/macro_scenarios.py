"""
Scénarios macro au choix de l'utilisateur (chantier GSE, phase C).

Un scénario décale la moyenne du choc normé d'un seul facteur du GSE, sur une
fenêtre d'années. Les autres facteurs ne reçoivent aucune valeur à la main :
ils suivent par la covariance des chocs, comme l'espérance conditionnelle
d'un vecteur gaussien,

    E[ε | ε_f décalé de m] = Σ[:, f] · m          (Σ : corrélations des chocs).

Les chocs corrélés sont ε = L·z (Cholesky, Σ = L·Lᵀ). Décaler z de
m · L[f, :] donne exactement E[ε] = L·Lᵀ[:, f]·m = Σ[:, f]·m.

Les scénarios sont des données (``macro_scenarios/*.json``), comme les
hypothèses de marché : ajouter un scénario ne demande aucun code.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

__all__ = ["MacroScenario", "conditional_shock_means", "load_macro_scenarios"]

MACRO_SCENARIOS_DIR = Path(__file__).parent / "macro_scenarios"


@dataclass(frozen=True)
class MacroScenario:
    """Décalage de ``magnitude_sd`` écarts-types du choc de ``factor``, années
    ``start_year`` à ``start_year + years - 1`` (année 0 = la première)."""

    id: str
    label: str
    factor: str
    magnitude_sd: float
    start_year: int
    years: int
    effect: str = ""

    def __post_init__(self) -> None:
        if self.years < 1 or self.start_year < 0:
            raise ValueError(
                f"Scénario « {self.id} » : fenêtre de {self.years} an(s) à partir de "
                f"l'année {self.start_year}. Donnez au moins un an, à partir de l'année 0."
            )
        if not np.isfinite(self.magnitude_sd):
            raise ValueError(f"Scénario « {self.id} » : ampleur non finie.")

    def window(self, n_dates: int, dt: float) -> np.ndarray:
        """Masque des dates (n_dates,) dont le choc est décalé ; date 0 exclue."""
        times = dt * np.arange(n_dates)
        # Le choc de la date t_i couvre ]t_{i-1}, t_i] : année k = ]k, k + 1].
        start = times - dt
        return (times > 0) & (start >= self.start_year - 1e-9) & (
            start < self.start_year + self.years - 1e-9
        )

    def independent_shock_shift(
        self, cholesky: np.ndarray, factors: list[str], n_dates: int, dt: float
    ) -> np.ndarray:
        """
        Décalage des chocs indépendants z, (n_facteurs × n_dates).

        Args:
            cholesky: L, Cholesky de la matrice de corrélation des chocs.
            factors: ordre des facteurs de L (``SHOCK_FACTORS``).
            n_dates: dates de la grille, colonne 0 = t = 0.
            dt: pas de temps, en années.
        """
        if self.factor not in factors:
            raise ValueError(
                f"Scénario « {self.id} » : facteur « {self.factor} » inconnu. "
                f"Facteurs du GSE : {', '.join(factors)}."
            )
        row = np.asarray(cholesky, dtype=float)[factors.index(self.factor), :]
        # Un décalage de m écarts-types par an, réparti sur des pas de dt :
        # m·√dt par pas, pour que la somme sur un an décale de m écarts-types.
        per_step = self.magnitude_sd * np.sqrt(dt)
        return np.outer(row * per_step, self.window(n_dates, dt).astype(float))


def conditional_shock_means(scenario: MacroScenario, correlation: np.ndarray,
                            factors: list[str]) -> dict[str, float]:
    """Moyenne attendue de chaque choc corrélé dans la fenêtre : Σ[:, f]·m (pas annuel)."""
    column = np.asarray(correlation, dtype=float)[:, factors.index(scenario.factor)]
    return {name: float(column[k] * scenario.magnitude_sd) for k, name in enumerate(factors)}


@cache
def load_macro_scenarios(scenarios_id: str = "default-2026") -> tuple[MacroScenario, ...]:
    """Charger un jeu de scénarios macro (``macro_scenarios/<id>.json``)."""
    path = MACRO_SCENARIOS_DIR / f"{scenarios_id}.json"
    if not path.exists():
        available = sorted(p.stem for p in MACRO_SCENARIOS_DIR.glob("*.json"))
        raise FileNotFoundError(
            f"Jeu de scénarios macro « {scenarios_id} » introuvable. "
            f"Disponibles : {', '.join(available)}."
        )
    document = json.loads(path.read_text(encoding="utf-8"))
    scenarios = tuple(MacroScenario(**entry) for entry in document["scenarios"])
    ids = [s.id for s in scenarios]
    if len(set(ids)) != len(ids):
        raise ValueError(f"Jeu « {scenarios_id} » : identifiants de scénario en double.")
    logger.info("Scénarios macro %s chargés : %s", scenarios_id, ", ".join(ids))
    return scenarios
