"""
Ce que reçoivent les enfants par euro placé jusqu'au décès (ADR 0007).

Rendements synthétiques constants : les multiples attendus se calculent à la
main à partir des frais d'entrée du catalogue.
"""

from __future__ import annotations

from dataclasses import replace

import pandas as pd
import pytest

from investment_calculator.modules.estate_tax import (
    load_death_social_contributions,
    load_inheritance_rules,
)
from investment_calculator.modules.heir_returns import (
    HeirTaxRates,
    base_placement,
    beyond_allowance_id,
    build_heir_returns,
    heir_tax_rates,
    marginal_rate,
)
from investment_calculator.modules.net_returns import TaxProfile
from investment_calculator.modules.placements import entry_fee_rates
from investment_calculator.placement_catalog import load_placement_catalog

CATALOG = load_placement_catalog("fr-2026")
PLACEMENTS = ["pea_actions", "av_uc_actions"]
RATE, YEARS = 0.05, 10


def _gross() -> pd.DataFrame:
    index = pd.MultiIndex.from_product([["s1", "s2"], range(YEARS)],
                                       names=["scenario_id", "time_period"])
    return pd.DataFrame(RATE, index=index, columns=PLACEMENTS)


def _rates(estate=0.20, beyond=0.20):
    return HeirTaxRates(estate=estate, life_insurance_beyond=beyond,
                        social=load_death_social_contributions())


def _value(pid: str, years: int) -> float:
    return (1.0 - entry_fee_rates(CATALOG, [pid])[pid]) * (1.0 + RATE) ** years


def test_taux_marginal_de_la_tranche() -> None:
    brackets = load_inheritance_rules().direct_line_brackets
    assert marginal_rate(-5.0, brackets) == 0.05
    assert marginal_rate(248_500, brackets) == 0.20
    assert marginal_rate(600_000, brackets) == 0.30


def test_taux_de_l_exemple() -> None:
    """348 500 € de succession par enfant et par parent : 248 500 € taxés, tranche à 20 %."""
    rules = load_inheritance_rules()
    rates = heir_tax_rates(rules, None, estate_share=348_500, life_insurance_share=100_000)
    assert (rates.estate, rates.life_insurance_beyond) == (0.20, 0.20)
    big = heir_tax_rates(rules, None, estate_share=50_000, life_insurance_share=1_000_000)
    assert (big.estate, big.life_insurance_beyond) == (0.05, 0.3125)


def test_multiples_recus_par_les_enfants() -> None:
    """
    PEA : gains soumis aux prélèvements au décès (18,6 % depuis la LFSS 2026), puis
    20 % de droits. Assurance-vie sous l'abattement : prélèvements seulement (17,2 %) ;
    au-delà : 20 % de plus.
    """
    net = build_heir_returns(_gross(), CATALOG, TaxProfile(invested_amount=10_000.0),
                             [10], _rates(), first_late_horizon=None)
    assert net.placement_ids == [*PLACEMENTS, beyond_allowance_id("av_uc_actions")]
    m = net.multiples[0, 0, :]
    pea, av = _value("pea_actions", 10), _value("av_uc_actions", 10)
    assert m[0] == pytest.approx((pea - 0.186 * (pea - 1.0)) * 0.8)
    assert m[1] == pytest.approx(av - 0.172 * (av - 1.0))
    assert m[2] == pytest.approx((av - 0.172 * (av - 1.0)) * 0.8)


def test_assurance_vie_versee_apres_l_age_limite() -> None:
    """Primes taxées au taux de la succession, gains exonérés : même multiple deux fois."""
    net = build_heir_returns(_gross(), CATALOG, TaxProfile(invested_amount=10_000.0),
                             [10], _rates(), first_late_horizon=10)
    av = _value("av_uc_actions", 10)
    kept = av - 0.172 * (av - 1.0)
    assert net.multiples[0, 0, 1] == pytest.approx(kept - 0.20)
    assert net.multiples[0, 0, 2] == pytest.approx(kept - 0.20)


def test_sans_prelevements_valides() -> None:
    rates = HeirTaxRates(estate=0.2, life_insurance_beyond=0.2, social=None)
    net = build_heir_returns(_gross(), CATALOG, TaxProfile(invested_amount=10_000.0),
                             [10], rates, first_late_horizon=None)
    assert net.multiples[0, 0, 1] == pytest.approx(_value("av_uc_actions", 10))


def test_identifiants() -> None:
    assert base_placement(beyond_allowance_id("av_fonds_euros")) == "av_fonds_euros"
    assert base_placement("cto_actions") == "cto_actions"


def test_valeur_immobiliere_dans_l_ordre_du_plan() -> None:
    from investment_calculator.modules.estate_tax import load_inheritance_rules
    from investment_calculator.modules.heir_returns import HeirsSetup

    setup = HeirsSetup(children=2, parents=1, age=40, rules=load_inheritance_rules(),
                       social=None, existing_premiums={},
                       real_estate=pd.Series([1.0, 2.0], index=['s1', 's2']))
    assert setup.real_estate_values(['s2', 's1']).tolist() == [2.0, 1.0]
    with pytest.raises(ValueError, match="mêmes scénarios"):
        setup.real_estate_values(['s3'])
    assert replace(setup, real_estate=None).real_estate_values(['s1']) is None
