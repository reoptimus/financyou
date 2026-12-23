"""Patrimoine des enfants après héritage (agent_heir)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest

from investment_calculator.modules import agent_bequest as ab
from investment_calculator.modules import agent_heir as ah
from investment_calculator.modules import agent_profiles as ap
from investment_calculator.modules.estate_tax import (
    gift_tax,
    load_donation_rules,
    load_inheritance_rules,
)
from investment_calculator.modules.retirement import load_retirement_rules

NO_AV = {"life_insurance_share": 0.0, "life_insurance_premiums": "before_limit"}


def test_non_heir_ratio_from_published_figures():
    # Insee 2021 : 40 % ont hérité, 439 700 € contre 317 100 € en moyenne.
    expected = (317_100 - 0.40 * 439_700) / (0.60 * 317_100)
    assert ah.non_heir_wealth_ratio() == pytest.approx(expected)
    assert ah.non_heir_wealth_ratio() == pytest.approx(0.742, abs=1e-3)


def test_every_active_csp_has_a_retiree_law():
    data = ap.load_agent_data()
    for active, retiree in ah.RETIREE_CSP.items():
        assert active in data.wealth.index
        assert retiree in data.wealth.index


def test_wealth_law_switches_at_legal_age():
    rules = load_retirement_rules()
    legal = rules.legal_age(date(1990, 7, 1))
    assert ah.heir_wealth_csp("ouvrier", 1990, legal - 0.5, rules) == "ouvrier"
    assert ah.heir_wealth_csp("ouvrier", 1990, legal, rules) == "retraite_autre_salarie"
    assert ah.heir_wealth_csp("profession_liberale", 1990, 70, rules) == "retraite_cadre"
    with pytest.raises(KeyError, match="choisissez"):
        ah.heir_wealth_csp("inactif", 1990, 70, rules)


def test_two_bounds():
    assert ah.heir_wealth(100_000.0, 50_000.0, "none") == pytest.approx(150_000.0)
    assert ah.heir_wealth(100_000.0, 50_000.0, "non_heirs", ratio=0.5) == pytest.approx(
        100_000.0)
    lower = ah.heir_wealth(100_000.0, 50_000.0, "non_heirs")
    assert lower == pytest.approx(ah.non_heir_wealth_ratio() * 100_000 + 50_000)
    with pytest.raises(ValueError, match="bornes"):
        ah.heir_wealth(1.0, 1.0, "moyenne")
    with pytest.raises(ValueError, match="négatif"):
        ah.heir_wealth(1.0, -1.0, "none")


def test_received_is_net_of_duties():
    rules = load_inheritance_rules()
    donations = load_donation_rules()
    # 200 000 € à un enfant unique : 100 000 € taxés en ligne directe.
    transfers = ab.estate_transfers([200_000.0] * 30, (80,), 70, children=1, rules=rules,
                                    **NO_AV)
    duties = 403.60 + 403.70 + 573.45 + (100_000 - 15_932) * 0.20
    assert ah.received_per_child(transfers) == pytest.approx(200_000 - duties, abs=0.01)
    gift = gift_tax(50_000.0, rules=rules, donation_rules=donations)
    assert ah.received_per_child(transfers, [gift]) == pytest.approx(
        200_000 - duties + 50_000 - gift.duties, abs=0.01)


def test_draw_heir_wealth_uses_selected_law():
    rules = load_retirement_rules()
    csp, wealth = ah.draw_heir_wealth("cadre", 1960, 66, rules, np.random.default_rng(0))
    assert csp == "retraite_cadre"
    expected = ap.sample_wealth("retraite_cadre", 1, np.random.default_rng(0))[0]
    assert wealth == pytest.approx(expected)
