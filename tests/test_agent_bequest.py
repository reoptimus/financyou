"""
Décès d'un foyer retraité et successions de ses enfants (agent_bequest).

Montants calculés à la main avec le barème en ligne directe de fr-2026
(validé) : 200 000 € reçus par enfant, moins 100 000 € d'abattement, donnent
403,60 + 403,70 + 573,45 + (100 000 − 15 932) × 20 % = 18 194,35 € de droits.
"""

from __future__ import annotations

import numpy as np
import pytest

from investment_calculator.modules import agent_bequest as ab
from investment_calculator.modules import agent_profiles as ap
from investment_calculator.modules.estate_tax import load_inheritance_rules

DUTIES_200K = 403.60 + 403.70 + 573.45 + (100_000 - 15_932) * 0.20


@pytest.fixture
def rules():
    return load_inheritance_rules()


def test_mean_death_age_matches_table():
    """La moyenne des âges tirés redonne l'espérance de la table de la CSP."""
    q = ap.csp_survival("cadre", "F")
    age = 65
    alive = np.concatenate([[1.0], np.cumprod(1 - q[age:])])
    p_death = alive[:-1] * q[age:]
    ages = np.arange(age, len(q))
    expected = float((p_death * ages).sum() + alive[-1] * ab.LAST_AGE)
    rng = np.random.default_rng(42)
    draws = [ab.draw_death_age("cadre", "F", age, rng) for _ in range(20_000)]
    std = float(np.std(draws)) / np.sqrt(len(draws))
    assert abs(np.mean(draws) - expected) < 4 * std


def test_ouvrier_dies_before_cadre():
    rng = np.random.default_rng(42)
    cadre = np.mean([ab.draw_death_age("cadre", "M", 65, rng) for _ in range(5_000)])
    ouvrier = np.mean([ab.draw_death_age("ouvrier", "M", 65, rng) for _ in range(5_000)])
    assert ouvrier < cadre


def test_single_parent(rules):
    wealth = [400_000.0] * 30
    [t] = ab.estate_transfers(wealth, (80,), 70, children=2, rules=rules)
    assert t.year == 10 and t.deceased_age == 80
    assert t.duties == pytest.approx(2 * DUTIES_200K, abs=0.01)
    assert t.net == pytest.approx(400_000 - 2 * DUTIES_200K, abs=0.01)


def test_spouse_takes_all_one_succession(rules):
    wealth = [400_000.0] * 30
    transfers = ab.estate_transfers(wealth, (85, 78), 70, children=2, rules=rules,
                                    first_death_rule="spouse_takes_all")
    assert [(t.year, t.deceased_age) for t in transfers] == [(15, 85)]
    assert transfers[0].duties == pytest.approx(2 * DUTIES_200K, abs=0.01)


def test_half_to_children_uses_both_allowances(rules):
    wealth = [400_000.0] * 30
    transfers = ab.estate_transfers(wealth, (78, 85), 70, children=2, rules=rules,
                                    first_death_rule="half_to_children")
    assert [(t.year, t.estate) for t in transfers] == [(8, 200_000.0), (15, 200_000.0)]
    assert sum(t.duties for t in transfers) == 0.0


def test_negative_wealth_transmits_nothing(rules):
    [t] = ab.estate_transfers([-50_000.0] * 5, (72,), 70, children=1, rules=rules)
    assert t.estate == 0.0 and t.duties == 0.0


def test_couple_requires_explicit_rule(rules):
    with pytest.raises(ValueError, match="premier décès"):
        ab.estate_transfers([1.0] * 30, (80, 85), 70, children=2, rules=rules)


def test_short_wealth_path_refused(rules):
    with pytest.raises(ValueError, match="prolongez"):
        ab.estate_transfers([1.0] * 5, (90,), 70, children=2, rules=rules)
