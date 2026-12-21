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
    """
    Décalage de ``magnitude_sd`` écarts-types du choc de ``factor``, années
    ``start_year`` à ``start_year + years - 1`` (année 0 = la première).

    Avec ``recovery_years`` > 0, le choc est suivi d'un retour : pendant les
    ``recovery_years`` années suivantes, le choc est décalé en sens inverse de
    ``magnitude_sd × years / recovery_years`` par an. Le décalage cumulé revient
    à zéro : en moyenne, le niveau (indice actions, prix de l'immobilier)
    rejoint le scénario central au bout du retour.

    ``magnitude_basis`` dit comment lire l'ampleur : ``"per_year"`` (défaut),
    ``magnitude_sd`` écarts-types chaque année ; ``"window"``, ``magnitude_sd``
    écarts-types du choc cumulé sur toute la fenêtre, soit
    ``magnitude_sd / √years`` par an (un événement à 2 écarts-types sur
    15 ans, et non 2 écarts-types chaque année pendant 15 ans).
    """

    id: str
    label: str
    factor: str
    magnitude_sd: float
    start_year: int
    years: int
    effect: str = ""
    recovery_years: int = 0
    magnitude_basis: str = "per_year"

    def __post_init__(self) -> None:
        if self.years < 1 or self.start_year < 0:
            raise ValueError(
                f"Scénario « {self.id} » : fenêtre de {self.years} an(s) à partir de "
                f"l'année {self.start_year}. Donnez au moins un an, à partir de l'année 0."
            )
        if self.recovery_years < 0:
            raise ValueError(
                f"Scénario « {self.id} » : retour sur {self.recovery_years} an(s). "
                "Donnez 0 (pas de retour) ou un nombre d'années positif."
            )
        if self.magnitude_basis not in ("per_year", "window"):
            raise ValueError(
                f"Scénario « {self.id} » : magnitude_basis « {self.magnitude_basis} » "
                "inconnu. Valeurs possibles : per_year, window."
            )
        if not np.isfinite(self.magnitude_sd):
            raise ValueError(f"Scénario « {self.id} » : ampleur non finie.")

    def _between(self, n_dates: int, dt: float, first: float, last: float) -> np.ndarray:
        times = dt * np.arange(n_dates)
        # Le choc de la date t_i couvre ]t_{i-1}, t_i] : année k = ]k, k + 1].
        start = times - dt
        return (times > 0) & (start >= first - 1e-9) & (start < last - 1e-9)

    def window(self, n_dates: int, dt: float) -> np.ndarray:
        """Masque des dates (n_dates,) du choc ; date 0 exclue."""
        return self._between(n_dates, dt, self.start_year, self.start_year + self.years)

    def recovery_window(self, n_dates: int, dt: float) -> np.ndarray:
        """Masque des dates (n_dates,) du retour (vide sans retour)."""
        end = self.start_year + self.years
        return self._between(n_dates, dt, end, end + self.recovery_years)

    @property
    def annual_magnitude_sd(self) -> float:
        """Décalage du choc normé par an pendant le choc, en écarts-types."""
        if self.magnitude_basis == "window":
            return self.magnitude_sd / float(np.sqrt(self.years))
        return self.magnitude_sd

    @property
    def recovery_magnitude_sd(self) -> float:
        """Décalage annuel pendant le retour, de signe opposé au choc."""
        if self.recovery_years == 0:
            return 0.0
        return -self.annual_magnitude_sd * self.years / self.recovery_years

    def profile(self, n_dates: int, dt: float) -> np.ndarray:
        """Décalage du choc normé du facteur, en écarts-types par an, date par date."""
        return (self.annual_magnitude_sd * self.window(n_dates, dt)
                + self.recovery_magnitude_sd * self.recovery_window(n_dates, dt))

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
        return np.outer(row, self.profile(n_dates, dt) * np.sqrt(dt))


def conditional_shock_means(scenario: MacroScenario, correlation: np.ndarray,
                            factors: list[str]) -> dict[str, float]:
    """
    Moyenne attendue de chaque choc corrélé pendant le choc : Σ[:, f]·m (pas
    annuel). Pendant le retour, la moyenne est la même multipliée par
    ``recovery_magnitude_sd / magnitude_sd``.
    """
    column = np.asarray(correlation, dtype=float)[:, factors.index(scenario.factor)]
    return {name: float(column[k] * scenario.annual_magnitude_sd)
            for k, name in enumerate(factors)}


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
