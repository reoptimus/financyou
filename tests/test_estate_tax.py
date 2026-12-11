"""
Droits de succession et assurance-vie au décès (ADR 0007).

Les montants attendus sont calculés à la main, tranche par tranche, à partir
du barème publié (service-public.fr F35794) et des règles de l'assurance-vie
(impots.gouv.fr) : ils ne sont pas relus du code.
"""

from __future__ import annotations

import copy
from dataclasses import replace

import pytest

from investment_calculator.modules.estate_tax import (
    inheritance_by_child,
    load_inheritance_rules,
)
from investment_calculator.tax_regime import load_regime


@pytest.fixture
def rules():
    return load_inheritance_rules()


def test_regles_validees_par_une_personne() -> None:
    """Valeurs relues et validées par SebG le 2026-12-10."""
    assert load_inheritance_rules().validated_by == "SebG"


def test_regles_non_validees_refusees() -> None:
    regime = load_regime("FR")
    document = copy.deepcopy(regime.document)
    document["inheritance"]["validation"]["validated_by"] = None
    unvalidated = replace(regime, document=document)
    with pytest.raises(ValueError, match="validated_by"):
        load_inheritance_rules(unvalidated)
    assert load_inheritance_rules(unvalidated, allow_unvalidated=True).validated_by is None


def test_tout_hors_assurance_vie(rules) -> None:
    """600 000 € à deux enfants : 300 000 − 100 000 = 200 000 € taxés par enfant."""
    result = inheritance_by_child(estate=600_000, children=2, rules=rules)
    # 8 072 × 5 % + 4 037 × 10 % + 3 823 × 15 % + 184 068 × 20 %
    expected = 403.60 + 403.70 + 573.45 + 36_813.60
    assert result.per_child.estate_duties == pytest.approx(expected)
    assert result.per_child.life_insurance_levy == 0
    assert result.total_taxes == pytest.approx(2 * 38_194.35)
    assert result.total_net == pytest.approx(600_000 - 2 * 38_194.35)


def test_moitie_en_assurance_vie_avant_70_ans(rules) -> None:
    """150 000 € d'assurance-vie par enfant restent sous l'abattement de 152 500 €."""
    result = inheritance_by_child(estate=300_000, children=2, rules=rules,
                                  life_insurance_before_limit=300_000)
    assert result.per_child.life_insurance_levy == 0
    # 150 000 − 100 000 = 50 000 € taxés : 403,60 + 403,70 + 573,45 + 34 068 × 20 %
    assert result.per_child.estate_duties == pytest.approx(8_194.35)
    assert result.total_taxes == pytest.approx(16_388.70)
    assert result.per_child.gross == pytest.approx(300_000)


def test_prelevement_990_i_au_dela_de_700_000(rules) -> None:
    """1 000 000 € à un enfant : 847 500 € taxables, 700 000 × 20 % + 147 500 × 31,25 %."""
    result = inheritance_by_child(estate=0, children=1, rules=rules,
                                  life_insurance_before_limit=1_000_000)
    assert result.per_child.life_insurance_levy == pytest.approx(140_000 + 46_093.75)
    assert result.per_child.estate_duties == 0


def test_primes_apres_70_ans_rejoignent_la_succession(rules) -> None:
    """
    100 000 € de primes après 70 ans et 40 000 € de produits, 100 000 € de
    succession, un enfant : 69 500 € de primes au-delà de 30 500 € rejoignent
    la succession, les produits sont exonérés.
    """
    result = inheritance_by_child(estate=100_000, children=1, rules=rules,
                                  life_insurance_after_limit_premiums=100_000,
                                  life_insurance_after_limit_gains=40_000)
    # 100 000 + 69 500 − 100 000 = 69 500 € : 403,60 + 403,70 + 573,45 + 53 568 × 20 %
    assert result.per_child.estate_duties == pytest.approx(12_094.35)
    assert result.per_child.life_insurance == pytest.approx(140_000)
    assert result.per_child.life_insurance_levy == 0


def test_sous_les_abattements_aucun_droit(rules) -> None:
    result = inheritance_by_child(estate=200_000, children=2, rules=rules,
                                  life_insurance_before_limit=300_000)
    assert result.total_taxes == 0
    assert result.total_net == pytest.approx(500_000)


def test_lacunes_declarees(rules) -> None:
    result = inheritance_by_child(estate=1, children=1, rules=rules)
    assert any("donation" in gap for gap in result.known_gaps)


@pytest.mark.parametrize("kwargs, match", [
    ({"estate": 100_000, "children": 0}, "enfant"),
    ({"estate": -1, "children": 1}, "négatif"),
])
def test_saisies_refusees(rules, kwargs, match) -> None:
    with pytest.raises(ValueError, match=match):
        inheritance_by_child(rules=rules, **kwargs)
