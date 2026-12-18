"""Valeur de la transmission dans l'optimum d'un agent (bequest_value)."""

import copy

import numpy as np
import pytest

from investment_calculator.modules import policy_experiment as pe
from investment_calculator.modules.bequest_value import (
    BequestValuation,
    last_death_distribution,
    other_heir_tax_rates,
    transmitted_share,
)
from investment_calculator.modules.estate_tax import (
    load_death_social_contributions,
    load_inheritance_rules,
    load_other_heir_rules,
)
from investment_calculator.modules.heir_returns import build_heir_returns, heir_tax_rates
from investment_calculator.modules.net_returns import TaxProfile, build_net_returns
from investment_calculator.modules.placements import build_gross_placements
from investment_calculator.modules.scenario_generator import ScenarioGenerator
from investment_calculator.placement_catalog import load_placement_catalog
from investment_calculator.tax_regime import TaxRegime

CATALOG = load_placement_catalog("fr-2026")
RULES = load_inheritance_rules(CATALOG.regime)
SOCIAL = load_death_social_contributions(CATALOG.regime)


@pytest.fixture(scope="module")
def gross():  # type: ignore[no-untyped-def]
    gen = ScenarioGenerator(random_seed=42).generate({
        "num_scenarios": 100, "time_horizon": 30, "timestep": 1.0, "use_stochastic": True,
        "currency": "EUR", "filter_explosive_rates": False,
        "yield_curve_id": "eiopa-fr-2026-09"})
    return build_gross_placements(gen["scenarios"], CATALOG)


def _valuation(share: float, *, estate: float = 400_000.0, children: int = 2,
               weight: float = 1.0) -> BequestValuation:
    rates = heir_tax_rates(RULES, SOCIAL, estate_share=estate / max(children, 1),
                           life_insurance_share=0.0)
    return BequestValuation(share=share, weight=weight, rates=rates, children=children,
                            allowance_per_beneficiary=RULES.before_limit_allowance)


def test_dernier_deces_somme_un_et_couple_vit_plus_longtemps() -> None:
    q = np.full(105, 0.05)
    single = last_death_distribution([q], 60)
    couple = last_death_distribution([q, q], 60)
    assert single.sum() == pytest.approx(1.0)
    assert couple.sum() == pytest.approx(1.0)
    years = np.arange(len(single))
    assert years @ couple > years @ single
    # Mortalité constante : décès la première année avec probabilité q.
    assert single[0] == pytest.approx(0.05)


def test_part_transmise_cas_limites() -> None:
    deaths = np.zeros(50)
    deaths[3] = 1.0  # décès certain l'année 3
    assert transmitted_share(deaths, horizon=10, withdrawal_years=1) == 1.0
    assert transmitted_share(deaths, horizon=2, withdrawal_years=1) == 0.0
    # Rachats aux années 2, 3, 4, 5 ; décès pendant l'année 3 : 2 sur 4 rachetés.
    assert transmitted_share(deaths, horizon=2, withdrawal_years=4) == pytest.approx(0.5)


def test_sans_heritier_refuse() -> None:
    with pytest.raises(ValueError):
        _valuation(0.3, children=0)


def test_heritiers_hors_ligne_directe_refuses_tant_que_non_valides() -> None:
    document = copy.deepcopy(CATALOG.regime.document)
    document["inheritance"]["other_heirs"]["validation"] = {"validated_by": None}
    draft = TaxRegime(document=document, source=CATALOG.regime.source)
    with pytest.raises(ValueError, match="pas validés"):
        load_other_heir_rules("nephews_nieces", draft)
    assert load_other_heir_rules("nephews_nieces", CATALOG.regime).validated_by == "SebG"
    with pytest.raises(ValueError, match="absent"):
        load_other_heir_rules("cousins", CATALOG.regime, allow_unvalidated=True)


def test_taux_des_neveux_et_des_freres() -> None:
    nephews = load_other_heir_rules("nephews_nieces", CATALOG.regime, allow_unvalidated=True)
    siblings = load_other_heir_rules("siblings", CATALOG.regime, allow_unvalidated=True)
    big = other_heir_tax_rates(RULES, nephews, SOCIAL, estate_share=300_000)
    assert big.estate == pytest.approx(nephews.brackets[-1]["rate"])
    low = other_heir_tax_rates(RULES, siblings, SOCIAL, estate_share=20_000)
    high = other_heir_tax_rates(RULES, siblings, SOCIAL, estate_share=300_000)
    assert low.estate < high.estate
    # L'assurance-vie au-delà de l'abattement suit le 990 I, quel que soit le lien.
    assert big.life_insurance_beyond == RULES.before_limit_brackets[0]["rate"]


