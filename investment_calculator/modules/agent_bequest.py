"""
Décès d'un foyer retraité et ce que ses enfants reçoivent : première étape
de l'enchaînement des générations (lacunes T1, T4 et T16 du squelette
« transmission »).

Un foyer retraité tiré par :mod:`agent_retiree` a une trajectoire de
patrimoine net, année par année, calculée par l'appelant. Ce module :

1. tire l'âge au décès de chaque adulte, dans la table de mortalité de son
   sexe et de son ancienne CSP (:func:`agent_profiles.csp_survival`) ;
2. ouvre une succession à chaque décès qui transmet quelque chose aux
   enfants, et en calcule les droits par enfant avec les règles validées du
   régime fiscal (:func:`estate_tax.inheritance_by_child`).

Pour un couple, ce qui se passe au premier décès dépend du régime
matrimonial et de l'option du conjoint survivant : c'est un choix de
modélisation que l'appelant fait explicitement (``first_death_rule``), sans
valeur par défaut (T16). Cas central choisi par seb le 2026-12-13 :
``"spouse_takes_all"`` ; ``"half_to_children"`` sert de robustesse.

- ``"spouse_takes_all"`` : le survivant reçoit la succession, exonéré ; une
  seule succession au second décès, un abattement par enfant (le contrat
  d'assurance-vie du premier défunt va toutefois aux enfants dès son décès) ;
- ``"half_to_children"`` : la moitié du patrimoine commun passe aux enfants
  au premier décès (abattement du premier parent), le survivant garde
  l'autre moitié, transmise au second décès (abattement du second parent).

Le nombre d'enfants se tire par :func:`draw_children` dans l'enquête Famille
et logements 2011 (Insee, France portrait social 2013) : par génération de
1931 à 1960 (annexe 1), par CSP pour la génération 1961-1965 (annexe 3), choix
de seb du 2026-12-14. L'âge des enfants au décès se déduit de l'âge moyen des
mères à la naissance de leurs enfants, par génération (:func:`heir_age`,
Insee Focus n° 25).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from investment_calculator.modules import agent_profiles as ap
from investment_calculator.modules.estate_tax import (
    KNOWN_GAPS as ESTATE_GAPS,
)
from investment_calculator.modules.estate_tax import (
    Inheritance,
    InheritanceRules,
    inheritance_by_child,
)

logger = logging.getLogger(__name__)

__all__ = ["FIRST_DEATH_RULES", "KNOWN_GAPS", "EstateTransfer", "children_distribution",
           "death_ages", "draw_children", "draw_death_age", "estate_transfers", "heir_age",
           "life_insurance_share", "mean_age_at_birth", "CareHome", "load_care_home",
           "care_home_shortfall", "with_care_home", "draw_gift", "gift_amount_distribution",
           "gift_probability", "household_type_wealth_factor", "retiree_household_share",
           "retiree_ownership_type"]

FIRST_DEATH_RULES = ("spouse_takes_all", "half_to_children")

LAST_AGE = 105
"""Âge attribué à qui survit au-delà de la table (elle s'arrête à 104 ans)."""

KNOWN_GAPS = [
    *(gap for gap in ESTATE_GAPS if not gap.startswith("Un seul parent")),
    "Âge au décès : quotients 2023-2025 de l'ancienne CSP (voir agent_profiles.KNOWN_GAPS), "
    "fixes dans le temps (pas de gains d'espérance de vie futurs) ; sexe inconnu : moyenne "
    "des quotients femmes et hommes ; survivants à 104 ans décédés à 105 ans.",
    "Couple : les deux conjoints ont l'âge de la personne de référence ; leurs décès sont "
    "indépendants.",
    "Succession ouverte au début de l'année du décès, sur le patrimoine net de ce moment ; "
    "un patrimoine net négatif ne transmet rien (aucune dette reprise par les enfants).",
    "Après un premier décès en « half_to_children », le patrimoine du survivant suit la "
    "trajectoire du couple divisée par deux : le budget n'est pas recalculé (pension de "
    "réversion, perte d'une pension, dépenses d'une personne seule).",
    "Seuils et barème appliqués aux montants en euros constants, comme si la loi suivait "
    "les prix (convention de transmission.py).",
    "Nombre d'enfants : enfants nés vivants ou adoptés déclarés en 2011 (Famille et logements, "
    "ménages ordinaires, métropole), les mêmes pour les deux parents, tous supposés vivants "
    "et héritiers ; ni petits-enfants, ni donation, ni testament. Table des femmes pour un "
    "couple ou un sexe inconnu. Générations nées avant 1931 : celle de 1931-1935. Classe "
    "« 4 ou plus » : les deux entiers qui encadrent sa moyenne déduite (4-5, ou 5-6 pour les "
    "femmes de 1931-1935), en proportions qui redonnent la moyenne publiée.",
    "Âge des enfants : tous nés à l'âge moyen des mères de la génération de la personne de "
    "référence (Insee Focus n° 25, état civil), sans dispersion ni écart entre aînés et "
    "cadets ; la mère est supposée avoir l'âge de la personne de référence, homme seul "
    "compris (la série des pères s'arrête à la génération 1953).",
    "Assurance-vie : part moyenne dans le patrimoine brut des ménages de la CSP de retraité "
    "(Insee, Patrimoine 2021, rapport des moyennes), appliquée au patrimoine net de chaque "
    "foyer et constante jusqu'au décès ; un contrat par conjoint, de même valeur, enfants "
    "bénéficiaires (choix de seb du 2026-12-18). Âge aux versements inconnu : tout avant "
    "l'âge limite ou tout après, sans partage ; après l'âge limite, tout le capital est "
    "compté comme primes (borne haute, les produits étant exonérés).",
    "Résidence principale : l'abattement du CGI 764 bis (occupation au décès par le conjoint "
    "ou un enfant mineur) n'est pas appliqué ; il ne jouerait qu'au premier décès de la "
    "variante « half_to_children ».",
    "Foyer sans enfant : la succession part hors ligne directe (frères et sœurs, neveux) ; "
    "elle n'est pas calculée ici (voir estate_tax.load_other_heir_rules).",
    "Donations : probabilité qu'un foyer donne = part des ménages de sa CSP de retraité "
    "ayant déjà donné (Insee, HVP 2023-2024), appliquée comme une donation future à un "
    "patrimoine observé en 2021 qui en est peut-être déjà net (double compte possible) ; "
    "une seule donation, l'année 0, du même montant à chaque enfant, partagée à parts "
    "égales entre les conjoints ; montant uniforme dans la tranche Insee, la tranche "
    "« 100 000 € ou plus » prise à 100 000 € (borne basse) ; plafonnée au patrimoine net ; "
    "ni don familial d'argent exonéré, ni petits-enfants.",
    "Fin de vie en établissement : une part des défunts tirée au hasard, la même pour tous "
    "(un quart des décès en 2019, DREES), sans lien avec l'âge, le sexe, la CSP ou la "
    "présence d'un conjoint ; seul le dernier survivant d'un couple y entre. Séjour de durée "
    "fixe, la moyenne déduite en régime permanent (résidents / sorties définitives), juste "
    "avant le décès. Le patrimoine paie le reste à charge moyen de la tranche de ressources "
    "(DREES, Autonomix 2019, avant aide sociale à l'hébergement, récupérable sur la "
    "succession) moins la pension du résident, en euros constants ; argent de poche, "
    "vente du logement et pension de réversion ignorés.",
    "Patrimoine selon le type de foyer (levier « type_foyer ») : l'Insee ne publie pas de "
    "montant par type de ménage. Approximation acceptée par seb le 2026-12-31 : la part "
    "immobilière du patrimoine brut de la CSP (Patrimoine 2021) suit le taux de "
    "propriétaires de la résidence principale du type de foyer (RPM 2024, fiche 2.8, tous "
    "âges confondus, ni retraités ni 65 ans ou plus seulement) ; le reste du patrimoine "
    "ne dépend pas du type ; la moyenne sur les foyers retraités tirés (MEN5) est "
    "conservée ; facteur calculé sur le brut et appliqué au patrimoine net tiré.",
]

CHILDREN_FILE = ap.DATA_DIR / "enfants_efl2011.csv"

# CSP du générateur -> catégorie sociale de l'annexe 3 (choix de modélisation).
CHILDREN_CSP = {
    "agriculteur": "agriculteur", "artisan_commercant": "artisan_commercant",
    "cadre": "cadre", "profession_liberale": "cadre",
    "profession_intermediaire": "profession_intermediaire", "employe": "employe",
    "ouvrier": "ouvrier",
}

FIRST_GENERATION, CSP_GENERATION, LAST_GENERATION = 1931, 1961, 1965

PARENT_AGE_FILE = ap.DATA_DIR / "age_parents_naissance_if25.csv"

COMPOSITION_FILE = ap.DATA_DIR / "composition_patrimoine_brut_2021.csv"

LIFE_INSURANCE_PREMIUMS = ("before_limit", "after_limit")
"""Âge de l'assuré aux versements : avant l'âge limite du régime (990 I) ou après (757 B)."""


@dataclass(frozen=True)
class EstateTransfer:
    """Une succession ouverte au décès d'un parent."""

    year: int
    """Année de la projection (0 = aujourd'hui)."""
    deceased_age: int
    estate: float
    """Succession reçue par les enfants, hors assurance-vie, avant droits."""
    inheritance: Inheritance
    life_insurance: float = 0.0
    """Capital d'assurance-vie versé aux enfants à ce décès, hors succession."""

    @property
    def duties(self) -> float:
        return self.inheritance.total_taxes

    @property
    def net(self) -> float:
        return self.inheritance.total_net


@lru_cache(maxsize=32)
def _quotients(former_csp: str, sex: str) -> np.ndarray:
    if sex == "?":
        mean: np.ndarray = 0.5 * (ap.csp_survival(former_csp, "F")
                                  + ap.csp_survival(former_csp, "M"))
        return mean
    return ap.csp_survival(former_csp, sex)


def draw_death_age(former_csp: str, sex: str, age: int, rng: np.random.Generator) -> int:
    """
    Âge au décès d'une personne vivante à ``age`` ans, tiré année par année
    dans les quotients de mortalité de son ancienne CSP et de son sexe
    (``"F"``, ``"M"`` ou ``"?"`` si inconnu).
    """
    q = _quotients(former_csp, sex)
    if not 0 <= age < len(q):
        raise ValueError(f"Âge {age} hors de la table de mortalité (0 à {len(q) - 1} ans).")
    deaths = rng.random(len(q) - age) < q[age:]
    hit = np.flatnonzero(deaths)
    return int(age + hit[0]) if hit.size else LAST_AGE


def death_ages(former_csp: str, sexes: Sequence[str], age: int,
               rng: np.random.Generator) -> tuple[int, ...]:
    """Âge au décès de chaque adulte du foyer, tous supposés avoir ``age`` ans."""
    return tuple(draw_death_age(former_csp, sex, age, rng) for sex in sexes)


@lru_cache(maxsize=4)
def _children_table(path: Path) -> pd.DataFrame:
    return pd.read_csv(path)


def children_distribution(former_csp: str, birth_year: int, sex: str = "F", *,
                          path: Path = CHILDREN_FILE) -> np.ndarray:
    """
    Probabilité d'avoir 0, 1, 2… enfants (indice = nombre d'enfants) pour une personne née en
    ``birth_year``, d'ancienne CSP ``former_csp``.

    Générations 1931 à 1960 : annexe 1 (toutes CSP) ; 1961 à 1965 : annexe 3
    (par CSP) ; avant 1931 : génération 1931-1935. La classe « 4 ou plus » est
    partagée entre les deux entiers qui encadrent sa moyenne, déduite de la
    moyenne publiée (4 et 5 enfants pour toutes les lignes sauf femmes 1931-1935 :
    5 et 6).

    Raises:
        NotImplementedError: génération née après 1965, hors de l'enquête.
        KeyError: CSP sans catégorie dans l'annexe 3 (génération 1961-1965).
    """
    if birth_year > LAST_GENERATION:
        raise NotImplementedError(
            f"Génération {birth_year} : l'enquête Famille et logements 2011 s'arrête aux "
            f"générations {LAST_GENERATION} (vie féconde non achevée après). Fournissez une "
            "source de descendance pour les générations plus jeunes."
        )
    sex = "F" if sex == "?" else sex
    df = _children_table(path)
    year = max(birth_year, FIRST_GENERATION)
    start = FIRST_GENERATION + 5 * ((year - FIRST_GENERATION) // 5)
    generation = f"{start}-{start + 4}"
    if year >= CSP_GENERATION:
        if former_csp not in CHILDREN_CSP:
            raise KeyError(f"CSP {former_csp!r} sans catégorie dans l'annexe 3 : CSP couvertes "
                           f"{sorted(CHILDREN_CSP)}.")
        rows = df[(df["table"] == "annexe3") & (df["group"] == CHILDREN_CSP[former_csp])]
    else:
        rows = df[(df["table"] == "annexe1") & (df["group"] == "ensemble")]
    row = rows[(rows["sex"] == sex) & (rows["generation"] == generation)].iloc[0]
    p = row[["p0", "p1", "p2", "p3", "p4plus"]].to_numpy(dtype=float)
    p = p / p.sum()  # arrondis publiés : sommes de 99,9 à 100,1 %
    # Moyenne de la classe « 4 ou plus » déduite de la moyenne publiée.
    m4 = (row["mean"] - p[1] - 2 * p[2] - 3 * p[3]) / p[4]
    if not 4 <= m4 < 8:
        raise ValueError(f"Moyenne de la classe « 4 ou plus » {m4:.2f} hors de [4, 8[ : "
                         f"vérifiez la ligne {generation} de {path.name}.")
    k = int(m4)
    probs = np.zeros(k + 2)
    probs[:4] = p[:4]
    probs[k] += p[4] * (k + 1 - m4)
    probs[k + 1] += p[4] * (m4 - k)
    return probs


def draw_children(former_csp: str, birth_year: int, rng: np.random.Generator,
                  sex: str = "F") -> int:
    """Nombre d'enfants tiré dans :func:`children_distribution`."""
    probs = children_distribution(former_csp, birth_year, sex)
    return int(rng.choice(len(probs), p=probs))


@lru_cache(maxsize=4)
def _mother_ages(path: Path) -> pd.Series:
    return pd.read_csv(path).set_index("generation")["mean_age_mothers"].dropna()


def mean_age_at_birth(birth_year: int, *, path: Path = PARENT_AGE_FILE) -> float:
    """
    Âge moyen des mères de la génération ``birth_year`` à la naissance de leurs
    enfants (Insee Focus n° 25, figure 2, générations 1900 à 1963).

    Raises:
        NotImplementedError: génération hors de la série publiée.
    """
    ages = _mother_ages(path)
    if birth_year not in ages.index:
        raise NotImplementedError(
            f"Génération {birth_year} hors de la série de l'Insee Focus n° 25 "
            f"({ages.index.min()}-{ages.index.max()}) : fournissez une source pour cette "
            "génération."
        )
    return float(ages.loc[birth_year])


def heir_age(parent_birth_year: int, deceased_age: int) -> float:
    """Âge des enfants au décès d'un parent né en ``parent_birth_year``."""
    return deceased_age - mean_age_at_birth(parent_birth_year)


@lru_cache(maxsize=4)
def _composition(path: Path) -> pd.DataFrame:
    return pd.read_csv(path).set_index("csp")


def life_insurance_share(csp: str, *, path: Path = COMPOSITION_FILE) -> float:
    """
    Part de l'assurance-vie dans le patrimoine brut moyen des ménages de la CSP
    ``csp`` (Insee, Patrimoine et endettement des ménages en 2021).

    Raises:
        KeyError: CSP absente du tableau.
    """
    df = _composition(path)
    if csp not in df.index:
        raise KeyError(f"CSP {csp!r} absente de {path.name} : CSP couvertes {sorted(df.index)}.")
    return float(df.loc[csp, "life_insurance"]) / 100


GIFT_FILE = ap.DATA_DIR / "donations_2024.csv"

# CSP de retraité du générateur -> groupes de l'Insee (HVP 2023-2024).
RETIREE_GIFT_GROUPS = {
    "retraite_independant": ("retraite_independant",),
    "retraite_cadre": ("retraite_cadre",),
    "retraite_autre_salarie": ("retraite_profession_intermediaire",
                               "retraite_employe_ouvrier"),
}
GIFT_BIN_BOUNDS = {"below_20k": (0.0, 20_000.0), "20k_50k": (20_000.0, 50_000.0),
                   "50k_100k": (50_000.0, 100_000.0), "100k_plus": (100_000.0, 100_000.0)}
"""Bornes des tranches de montant de l'Insee ; la tranche ouverte est prise à sa
borne basse, faute de moyenne publiée (borne basse des donations)."""


@lru_cache(maxsize=4)
def _gifts(path: Path) -> pd.DataFrame:
    return pd.read_csv(path).set_index("group")


def _gift_rows(csp: str, path: Path) -> pd.DataFrame:
    if csp not in RETIREE_GIFT_GROUPS:
        raise ValueError(f"CSP de retraité {csp!r} : choisissez parmi "
                         f"{sorted(RETIREE_GIFT_GROUPS)}.")
    return _gifts(path).loc[list(RETIREE_GIFT_GROUPS[csp])]


def retiree_household_share(csp: str, *, path: Path = GIFT_FILE) -> float:
    """Part (%) des ménages de la CSP de retraité dans l'ensemble (Insee, HVP 2023-2024)."""
    return float(_gift_rows(csp, path)["household_share"].sum())


OWNERSHIP_FILE = ap.DATA_DIR / "proprietaires_type_menage_2021.csv"

# Type de foyer retraité (MEN5) -> type de ménage de la fiche RPM 2024 2.8.
RETIREE_OWNERSHIP_TYPE = {
    "Homme vivant seul": "personne_seule",
    "Femme vivant seule": "personne_seule",
    "Plusieurs personnes ne comprenant aucune famille": "autre_menage",
    "Famille principale composée d'un couple dont aucun des deux membres n'est un 'actif "
    "ayant un emploi'": "couple_sans_enfant",
}
"""Les couples retraités tirés n'ont pas d'enfant au foyer (agent_retiree)."""


def retiree_ownership_type(sexes: Sequence[str]) -> str:
    """
    Type de ménage (fiche RPM 2024 2.8) d'un foyer retraité tiré, d'après le
    sexe de ses adultes (:attr:`agent_retiree.RetireeDraw.sexes`) : deux adultes,
    couple sans enfant ; un adulte de sexe inconnu, ménage de plusieurs
    personnes sans famille ; sinon, personne seule.
    """
    if len(sexes) == 2:
        return "couple_sans_enfant"
    if len(sexes) == 1:
        return "autre_menage" if sexes[0] == "?" else "personne_seule"
    raise ValueError(f"{len(sexes)} adulte(s) : un foyer retraité en compte un ou deux.")


@lru_cache(maxsize=4)
def _retiree_type_mix(data_dir: Path) -> pd.Series:
    """Part de chaque type de ménage parmi les foyers retraités tirés (MEN5, 65 ans ou plus)."""
    men5 = pd.read_csv(data_dir / "menages_type_age_2023.csv").set_index("household_type")
    counts = men5.loc[list(RETIREE_OWNERSHIP_TYPE), ["65 à 79 ans", "80 ans ou plus"]].sum(
        axis=1)
    mix = counts.groupby(pd.Series(RETIREE_OWNERSHIP_TYPE)).sum().astype(float)
    return mix / mix.sum()


def household_type_wealth_factor(csp: str, household_type: str, *,
                                 ownership_path: Path = OWNERSHIP_FILE,
                                 composition_path: Path = COMPOSITION_FILE,
                                 data_dir: Path = ap.DATA_DIR) -> float:
    """
    Multiplicateur du patrimoine tiré d'un foyer retraité de la CSP ``csp``
    selon son type de ménage (voir ``KNOWN_GAPS``).

    La loi de patrimoine par CSP mélange personnes seules et couples. Faute de
    montant publié par type de ménage, la part immobilière ``i`` du patrimoine
    brut de la CSP suit le taux de propriétaires ``o`` du type, rapporté au taux
    moyen ``ō`` des foyers retraités tirés : ``1 + i · (o / ō − 1)``. La moyenne
    des multiplicateurs sur ces foyers vaut 1.

    Raises:
        KeyError: CSP ou type de ménage absent des tableaux.
    """
    rates = pd.read_csv(ownership_path).set_index("household_type")["owner_rate"]
    if household_type not in rates.index:
        raise KeyError(f"Type de ménage {household_type!r} absent de {ownership_path.name} : "
                       f"types couverts {sorted(rates.index)}.")
    composition = _composition(composition_path)
    if csp not in composition.index:
        raise KeyError(f"CSP {csp!r} absente de {composition_path.name} : CSP couvertes "
                       f"{sorted(composition.index)}.")
    real_estate = float(composition.loc[csp, ["main_residence", "other_real_estate"]].sum()) / 100
    mix = _retiree_type_mix(data_dir)
    mean_rate = float((rates.reindex(mix.index) * mix).sum())
    return 1.0 + real_estate * (float(rates[household_type]) / mean_rate - 1.0)


def gift_probability(csp: str, *, path: Path = GIFT_FILE) -> float:
    """
    Part des ménages de la CSP de retraité qui ont déjà versé une donation
    (Insee, HVP 2023-2024), moyenne des groupes Insee pondérée par leur poids
    dans l'ensemble des ménages.
    """
    rows = _gift_rows(csp, path)
    weights = rows["household_share"]
    return float((rows["share_gave"] * weights).sum() / weights.sum() / 100)


def gift_amount_distribution(csp: str, *, path: Path = GIFT_FILE) -> pd.Series:
    """
    Répartition des donations aux enfants par tranche de montant (Insee, HVP
    2023-2024), groupes Insee pondérés par leur part des ménages donateurs.
    """
    rows = _gift_rows(csp, path)
    bins = list(GIFT_BIN_BOUNDS)
    mixed = rows[bins].mul(rows["donor_share"], axis=0).sum() / rows["donor_share"].sum()
    return mixed / mixed.sum()


def draw_gift(csp: str, rng: np.random.Generator, *, path: Path = GIFT_FILE) -> float:
    """
    Montant donné à chaque enfant par le foyer, 0 s'il ne donne pas : une
    donation avec la probabilité :func:`gift_probability`, montant tiré
    uniformément dans une tranche de :func:`gift_amount_distribution`.
    """
    if rng.random() >= gift_probability(csp, path=path):
        return 0.0
    dist = gift_amount_distribution(csp, path=path)
    low, high = GIFT_BIN_BOUNDS[str(rng.choice(dist.index.to_numpy(), p=dist.to_numpy()))]
    return float(rng.uniform(low, high))


CARE_HOME_DIR = Path(__file__).resolve().parents[2] / "market_data" / "drees"


@dataclass(frozen=True)
class CareHome:
    """Fin de vie en établissement (DREES, 2019)."""

    share_of_deaths: float
    """Part des décès précédés d'un séjour en établissement."""
    stay_years: float
    """Durée moyenne du séjour, déduite en régime permanent."""
    bands: pd.DataFrame
    """Reste à charge mensuel moyen par tranche de ressources mensuelles."""


@lru_cache(maxsize=4)
def load_care_home(data_dir: Path = CARE_HOME_DIR) -> CareHome:
    """
    Lire les données DREES de fin de vie en Ehpad (voir market_data/drees/README.md).

    La durée de séjour n'est pas publiée : elle vaut résidents permanents /
    sorties définitives, les décès étant une part connue des sorties.
    """
    facts = pd.read_csv(data_dir / "ehpad_fin_de_vie_2019.csv").set_index("indicator")[
        "value"]
    exits = facts["permanent_resident_deaths"] / facts["deaths_share_of_final_exits"]
    bands = pd.read_csv(data_dir / "ehpad_reste_a_charge_2019.csv")
    return CareHome(share_of_deaths=float(facts["share_of_all_deaths"]),
                    stay_years=float(facts["permanent_residents"] / exits), bands=bands)


def care_home_shortfall(monthly_resources: float, care_home: CareHome | None = None) -> float:
    """
    Ce que le patrimoine paie chaque année en établissement : reste à charge
    avant aide sociale de la tranche de ressources, moins les ressources.

    Raises:
        ValueError: ressources négatives.
    """
    if monthly_resources < 0:
        raise ValueError(f"Ressources mensuelles {monthly_resources} : donnez un montant "
                         "positif ou nul (la pension du résident).")
    bands = (care_home or load_care_home()).bands
    row = int(np.searchsorted(bands["resources_low"].to_numpy(), monthly_resources,
                              side="right")) - 1
    out_of_pocket = float(bands["out_of_pocket_before_ash"].iloc[row])
    return 12 * max(out_of_pocket - monthly_resources, 0.0)


def with_care_home(wealth: Sequence[float], death_year: int, annual_shortfall: float,
                   stay_years: float) -> np.ndarray:
    """
    Trajectoire de patrimoine amputée d'un séjour en établissement de
    ``stay_years`` ans qui finit au début de l'année ``death_year`` (convention
    de la succession), au rythme de ``annual_shortfall`` par an. Les années
    suivantes gardent la perte.
    """
    path = np.asarray(wealth, dtype=float).copy()
    years = np.arange(len(path))
    time_in = np.clip(years - (death_year - stay_years), 0.0, stay_years)
    return np.asarray(path - annual_shortfall * time_in)


def _transfer(year: int, deceased_age: int, estate: float, life_insurance: float,
              children: int, rules: InheritanceRules, premiums: str,
              gifts: tuple[float, int] = (0.0, 0)) -> EstateTransfer:
    estate, life_insurance = max(estate, 0.0), max(life_insurance, 0.0)
    prior = gifts[0] if year < gifts[1] else 0.0
    before = life_insurance if premiums == "before_limit" else 0.0
    after = life_insurance if premiums == "after_limit" else 0.0
    return EstateTransfer(
        year=year, deceased_age=deceased_age, estate=estate, life_insurance=life_insurance,
        inheritance=inheritance_by_child(estate=estate, children=children, rules=rules,
                                         life_insurance_before_limit=before,
                                         life_insurance_after_limit_premiums=after,
                                         prior_gifts=prior))


def estate_transfers(wealth: Sequence[float], ages_at_death: Sequence[int], age: int, *,
                     children: int, rules: InheritanceRules, life_insurance_share: float,
                     life_insurance_premiums: str,
                     first_death_rule: str | None = None, prior_gifts: float = 0.0,
                     prior_gifts_until: int = 0) -> list[EstateTransfer]:
    """
    Successions ouvertes aux décès des adultes du foyer.

    Args:
        wealth: patrimoine net du foyer au début de chaque année, de l'année 0
            (âge ``age``) jusqu'au dernier décès au moins.
        ages_at_death: âge au décès de chaque adulte (:func:`death_ages`).
        age: âge des adultes l'année 0.
        children: enfants héritiers, à parts égales.
        rules: règles validées du régime (:func:`estate_tax.load_inheritance_rules`).
        life_insurance_share: part du patrimoine en assurance-vie
            (:func:`life_insurance_share`), répartie à parts égales entre les
            contrats des conjoints, enfants bénéficiaires.
        life_insurance_premiums: ``"before_limit"`` ou ``"after_limit"`` (voir
            :data:`LIFE_INSURANCE_PREMIUMS`).
        first_death_rule: pour un couple, ``"spouse_takes_all"`` ou
            ``"half_to_children"`` (voir le module) ; ignoré pour une personne seule.
        prior_gifts: par enfant, montant rappelé (``estate_tax.GiftTax.recalled``)
            de la donation de chaque parent défunt (:func:`draw_gift`).
        prior_gifts_until: les successions ouvertes avant cette année (comptée
            depuis l'année 0) rappellent ``prior_gifts`` ; 0 : aucun rappel.

    Raises:
        ValueError: règle absente ou inconnue pour un couple, trajectoire trop
            courte, plus de deux adultes.
        NotImplementedError: ``spouse_takes_all`` avec un régime où le conjoint
            n'est pas exonéré.
    """
    if children < 1:
        raise NotImplementedError(
            "Foyer sans enfant : la succession part hors ligne directe, non calculée ici. "
            "Écartez ce foyer, ou calculez-la avec inheritance.other_heirs (frères et sœurs, "
            "neveux) en donnant le nombre d'héritiers."
        )
    if not 1 <= len(ages_at_death) <= 2:
        raise ValueError(f"{len(ages_at_death)} adulte(s) : un foyer en compte un ou deux.")
    if life_insurance_premiums not in LIFE_INSURANCE_PREMIUMS:
        raise ValueError(f"Versements d'assurance-vie {life_insurance_premiums!r} : choisissez "
                         f"parmi {LIFE_INSURANCE_PREMIUMS}.")
    if not 0.0 <= life_insurance_share <= 1.0:
        raise ValueError(f"Part d'assurance-vie {life_insurance_share} : donnez une part "
                         "entre 0 et 1.")
    if prior_gifts < 0:
        raise ValueError(f"Donation rappelée négative ({prior_gifts}) : donnez un montant "
                         "positif ou nul.")
    share, prem = life_insurance_share, life_insurance_premiums
    gifts = (prior_gifts, prior_gifts_until)
    deaths = sorted(ages_at_death)
    last_year = deaths[-1] - age
    if min(deaths) < age:
        raise ValueError(f"Décès à {min(deaths)} ans avant l'âge actuel {age} ans.")
    if len(wealth) <= last_year:
        raise ValueError(
            f"Trajectoire de patrimoine de {len(wealth)} années, il en faut {last_year + 1} "
            f"(dernier décès à {deaths[-1]} ans) : prolongez la projection jusqu'à "
            f"{LAST_AGE} ans."
        )
    if len(deaths) == 1:
        w = wealth[last_year]
        return [_transfer(last_year, deaths[0], (1 - share) * w, share * w, children, rules,
                          prem, gifts)]

    if first_death_rule not in FIRST_DEATH_RULES:
        raise ValueError(
            f"Règle du premier décès {first_death_rule!r} : pour un couple, choisissez "
            f"parmi {FIRST_DEATH_RULES} (régime matrimonial et option du survivant, T16)."
        )
    first_year = deaths[0] - age
    if first_death_rule == "spouse_takes_all":
        if not rules.spouse_exempt:
            raise NotImplementedError(
                f"Le régime {rules.regime_id} n'exonère pas le conjoint survivant : les "
                "droits du conjoint ne sont pas modélisés. Utilisez « half_to_children »."
            )
        # Premier décès : le contrat du défunt va aux enfants, le reste au conjoint.
        w1, w2 = wealth[first_year], wealth[last_year]
        first = ([_transfer(first_year, deaths[0], 0.0, 0.5 * share * w1, children, rules,
                            prem, gifts)] if share > 0 else [])
        return [*first, _transfer(last_year, deaths[1], (1 - share) * w2, 0.5 * share * w2,
                                  children, rules, prem, gifts)]
    w1, w2 = wealth[first_year], wealth[last_year]
    return [
        _transfer(first_year, deaths[0], 0.5 * (1 - share) * w1, 0.5 * share * w1, children,
                  rules, prem, gifts),
        _transfer(last_year, deaths[1], 0.5 * (1 - share) * w2, 0.5 * share * w2, children,
                  rules, prem, gifts),
    ]
