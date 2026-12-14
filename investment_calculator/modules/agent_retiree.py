"""
Foyer retraité représentatif, simulé comme un ancien actif de sa CSP.

Aucun tableau public chargé ne donne le revenu des retraités par ancienne CSP
(choix de seb, 2026-12-10 : simuler plutôt que lire). Un tirage donne :

1. l'ancienne CSP active, parmi celles que regroupe la CSP de retraité
   (nomenclature du patrimoine), au prorata des ménages actifs du recensement
   2023 (MEN1) ;
2. l'âge et le type de foyer (seul ou couple sans actif occupé), d'après le
   recensement 2023 (MEN5), 65 ans ou plus ;
3. le dernier revenu d'activité : niveau de vie actuel de l'ancienne CSP
   (ERFS 2024) × unités de consommation d'un foyer sans enfant, ramené en
   revenu imposable puis à l'année du départ par l'évolution annuelle du
   revenu fournie par l'appelant ;
4. la pension : taux de remplacement médian DREES (ER926) de la tranche de ce
   salaire, fixe en euros constants depuis le départ ;
5. le revenu disponible (pensions moins impôt sur le revenu), l'épargne au
   taux 2022 des retraités (Insee Focus n° 338), le patrimoine et la
   détention de la CSP de retraité (enquête Patrimoine 2021).

Les contrôles contre l'Insee Première n° 1792 et la fiche 1.15 de « Revenus et
patrimoine des ménages » 2021 sont dans ``examples/check_retirees.py``.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from investment_calculator.modules import agent_household as ah
from investment_calculator.modules import agent_profiles as ap
from investment_calculator.modules.consumption_units import ConsumptionScale
from investment_calculator.modules.household_budget import Earner
from investment_calculator.modules.household_tax import household_shares, income_tax_by_year
from investment_calculator.modules.retirement import (
    RetirementRules,
    median_replacement_rate,
    price_ratio,
)
from investment_calculator.tax_regime import TaxRegime

logger = logging.getLogger(__name__)

__all__ = ["FORMER_CSP", "KNOWN_GAPS", "RetireeDraw", "capital_income_yield", "draw_retiree",
           "draw_retiree_detailed"]

LITERATURE_DIR = Path(__file__).resolve().parents[2] / "market_data" / "literature"

KNOWN_GAPS = [
    "Ancienne CSP : répartie au prorata des ménages actifs d'aujourd'hui (MEN1 2023), pas "
    "de ceux des générations parties à la retraite.",
    "Âge et foyer : retraités de 65 ans ou plus seulement (les 62-64 ans sont mêlés aux "
    "actifs dans MEN5) ; foyers « seul » et « couple sans actif occupé » ; uniforme de 65 "
    "à 79 ans, puis selon les survivants de la table 2023-2025 jusqu'à 104 ans.",
    "Couple : les deux conjoints ont eu une carrière dans l'ancienne CSP, et le dernier "
    "revenu du foyer est partagé à parts égales.",
    "Dernier revenu : niveau de vie actuel des actifs de l'ancienne CSP, ramené à l'année "
    "du départ par l'évolution fournie ; départ à l'âge légal arrondi à l'année supérieure.",
    "Pension : taux médian DREES de la génération 1946 (voir retirement.KNOWN_GAPS), "
    "constante en euros constants depuis le départ (revalorisation sur les prix) ; "
    "retraités indépendants traités avec les taux des salariés.",
    "Impôt sur les pensions : abattement de 10 % des pensions non appliqué.",
    "Revenus du patrimoine : rendement courant moyen des ménages retraités en 2018 (COR, "
    "déc. 2021, d'après l'Insee) appliqué au patrimoine net tiré, le même pour tous ; "
    "comptés avant impôts et prélèvements sociaux. Ils servent au niveau de vie, pas au "
    "budget : FinancYou projette lui-même le rendement du patrimoine.",
]

# CSP de retraité (nomenclature du patrimoine) -> anciennes CSP actives.
FORMER_CSP = {
    "retraite_cadre": ("cadre", "profession_liberale"),
    "retraite_independant": ("agriculteur", "artisan_commercant"),
    "retraite_autre_salarie": ("profession_intermediaire", "employe", "ouvrier"),
}

RETIREE_AGE_BANDS = {"65 à 79 ans": (65, 79), "80 ans ou plus": (80, 104)}

# Type MEN5 -> (type, adultes, sexe de chaque ancien actif ; « ? » inconnu).
RETIREE_TYPES = {
    "Homme vivant seul": ("seul", 1, ("M",)),
    "Femme vivant seule": ("seul", 1, ("F",)),
    "Plusieurs personnes ne comprenant aucune famille": ("seul", 1, ("?",)),
    "Famille principale composée d'un couple dont aucun des deux membres n'est un 'actif "
    "ayant un emploi'": ("couple", 2, ("M", "F")),
}


def _age_over_80(rng: np.random.Generator, data: ap.AgentData) -> int:
    """Âge de 80 ans ou plus, pondéré par les survivants de la table de mortalité."""
    m = data.mortality
    old = m[m["age"] >= 80]
    weights = old["survivors_all"].to_numpy(dtype=float)
    return int(rng.choice(old["age"].to_numpy(), p=weights / weights.sum()))


def _rate(monthly_2012: float, sex: str) -> float:
    if sex == "?":
        return 0.5 * (median_replacement_rate(monthly_2012, "F")
                      + median_replacement_rate(monthly_2012, "M"))
    return median_replacement_rate(monthly_2012, sex)


@dataclass(frozen=True)
class RetireeDraw:
    """Un retraité tiré, avec ce qui sert à le contrôler."""

    household: ah.AgentHousehold
    former_csp: str
    years_retired: int
    last_active_disposable: float  # revenu disponible l'année du départ, euros constants
    capital_income: float  # revenus du patrimoine courants, hors budget
    sexes: tuple[str, ...] = ()  # sexe de chaque adulte, « ? » si inconnu

    @property
    def living_standard(self) -> float:
        """Niveau de vie au sens de l'Insee : pensions nettes d'IR et revenus du patrimoine."""
        h = self.household
        return (h.disposable_income + self.capital_income) / h.consumption_units


def capital_income_yield(literature_dir: Path = LITERATURE_DIR) -> float:
    """Revenus du patrimoine / patrimoine net des ménages retraités, 2018 (COR 2021)."""
    df = pd.read_csv(literature_dir / "cor_2021_patrimoine_retraites.csv").set_index("group")
    return float(df.loc["retraites", "capital_income"] / df.loc["retraites",
                                                                 "net_wealth_excl_other"])


def draw_retiree(csp: str, rng: np.random.Generator, regime: TaxRegime,
                 scale: ConsumptionScale, *, retirement: RetirementRules,
                 reference_year: int, income_growth: float,
                 data_dir: Path = ap.DATA_DIR) -> ah.AgentHousehold:
    """Le foyer de :func:`draw_retiree_detailed`, seul."""
    return draw_retiree_detailed(csp, rng, regime, scale, retirement=retirement,
                                 reference_year=reference_year, income_growth=income_growth,
                                 data_dir=data_dir).household


def draw_retiree_detailed(csp: str, rng: np.random.Generator, regime: TaxRegime,
                          scale: ConsumptionScale, *, retirement: RetirementRules,
                          reference_year: int, income_growth: float,
                          data_dir: Path = ap.DATA_DIR) -> RetireeDraw:
    """
    Tire un foyer retraité de la CSP ``csp`` (``retraite_cadre``,
    ``retraite_independant`` ou ``retraite_autre_salarie``).

    Args:
        retirement: âge légal par date de naissance, qui date le départ.
        reference_year: année de la simulation, pour dater la naissance.
        income_growth: évolution annuelle réelle du revenu d'activité,
            hypothèse de l'appelant : elle ramène le revenu des actifs
            d'aujourd'hui à l'année du départ.

    Returns:
        Le tirage ; son foyer est un :class:`agent_household.AgentHousehold` dont chaque adulte est
        retraité dès l'année 0 (``retirement_year=0``), le revenu imposable
        étant son dernier revenu d'activité ; ``disposable_income`` est le
        total des pensions moins l'impôt sur le revenu.
    """
    if csp not in FORMER_CSP:
        raise KeyError(f"CSP de retraité inconnue « {csp} » : choisissez parmi "
                       f"{sorted(FORMER_CSP)}.")
    if not math.isfinite(income_growth) or income_growth <= -1:
        raise ValueError(f"Évolution du revenu {income_growth} : donnez un taux > −100 %.")
    data = ap.load_agent_data(data_dir)
    men1, men5, savings = ah._census(data_dir)

    # 1. Ancienne CSP.
    former = FORMER_CSP[csp]
    counts = np.array([men1.loc[men1["csp"] == c, "Ensemble"].sum() for c in former],
                      dtype=float)
    former_csp = str(rng.choice(former, p=counts / counts.sum()))

    # 2. Âge et type de foyer.
    bands = list(RETIREE_AGE_BANDS)
    table = men5.loc[list(RETIREE_TYPES), bands].to_numpy(dtype=float)
    cell = rng.choice(table.size, p=(table / table.sum()).ravel())
    kind, adults, sexes = RETIREE_TYPES[list(RETIREE_TYPES)[cell // len(bands)]]
    band = bands[cell % len(bands)]
    if band == "80 ans ou plus":
        age = _age_over_80(rng, data)
    else:
        low, high = RETIREE_AGE_BANDS[band]
        age = int(rng.integers(low, high + 1))

    # 3. Dernier revenu d'activité, ramené à l'année du départ.
    units = scale.first_adult + (scale.other_person_from_threshold if adults == 2 else 0.0)
    disposable_active = float(ap.sample_living_standard(former_csp, 1, rng, data)[0]) * units
    taxable_now = ah.taxable_from_disposable(regime, disposable_active, adults=adults,
                                             dependents=0)
    legal = retirement.legal_age(date(reference_year - age, 7, 1))
    years_retired = max(0, age - math.ceil(legal))
    final_salary = taxable_now / len(sexes) / (1 + income_growth) ** years_retired

    # 4. Pension de chaque ancien actif.
    monthly_2012 = final_salary / 12 / price_ratio(2012, ah.INCOME_EURO_YEAR)
    earners = tuple(Earner(taxable_income=final_salary, annual_growth=0.0, retirement_year=0,
                           replacement_rate=_rate(monthly_2012, sex)) for sex in sexes)
    pensions = sum(e.taxable_income * (e.replacement_rate or 0.0) for e in earners)

    # 5. Revenu disponible, épargne, patrimoine.
    shares = household_shares(regime, adults=adults, dependents=0)
    disposable = pensions - float(income_tax_by_year(regime, [pensions], [shares])[0])
    rates = savings[savings["dimension"] == "Catégorie socioprofessionnelle"]
    rate = float(rates.set_index("group").loc["Retraités", "net_saving_rate"]) / 100
    holdings = ap.sample_holdings(csp, 1, rng, data).iloc[0].astype(bool).to_dict()
    logger.debug("Retraité %s (ancien %s), %d ans, départ il y a %d ans", csp, former_csp,
                 age, years_retired)
    household = ah.AgentHousehold(
        csp=csp, age=age, household_type=kind, adults=adults, child_ages=(),
        consumption_units=units, disposable_income=disposable, earners=earners,
        current_savings=rate * disposable,
        net_wealth=float(ap.sample_wealth(csp, 1, rng, data=data)[0]), holdings=holdings,
    )
    return RetireeDraw(household=household, former_csp=former_csp,
                       capital_income=capital_income_yield() * max(household.net_wealth, 0.0),
                       years_retired=years_retired, sexes=tuple(sexes),
                       last_active_disposable=disposable_active
                       / (1 + income_growth) ** years_retired)