def test_part_nulle_ne_change_rien(gross) -> None:  # type: ignore[no-untyped-def]
    """φ = 0 : multiples et impôts identiques au rachat seul."""
    profile = TaxProfile(invested_amount=200_000, marginal_income_tax_rate=0.3)
    net = build_net_returns(gross, CATALOG, profile, [20])
    v = _valuation(0.0)
    heirs = build_heir_returns(gross, CATALOG, profile, [20], v.rates, first_late_horizon=None)
    blended = v.blend(net, heirs, CATALOG, 200_000)
    np.testing.assert_allclose(blended.multiples, net.multiples)
    np.testing.assert_allclose(blended.taxes_paid, net.taxes_paid)


def test_assurance_vie_sous_abattement_sans_droits(gross) -> None:  # type: ignore[no-untyped-def]
    """φ = 1 et AV sous l'abattement : l'AV ne perd que les prélèvements sociaux,
    le compte-titres perd les droits au barème."""
    profile = TaxProfile(invested_amount=100_000, marginal_income_tax_rate=0.3)
    net = build_net_returns(gross, CATALOG, profile, [20])
    v = _valuation(1.0, estate=1_000_000)
    heirs = build_heir_returns(gross, CATALOG, profile, [20], v.rates, first_late_horizon=None)
    blended = v.blend(net, heirs, CATALOG, 100_000)
    av = blended.placement_ids.index("av_fonds_euros")
    np.testing.assert_allclose(blended.multiples[:, :, av],
                               heirs.multiples[:, :, heirs.placement_ids.index("av_fonds_euros")])
    assert v.rates.estate > 0.0
    assert v.allowance_fraction(100_000) == 1.0
    assert v.allowance_fraction(10 * RULES.before_limit_allowance) == pytest.approx(0.2)


def test_contrats_croises_doublent_l_abattement() -> None:
    single = _valuation(1.0)
    couple = BequestValuation(share=1.0, weight=1.0, rates=single.rates, children=2,
                              allowance_per_beneficiary=RULES.before_limit_allowance,
                              insured=2)
    amount = 8 * RULES.before_limit_allowance
    assert single.allowance_fraction(amount) == pytest.approx(0.25)
    assert couple.allowance_fraction(amount) == pytest.approx(0.5)
    with pytest.raises(ValueError):
        BequestValuation(share=1.0, weight=1.0, rates=single.rates, children=2,
                         allowance_per_beneficiary=1.0, insured=0)


def test_transmission_fait_monter_l_assurance_vie(gross) -> None:  # type: ignore[no-untyped-def]
    """Gros patrimoine, forte probabilité de transmettre : l'AV gagne du poids."""
    profile = TaxProfile(invested_amount=300_000, marginal_income_tax_rate=0.3,
                         withdrawal_years=20)
    kwargs = {"horizon": 20, "total": 300_000, "risk_aversion": 3.0, "at_wrapper_scale": True}
    w0, _, _ = pe.optimal_allocation(gross, CATALOG, profile, **kwargs)
    w1, _, tax1 = pe.optimal_allocation(gross, CATALOG, profile,
                                        bequest=_valuation(0.6, estate=2_000_000), **kwargs)
    av0 = float(w0.filter(like="av_").sum())
    av1 = float(w1.filter(like="av_").sum())
    assert av1 > av0
    assert tax1 > 0


def test_sans_transmission_optimum_inchange(gross) -> None:  # type: ignore[no-untyped-def]
    same = pe.counterfactual_catalog(CATALOG, "neutre")
    profile = TaxProfile(invested_amount=150_000, marginal_income_tax_rate=0.3)
    a = pe.reform_effect(gross, CATALOG, same, profile, horizon=15,
                         total_contributions=150_000, risk_aversion=3.0)
    b = pe.reform_effect(gross, CATALOG, same, profile, horizon=15,
                         total_contributions=150_000, risk_aversion=3.0,
                         bequest=_valuation(0.0))
    assert a.certainty_equivalent_base == pytest.approx(b.certainty_equivalent_base)
    assert a.expected_tax_base == pytest.approx(b.expected_tax_base)
