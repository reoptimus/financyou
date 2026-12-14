"""
Profils d'agents par catégorie socioprofessionnelle (CSP), tirés des
tableaux publics de ``market_data/insee/agents``.

Un agent reçoit, selon la CSP de la personne de référence du ménage :

- un patrimoine net (ou brut), tiré dans la distribution publiée par
  l'enquête Histoire de vie et Patrimoine 2020-2021 ;
- un niveau de vie annuel par unité de consommation (ERFS 2024) ;
- la détention ou non de chaque actif (résidence principale, assurance-vie,
  valeurs mobilières...), aux taux publiés pour sa CSP ;
- des quotients de mortalité par âge (table France 2023-2025), corrigés pour
  sa CSP.

Les données publiées ne donnent que quelques points de chaque distribution.
Tout ce qui les relie est une hypothèse, listée dans ``KNOWN_GAPS`` et
rappelée dans chaque fonction. Rien n'est inventé : sans donnée pour une
CSP, la fonction lève une erreur.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

__all__ = ["CSP_GROUPS", "KNOWN_GAPS", "AgentData", "csp_life_expectancy", "csp_survival",
           "load_agent_data",
           "pareto_tail_index", "sample_holdings", "sample_living_standard", "sample_wealth",
           "wealth_quantile"]

DATA_DIR = Path(__file__).resolve().parents[2] / "market_data" / "insee" / "agents"

KNOWN_GAPS = [
    "Patrimoine : sous le 9e décile, interpolation en logarithme entre D1, médiane et D9 "
    "publiés (pente prolongée sous D1) ; au-dessus, queue de Pareto dont l'indice redonne la "
    "moyenne publiée. La forme entre ces points est une hypothèse.",
    "Niveau de vie : loi lognormale calée sur la médiane et la moyenne publiées. L'Insee ne "
    "publie pas de déciles par CSP : la dispersion est une hypothèse.",
    "Détention d'actifs : tirages indépendants d'un actif à l'autre. Les corrélations "
    "(un ménage qui a des actions a plus souvent une assurance-vie) ne sont pas reproduites.",
    "Détention et patrimoine sont tirés séparément : un ménage peut détenir sa résidence "
    "principale avec un patrimoine faible.",
    "Mortalité par CSP : les quotients 2023-2025 sont multipliés par un facteur constant "
    "après 35 ans, choisi pour retrouver l'écart d'espérance de vie à 35 ans mesuré en "
    "2009-2013 (IP1584). Ces écarts sont supposés stables depuis.",
]

# Correspondance entre la CSP d'un agent (nomenclature du patrimoine, 11
# catégories) et les nomenclatures plus grossières des autres tableaux.
# C'est un choix de modélisation, pas une donnée publiée.
CSP_GROUPS: dict[str, dict[str, str | tuple[str, ...]]] = {
    "agriculteur": {"income": "independant", "life": "agriculteur",
                    "holdings": ("agriculteur",)},
    "artisan_commercant": {"income": "independant", "life": "artisan_commercant",
                           "holdings": ("artisan_commercant",)},
    "profession_liberale": {"income": "cadre", "life": "cadre",
                            "holdings": ("profession_liberale",)},
    "cadre": {"income": "cadre", "life": "cadre", "holdings": ("cadre",)},
    "profession_intermediaire": {"income": "profession_intermediaire",
                                 "life": "profession_intermediaire",
                                 "holdings": ("profession_intermediaire",)},
    "employe": {"income": "employe", "life": "employe", "holdings": ("employe",)},
    "ouvrier": {"income": "ouvrier", "life": "ouvrier",
                "holdings": ("ouvrier_qualifie", "ouvrier_non_qualifie")},
    "retraite_independant": {"life": "artisan_commercant",
                             "holdings": ("retraite_independant",)},
    "retraite_cadre": {"life": "cadre", "holdings": ("retraite_cadre",)},
    "retraite_autre_salarie": {"life": "ensemble", "holdings": ("retraite_autre_salarie",)},
    "inactif": {"life": "inactif_non_retraite", "holdings": ("inactif",)},
}

HOLDING_COLUMNS = ("main_residence", "other_dwelling", "tax_free_passbook", "taxed_passbook",
                   "housing_savings", "life_insurance", "retirement_savings", "securities",
                   "employee_savings", "professional")


@dataclass(frozen=True)
class AgentData:
    """Les tableaux publics, lus une fois."""

    wealth: pd.DataFrame
    holdings: pd.DataFrame
    living_standard: pd.DataFrame
    life_expectancy: pd.DataFrame
    mortality: pd.DataFrame


@lru_cache(maxsize=1)
def load_agent_data(data_dir: Path = DATA_DIR) -> AgentData:
    """Lit les CSV de ``market_data/insee/agents``."""
    try:
        return AgentData(
            wealth=pd.read_csv(data_dir / "patrimoine_csp_2021.csv").set_index("csp"),
            holdings=pd.read_csv(data_dir / "detention_actifs_csp_2021.csv").set_index("csp"),
            living_standard=pd.read_csv(data_dir / "niveau_vie_csp_2024.csv").set_index("csp"),
            life_expectancy=pd.read_csv(data_dir / "esperance_vie_35_csp.csv"),
            mortality=pd.read_csv(data_dir / "mortalite_triennale_2023_2025.csv"),
        )
    except FileNotFoundError as exc:
        raise FileNotFoundError(
            f"Données d'agents absentes ({exc.filename}) : régénérez-les avec "
            "examples/extract_agent_data.py (voir market_data/insee/agents/README.md)."
        ) from exc


def _group(csp: str, table: str) -> str | tuple[str, ...]:
    if csp not in CSP_GROUPS:
        raise KeyError(f"CSP inconnue « {csp} » : choisissez parmi {sorted(CSP_GROUPS)}.")
    if table not in CSP_GROUPS[csp]:
        raise ValueError(
            f"Pas de donnée « {table} » publiée pour la CSP « {csp} » : par exemple, l'ERFS ne "
            "donne pas le niveau de vie des retraités par ancienne CSP."
        )
    return CSP_GROUPS[csp][table]


_GRID = (np.arange(90_000) + 0.5) / 100_000  # rangs du corps, de 0 à 0,9


def _body_quantile(row: pd.Series, kind: str, u: np.ndarray) -> np.ndarray:
    """Quantile log-linéaire par morceaux entre D1, médiane et D9 (u ≤ 0,9)."""
    p = np.array([0.1, 0.5, 0.9])
    logq = np.log([row[f"{kind}_d1"], row[f"{kind}_median"], row[f"{kind}_d9"]])
    low = logq[0] + (u - p[0]) * (logq[1] - logq[0]) / (p[1] - p[0])
    high = logq[1] + (u - p[1]) * (logq[2] - logq[1]) / (p[2] - p[1])
    return np.asarray(np.exp(np.where(u < p[1], low, high)), dtype=float)


def pareto_tail_index(csp: str, *, kind: str = "net", data: AgentData | None = None) -> float:
    """
    Indice α de la queue de Pareto au-dessus de D9, choisi pour que la moyenne
    de la loi égale la moyenne publiée.

    Le dixième le plus riche a pour moyenne D9·α/(α−1) ; il porte ce que le
    corps (90 % des ménages) laisse de la moyenne publiée.
    """
    data = data or load_agent_data()
    row = data.wealth.loc[csp]
    body = float(_body_quantile(row, kind, _GRID).mean() * 0.9)
    top_mean = (row[f"{kind}_mean"] - body) / 0.1
    ratio = top_mean / row[f"{kind}_d9"]
    if ratio <= 1:
        raise ValueError(
            f"CSP « {csp} » : la moyenne publiée est trop basse pour une queue au-dessus de D9 "
            "(moyenne du dernier décile ≤ D9). Vérifiez le tableau de patrimoine."
        )
    return float(ratio / (ratio - 1))


def wealth_quantile(csp: str, u: float, *, kind: str = "net",
                    data: AgentData | None = None) -> float:
    """Quantile de rang ``u`` de la loi de patrimoine de :func:`sample_wealth`."""
    if not 0 < u < 1:
        raise ValueError(f"Rang {u} : donnez une valeur dans ]0, 1[.")
    data = data or load_agent_data()
    row = data.wealth.loc[csp]
    if u < 0.9:
        return float(_body_quantile(row, kind, np.array([u]))[0])
    alpha = pareto_tail_index(csp, kind=kind, data=data)
    return float(row[f"{kind}_d9"] * (0.1 / (1 - u)) ** (1 / alpha))


def sample_wealth(csp: str, n: int, rng: np.random.Generator, *, kind: str = "net",
                  data: AgentData | None = None) -> np.ndarray:
    """
    Patrimoine de ``n`` ménages de la CSP, en euros de début 2021.

    Hypothèse (``KNOWN_GAPS``) : sous D9, le logarithme du patrimoine est
    linéaire en rang entre D1 et la médiane, puis entre la médiane et D9 (pente
    prolongée sous D1) ; au-dessus de D9, une loi de Pareto dont l'indice
    redonne la moyenne publiée (:func:`pareto_tail_index`). La loi passe ainsi
    par les quatre valeurs publiées : D1, médiane, D9 et moyenne.
    """
    if kind not in ("net", "gross"):
        raise ValueError(f"kind={kind!r} : choisissez 'net' ou 'gross'.")
    data = data or load_agent_data()
    if csp not in data.wealth.index:
        raise KeyError(f"CSP « {csp} » absente du tableau de patrimoine.")
    row = data.wealth.loc[csp]
    alpha = pareto_tail_index(csp, kind=kind, data=data)
    u = rng.uniform(size=n)
    tail = row[f"{kind}_d9"] * (0.1 / np.maximum(1 - u, 1e-12)) ** (1 / alpha)
    return np.where(u < 0.9, _body_quantile(row, kind, np.minimum(u, 0.9)), tail)


def sample_living_standard(csp: str, n: int, rng: np.random.Generator,
                           data: AgentData | None = None) -> np.ndarray:
    """
    Niveau de vie annuel par unité de consommation, euros 2024.

    Hypothèse (``KNOWN_GAPS``) : loi lognormale de médiane m et de moyenne M
    publiées, donc σ = √(2 ln(M/m)).
    """
    data = data or load_agent_data()
    group = _group(csp, "income")
    row = data.living_standard.loc[group]
    sigma = float(np.sqrt(2 * np.log(row["mean"] / row["median"])))
    return np.asarray(row["median"] * np.exp(sigma * rng.standard_normal(n)))


def sample_holdings(csp: str, n: int, rng: np.random.Generator,
                    data: AgentData | None = None) -> pd.DataFrame:
    """
    Détention (booléen) de chaque actif pour ``n`` ménages.

    Les ouvriers mélangent qualifiés et non qualifiés au prorata de leur part
    publiée des ménages. Hypothèse (``KNOWN_GAPS``) : tirages indépendants
    d'un actif à l'autre.
    """
    data = data or load_agent_data()
    groups = _group(csp, "holdings")
    assert isinstance(groups, tuple)
    rows = data.holdings.loc[list(groups)]
    weights = rows["share_households"] / rows["share_households"].sum()
    rates = (rows[list(HOLDING_COLUMNS)].mul(weights, axis=0).sum() / 100).to_numpy()
    draws = rng.uniform(size=(n, len(HOLDING_COLUMNS))) < rates
    return pd.DataFrame(draws, columns=list(HOLDING_COLUMNS))


def _life_expectancy(q: np.ndarray, age: int) -> float:
    """
    Espérance de vie à ``age``, décès en milieu d'année ; q en probabilité.
    La table s'arrête à 104 ans : les survivants au-delà sont comptés jusqu'à
    105 ans seulement, ce qui sous-estime de quelques centièmes d'année.
    """
    survival = np.cumprod(1 - q[age:])
    return float(survival.sum() + 0.5)


def csp_life_expectancy(csp: str, sex: str, age: int, data: AgentData | None = None) -> float:
    """
    Espérance de vie à ``age`` révolu, en années, pour la CSP et le sexe, sur
    les quotients de :func:`csp_survival`. ``sex = "?"`` (sexe non connu du
    tirage) donne la moyenne des deux sexes.

    Raises:
        ValueError: sexe inconnu, ou âge hors de la table (0 à 104 ans).
    """
    if not 0 <= age <= 104:
        raise ValueError(f"Âge {age} hors de la table de mortalité (0 à 104 ans).")
    if sex == "?":
        return 0.5 * (csp_life_expectancy(csp, "F", age, data)
                      + csp_life_expectancy(csp, "M", age, data))
    return _life_expectancy(csp_survival(csp, sex, data), age)


def csp_survival(csp: str, sex: str, data: AgentData | None = None) -> np.ndarray:
    """
    Quotients de mortalité par âge révolu (0 à 104 ans), en probabilité, pour
    la CSP et le sexe (``"F"`` ou ``"M"``).

    Hypothèse (``KNOWN_GAPS``) : à partir de 35 ans, les quotients 2023-2025
    sont multipliés par un facteur k tel que l'espérance de vie à 35 ans
    s'écarte de celle de l'ensemble du même nombre d'années qu'en 2009-2013.
    """
    if sex not in ("F", "M"):
        raise ValueError(f"sex={sex!r} : choisissez 'F' ou 'M'.")
    data = data or load_agent_data()
    group = _group(csp, "life")
    base = np.asarray(data.mortality[f"q_{sex.lower()}"].to_numpy(dtype=float) / 100_000,
                      dtype=float)
    if group == "ensemble":
        return base
    le = data.life_expectancy
    recent = le[(le["period"] == "2009-2013") & (le["sex"] == sex)].set_index("csp")["e35"]
    gap = float(recent[group] - recent["ensemble"])
    target = _life_expectancy(base, 35) + gap

    def scaled(k: float) -> np.ndarray:
        q: np.ndarray = base.copy()
        q[35:] = np.minimum(q[35:] * k, 1.0)
        return q

    lo, hi = 0.05, 20.0
    for _ in range(80):
        mid = np.sqrt(lo * hi)
        if _life_expectancy(scaled(mid), 35) > target:
            lo = mid
        else:
            hi = mid
    return scaled(np.sqrt(lo * hi))
