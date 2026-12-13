"""
Taux social dérogatoire (``social_contributions.investment_income.reduced_rate``).

Prépare le relèvement des prélèvements sociaux de la LFSS 2026 (18,6 % de droit
commun, 17,2 % maintenu pour l'assurance-vie, les revenus fonciers et les
plus-values immobilières) : le moteur doit pouvoir porter deux taux sociaux. Les
taux 0,20 et 0,10 ci-dessous sont fictifs, choisis pour être distincts de tout
taux réel ; ils ne décrivent aucun régime.
"""

from __future__ import annotations

import copy
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from investment_calculator.modules.estate_tax import load_death_social_contributions
from investment_calculator.modules.household_tax import rental_social_tax
from investment_calculator.tax_regime import (
    TaxRegime,
    TaxRegimeError,
    _validate,
    _validate_semantics,
    load_regime,
)

STANDARD = 0.20
REDUCED = 0.10


@pytest.fixture(scope="module")
def fr() -> TaxRegime:
    return load_regime("FR")


def _two_rates(regime: TaxRegime) -> TaxRegime:
    """Copie du régime avec un taux de droit commun et un taux dérogatoire fictifs."""
    document = copy.deepcopy(regime.document)
    social = document["social_contributions"]["investment_income"]
    social["rate"] = STANDARD
    social["reduced_rate"] = {"rate": REDUCED, "applies_to": ["rental_income"],
                              "reference": "taux fictif de test"}
    for wrapper in document["wrappers"]:
        if wrapper["id"] in ("assurance_vie", "immobilier_direct"):
            for rule in wrapper["withdrawal_rules"]:
                rule["social_rate"] = "reduced"
    document["inheritance"]["social_contributions_at_death"]["validation"]["validated_by"] = "test"
    _validate(document, Path("test"))
    _validate_semantics(document, Path("test"))
    return replace(regime, document=document)


# -- Sans taux dérogatoire : rien ne change ---------------------------------- #

def test_sans_taux_derogatoire_le_droit_commun_s_applique_partout(fr: TaxRegime) -> None:
    assert "reduced_rate" not in fr.document["social_contributions"]["investment_income"]
    assert fr.reduced_social_rate == fr.social_rate
    assert fr.social_rate_for("rental_income") == fr.social_rate
    assert fr.resolve_social_rate({"social_rate": "reduced"}) == fr.social_rate
    for wrapper in ("cto", "pea", "assurance_vie", "per", "immobilier_direct"):
        assert fr.wrapper_social_rate(wrapper) == fr.social_rate
    assert fr.wrapper_social_rate("livret_a") == 0.0


def test_loyers_inchanges_sans_taux_derogatoire(fr: TaxRegime) -> None:
    np.testing.assert_allclose(rental_social_tax(fr, [1_000.0]), [1_000.0 * fr.social_rate])


# -- Avec taux dérogatoire --------------------------------------------------- #

def test_regle_reduced_prend_le_taux_derogatoire(fr: TaxRegime) -> None:
    regime = _two_rates(fr)
    assert regime.wrapper_social_rate("assurance_vie") == pytest.approx(REDUCED)
    assert regime.wrapper_social_rate("immobilier_direct") == pytest.approx(REDUCED)
    for wrapper in ("cto", "pea", "per"):
        assert regime.wrapper_social_rate(wrapper) == pytest.approx(STANDARD)


def test_revenus_hors_enveloppe_selon_applies_to(fr: TaxRegime) -> None:
    regime = _two_rates(fr)
    assert regime.social_rate_for("rental_income") == pytest.approx(REDUCED)
    assert regime.social_rate_for("dividends") == pytest.approx(STANDARD)
    np.testing.assert_allclose(rental_social_tax(regime, [1_000.0]), [1_000.0 * REDUCED])


def test_prelevements_au_deces_au_taux_de_chaque_enveloppe(fr: TaxRegime) -> None:
    social = load_death_social_contributions(_two_rates(fr))
    assert social is not None
    assert social.rates == pytest.approx({"assurance_vie": REDUCED, "pea": STANDARD})
    assert social.on_gains("pea", 150.0, 100.0) == pytest.approx(50.0 * STANDARD)
    assert social.on_gains("assurance_vie", 150.0, 100.0) == pytest.approx(50.0 * REDUCED)
    assert social.on_gains("cto", 150.0, 100.0) == 0.0


def test_taux_sociaux_divergents_dans_une_enveloppe_refuses(fr: TaxRegime) -> None:
    document = copy.deepcopy(fr.document)
    pea = next(w for w in document["wrappers"] if w["id"] == "pea")
    pea["withdrawal_rules"][0]["social_rate"] = "none"
    with pytest.raises(TaxRegimeError, match="un seul attendu"):
        replace(fr, document=document).wrapper_social_rate("pea")


def test_schema_refuse_un_taux_derogatoire_sans_applies_to(fr: TaxRegime) -> None:
    from investment_calculator.tax_regime import RegimeValidationError

    document = copy.deepcopy(fr.document)
    document["social_contributions"]["investment_income"]["reduced_rate"] = {"rate": REDUCED}
    with pytest.raises(RegimeValidationError):
        _validate(document, Path("test"))
