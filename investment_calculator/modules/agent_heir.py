"""
Patrimoine d'un enfant après l'héritage de ses parents : seconde étape de
l'enchaînement des générations, après :mod:`agent_bequest`.

Pour chaque enfant d'un foyer retraité simulé, l'appelant connaît sa CSP
(:func:`heir_mobility.draw_heir`), son année de naissance et l'âge qu'il a à
la dernière succession de ses parents (:func:`agent_bequest.heir_age`). Ce
module :

1. choisit la loi de patrimoine qui s'applique à l'enfant à cet âge : celle
   de sa CSP de retraité s'il a dépassé l'âge légal de départ de sa
   génération, celle de sa CSP d'actif sinon (:func:`heir_wealth_csp`) ;
2. ajoute à un patrimoine tiré dans cette loi ce qu'il a reçu net de droits
   (donation et successions, :func:`received_per_child`).

Le patrimoine tiré vient de l'enquête Patrimoine 2021, qui mêle des ménages
ayant déjà hérité (40 %) et d'autres. L'enfant simulé n'a pas encore reçu
l'héritage qu'on lui ajoute : sans correction, une partie est comptée deux
fois. Choix de seb du 2026-12-23 : les deux bornes, sans valeur par défaut
(:data:`WEALTH_CORRECTIONS`) :

- ``"non_heirs"`` : le patrimoine tiré est multiplié par le rapport entre le
  patrimoine moyen des ménages qui n'ont pas hérité et celui de l'ensemble
  (:func:`non_heir_wealth_ratio`, environ 0,74), puis l'héritage s'ajoute ;
- ``"none"`` : l'héritage s'ajoute au patrimoine tiré tel quel.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import date
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from investment_calculator.modules import agent_profiles as ap
from investment_calculator.modules.agent_bequest import EstateTransfer
from investment_calculator.modules.agent_retiree import FORMER_CSP
from investment_calculator.modules.estate_tax import GiftTax
from investment_calculator.modules.retirement import RetirementRules

logger = logging.getLogger(__name__)

__all__ = ["KNOWN_GAPS", "NON_HEIR_FILE", "RETIREE_CSP", "WEALTH_CORRECTIONS",
           "draw_heir_wealth", "heir_wealth", "heir_wealth_csp", "non_heir_wealth_ratio",
           "received_per_child"]

NON_HEIR_FILE = ap.DATA_DIR / "patrimoine_heritiers_2021.csv"

WEALTH_CORRECTIONS = ("non_heirs", "none")
"""Double compte de l'héritage dans le patrimoine tiré : retiré en moyenne, ou ignoré."""

RETIREE_CSP = {active: retiree for retiree, actives in FORMER_CSP.items()
               for active in actives}
"""CSP d'actif -> CSP de retraité de la loi de patrimoine (inverse de agent_retiree.FORMER_CSP)."""

KNOWN_GAPS = [
    "Patrimoine de l'enfant avant héritage : tiré dans la loi de sa CSP (Patrimoine 2021), "
    "sans lien avec l'âge au-delà du passage actif/retraité, ni avec le patrimoine ou la "
    "CSP des parents ; en euros de début 2021, ajouté aux montants hérités en euros "
    "constants sans actualisation ni croissance entre 2021 et l'année de la succession.",
    "Passage à la loi des retraités : à l'âge légal de la génération de l'enfant, né le "
    "1er juillet de son année de naissance (âge moyen des mères, sans dispersion), même "
    "s'il travaille encore ou est parti plus tôt.",
    "Double compte, borne « non_heirs » : un seul rapport pour tous (patrimoine brut moyen "
    "des ménages n'ayant pas hérité / ensemble, Insee 2021, part de 40 % arrondie), appliqué "
    "au patrimoine net de chaque ménage quelle que soit sa CSP ou son âge ; or les ménages "
    "âgés ont plus souvent hérité, et le rapport ne retire qu'une moyenne. Borne « none » : "
    "rien n'est retiré.",
    "Héritage reçu : donation de l'année 0 et successions des deux parents, nettes de "
    "droits, sans placement entre la donation et la dernière succession ; ni héritage "
    "d'autres parents (grands-parents, oncles), ni partage avec un conjoint de l'enfant.",
]


