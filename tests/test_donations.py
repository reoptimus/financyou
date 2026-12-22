"""
Donations d'un parent à un enfant : rappel fiscal et don familial d'argent.

Les montants attendus sont calculés à la main, tranche par tranche, à partir
du barème en ligne directe (5 % jusqu'à 8 072 €, 10 % jusqu'à 12 109 €,
15 % jusqu'à 15 932 €, puis 20 %) : ils ne sont pas relus du code. Les
règles des donations ont été validées par SebG le 2026-12-22.
"""

from __future__ import annotations

import copy
from dataclasses import replace

import pytest

from investment_calculator.modules.estate_tax import (
    gift_tax,
    inheritance_by_child,
    load_donation_rules,
    load_inheritance_rules,
)
from investment_calculator.tax_regime import load_regime

FIRST_THREE = 403.60 + 403.70 + 573.45  # trois premières tranches, 15 932 €


@pytest.fixture
def rules():
    return load_inheritance_rules()


@pytest.fixture
def donations():
    return load_donation_rules()


def test_donations_validees_par_une_personne() -> None:
    assert load_donation_rules().validated_by == "SebG"


def test_donations_non_validees_refusees() -> None:
    regime = load_regime("FR")
    document = copy.deepcopy(regime.document)
    document["inheritance"]["donations"]["validation"]["validated_by"] = None
    unvalidated = replace(regime, document=document)
    with pytest.raises(ValueError, match="inheritance.donations.validation.validated_by"):
        load_donation_rules(unvalidated)
    assert load_donation_rules(unvalidated, allow_unvalidated=True).validated_by is None


def test_valeurs_proposees(donations) -> None:
    assert (donations.recall_years, donations.cash_gift_allowance,
            donations.cash_gift_donor_age_below, donations.cash_gift_beneficiary_min_age,
            donations.cash_gift_renewal_years) == (15, 31_865.0, 80, 18, 15)


def test_donation_sous_l_abattement(rules, donations) -> None:
    gift = gift_tax(80_000, rules=rules, donation_rules=donations)
    assert gift.duties == 0.0 and gift.recalled == 80_000


def test_donation_au_dessus_de_l_abattement(rules, donations) -> None:
    """150 000 € : 50 000 € taxés, soit 1 380,75 + 34 068 × 20 %."""
    gift = gift_tax(150_000, rules=rules, donation_rules=donations)
    assert gift.duties == pytest.approx(FIRST_THREE + 34_068 * 0.20, abs=0.01)


def test_rappel_au_deces(rules, donations) -> None:
    """
    150 000 € donnés, puis 200 000 € hérités moins de quinze ans après : les
    200 000 € sont taxés de 50 000 à 250 000 €, tout à 20 %, soit 40 000 €.
    """
    gift = gift_tax(150_000, rules=rules, donation_rules=donations)
    result = inheritance_by_child(estate=200_000, children=1, rules=rules,
                                  prior_gifts=gift.recalled)
    assert result.per_child.estate_duties == pytest.approx(40_000, abs=0.01)
    # La donation et la succession paient ensemble ce qu'aurait payé 350 000 € hérités.
    alone = inheritance_by_child(estate=350_000, children=1, rules=rules)
    assert gift.duties + result.total_taxes == pytest.approx(alone.total_taxes, abs=0.01)


def test_sans_donation_le_calcul_ne_change_pas(rules) -> None:
    """200 000 € hérités sans donation : 100 000 € taxés, 1 380,75 + 84 068 × 20 %."""
    result = inheritance_by_child(estate=200_000, children=1, rules=rules)
    assert result.per_child.estate_duties == pytest.approx(FIRST_THREE + 84_068 * 0.20,
                                                           abs=0.01)


def test_don_familial_d_argent(rules, donations) -> None:
    """
    140 000 € d'argent : 31 865 € exonérés, 108 135 € rappelés, 8 135 € taxés
    (8 072 € à 5 %, 63 € à 10 %).
    """
    gift = gift_tax(140_000, rules=rules, donation_rules=donations, cash=True,
                    donor_age=70, beneficiary_age=40)
    assert gift.cash_gift_exempt == 31_865 and gift.recalled == 108_135
    assert gift.duties == pytest.approx(403.60 + 63 * 0.10, abs=0.01)


@pytest.mark.parametrize(("donor_age", "beneficiary_age"), [(80, 40), (70, 17)])
def test_don_familial_hors_conditions_d_age(rules, donations, donor_age,
                                            beneficiary_age) -> None:
    gift = gift_tax(140_000, rules=rules, donation_rules=donations, cash=True,
                    donor_age=donor_age, beneficiary_age=beneficiary_age)
    assert gift.cash_gift_exempt == 0.0 and gift.recalled == 140_000


def test_don_familial_deja_utilise(rules, donations) -> None:
    gift = gift_tax(20_000, rules=rules, donation_rules=donations, cash=True,
                    donor_age=70, beneficiary_age=40, prior_cash_exempt=20_000)
    assert gift.cash_gift_exempt == 11_865


def test_don_d_argent_sans_age_refuse(rules, donations) -> None:
    with pytest.raises(ValueError, match="donor_age"):
        gift_tax(10_000, rules=rules, donation_rules=donations, cash=True)


def test_montant_negatif_refuse(rules, donations) -> None:
    with pytest.raises(ValueError, match="prior_gifts"):
        gift_tax(10_000, rules=rules, donation_rules=donations, prior_gifts=-1)