@lru_cache(maxsize=4)
def _non_heir_table(path: Path) -> pd.Series:
    return pd.read_csv(path).set_index("measure")["value"].astype(float)


def non_heir_wealth_ratio(*, path: Path = NON_HEIR_FILE) -> float:
    """
    Patrimoine brut moyen des ménages qui n'ont jamais hérité, rapporté à celui
    de l'ensemble des ménages (Insee, début 2021).

    Déduit des trois chiffres publiés : part ``s`` des ménages ayant hérité,
    moyenne ``H`` de ces ménages et moyenne ``M`` de l'ensemble, d'où la
    moyenne des autres (M − s·H) / (1 − s).
    """
    t = _non_heir_table(path)
    share = t["share_households_inherited"] / 100
    heirs, everyone = t["mean_gross_wealth_inherited"], t["mean_gross_wealth_all"]
    ratio = float((everyone - share * heirs) / ((1 - share) * everyone))
    if not 0 < ratio <= 1:
        raise ValueError(f"Rapport non-héritiers / ensemble {ratio:.3f} hors de ]0, 1] : "
                         f"vérifiez les valeurs de {path.name}.")
    return ratio


def heir_wealth_csp(heir_csp: str, birth_year: float, age: float,
                    retirement: RetirementRules) -> str:
    """
    CSP de la loi de patrimoine d'un enfant de CSP active ``heir_csp``, âgé de
    ``age`` ans, né en ``birth_year`` (année éventuellement fractionnaire, prise
    au 1er juillet de son année entière).

    Raises:
        KeyError: CSP sans CSP de retraité correspondante.
    """
    if heir_csp not in RETIREE_CSP:
        raise KeyError(f"CSP d'enfant {heir_csp!r} : choisissez parmi {sorted(RETIREE_CSP)}.")
    legal = retirement.legal_age(date(int(birth_year), 7, 1))
    return RETIREE_CSP[heir_csp] if age >= legal else heir_csp


def received_per_child(transfers: Sequence[EstateTransfer], gifts: Sequence[GiftTax] = ()
                       ) -> float:
    """
    Ce qu'un enfant reçoit net de droits : sa part nette de chaque succession
    (succession et assurance-vie) et les donations ``gifts`` (une par parent
    donateur, :func:`estate_tax.gift_tax`).
    """
    return (sum(t.inheritance.per_child.net for t in transfers)
            + sum(g.net for g in gifts))


def heir_wealth(drawn: float, received: float, correction: str, *,
                ratio: float | None = None) -> float:
    """
    Patrimoine de l'enfant après héritage : ``drawn`` (patrimoine tiré dans la
    loi de sa CSP), corrigé selon ``correction`` (:data:`WEALTH_CORRECTIONS`),
    plus ``received``.

    Args:
        ratio: rapport de la borne ``"non_heirs"`` ; par défaut
            :func:`non_heir_wealth_ratio`.

    Raises:
        ValueError: correction inconnue, ou montant reçu négatif.
    """
    if correction not in WEALTH_CORRECTIONS:
        raise ValueError(f"Correction {correction!r} : choisissez parmi {WEALTH_CORRECTIONS} "
                         "(les deux bornes du double compte, choix de seb du 2026-12-23).")
    if received < 0:
        raise ValueError(f"Héritage reçu négatif ({received}) : donnez un montant net positif "
                         "ou nul.")
    if correction == "none":
        return drawn + received
    factor = non_heir_wealth_ratio() if ratio is None else ratio
    return factor * drawn + received


def draw_heir_wealth(heir_csp: str, birth_year: float, age: float,
                     retirement: RetirementRules, rng: np.random.Generator,
                     data: ap.AgentData | None = None) -> tuple[str, float]:
    """CSP de la loi retenue (:func:`heir_wealth_csp`) et patrimoine net tiré dans celle-ci."""
    csp = heir_wealth_csp(heir_csp, birth_year, age, retirement)
    wealth = float(ap.sample_wealth(csp, 1, rng, data=data)[0])
    logger.debug("Enfant %s de %.0f ans : loi %s, patrimoine tiré %.0f €", heir_csp, age, csp,
                 wealth)
    return csp, wealth
