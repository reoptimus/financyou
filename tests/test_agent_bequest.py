"""
Décès d'un foyer retraité et successions de ses enfants (agent_bequest).

Montants calculés à la main avec le barème en ligne directe de fr-2026
(validé) : 200 000 € reçus par enfant, moins 100 000 € d'abattement, donnent
403,60 + 403,70 + 573,45 + (100 000 − 15 932) × 20 % = 18 194,35 € de droits.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from investment_calculator.modules import agent_bequest as ab
from investment_calculator.modules import agent_profiles as ap
from investment_calculator.modules.estate_tax import load_inheritance_rules

NO_AV = {"life_insurance_share": 0.0, "life_insurance_premiums": "before_limit"}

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
    [t] = ab.estate_transfers(wealth, (80,), 70, children=2, rules=rules, **NO_AV)
    assert t.year == 10 and t.deceased_age == 80
    assert t.duties == pytest.approx(2 * DUTIES_200K, abs=0.01)
    assert t.net == pytest.approx(400_000 - 2 * DUTIES_200K, abs=0.01)


def test_spouse_takes_all_one_succession(rules):
    wealth = [400_000.0] * 30
    transfers = ab.estate_transfers(wealth, (85, 78), 70, children=2, rules=rules, **NO_AV,
                                    first_death_rule="spouse_takes_all")
    assert [(t.year, t.deceased_age) for t in transfers] == [(15, 85)]
    assert transfers[0].duties == pytest.approx(2 * DUTIES_200K, abs=0.01)


def test_half_to_children_uses_both_allowances(rules):
    wealth = [400_000.0] * 30
    transfers = ab.estate_transfers(wealth, (78, 85), 70, children=2, rules=rules, **NO_AV,
                                    first_death_rule="half_to_children")
    assert [(t.year, t.estate) for t in transfers] == [(8, 200_000.0), (15, 200_000.0)]
    assert sum(t.duties for t in transfers) == 0.0


def test_negative_wealth_transmits_nothing(rules):
    [t] = ab.estate_transfers([-50_000.0] * 5, (72,), 70, children=1, rules=rules, **NO_AV)
    assert t.estate == 0.0 and t.duties == 0.0


def test_couple_requires_explicit_rule(rules):
    with pytest.raises(ValueError, match="premier décès"):
        ab.estate_transfers([1.0] * 30, (80, 85), 70, children=2, rules=rules, **NO_AV)


def test_short_wealth_path_refused(rules):
    with pytest.raises(ValueError, match="prolongez"):
        ab.estate_transfers([1.0] * 5, (90,), 70, children=2, rules=rules, **NO_AV)


# --- Nombre d'enfants (Famille et logements 2011, France portrait social 2013) ---

def test_children_table_transcription():
    """Recopie du PDF : chaque ligne somme à 100 % et redonne la moyenne des parents."""
    df = ab._children_table(ab.CHILDREN_FILE)
    shares = df[["p0", "p1", "p2", "p3", "p4plus"]].sum(axis=1)
    assert ((shares - 100).abs() <= 0.15).all()
    parents = df["mean"] / (1 - df["p0"] / 100)
    assert ((parents - df["mean_parents"]).abs() <= 0.02).all()


@pytest.mark.parametrize("csp, year, expected", [
    ("employe", 1948, 2.03),   # annexe 1, femmes 1946-1950
    ("cadre", 1925, 2.48),     # avant 1931 : génération 1931-1935
    ("cadre", 1963, 1.71),     # annexe 3, femmes cadres 1961-1965
    ("profession_liberale", 1963, 1.71),
    ("ouvrier", 1962, 2.02),
])
def test_children_mean_matches_publication(csp, year, expected):
    p = ab.children_distribution(csp, year)
    assert float(np.arange(len(p)) @ p) == pytest.approx(expected, abs=1e-9)


def test_childless_share():
    assert ab.children_distribution("employe", 1948)[0] == pytest.approx(0.119, abs=1e-3)


def test_young_generation_refused():
    with pytest.raises(NotImplementedError, match="1965"):
        ab.children_distribution("cadre", 1970)


def test_childless_estate_not_computed(rules):
    with pytest.raises(NotImplementedError, match="hors ligne directe"):
        ab.estate_transfers([1.0] * 30, (80,), 70, children=0, rules=rules, **NO_AV)


# --- Âge des héritiers (Insee Focus n° 25, figure 2) ---

def test_mean_age_at_birth_published_values():
    assert ab.mean_age_at_birth(1940) == 26.4
    assert ab.mean_age_at_birth(1963) == 28.3


def test_heir_age():
    # Mère née en 1950 (26,5 ans en moyenne à la naissance), décès à 90 ans.
    assert ab.heir_age(1950, 90) == pytest.approx(63.5)


def test_heir_age_outside_series():
    with pytest.raises(NotImplementedError, match="1964"):
        ab.mean_age_at_birth(1964)


# --- Assurance-vie hors succession (Patrimoine 2021, part dans le patrimoine brut) ---

def test_life_insurance_share_published():
    assert ab.life_insurance_share("retraite_cadre") == pytest.approx(0.134)
    assert ab.life_insurance_share("retraite_autre_salarie") == pytest.approx(0.10)


def test_life_insurance_before_limit_single(rules):
    # 500 000 € dont 20 % d'AV, 2 enfants : succession 200 000 € par enfant
    # (18 194,35 € de droits) ; AV 50 000 € par enfant, sous l'abattement de 152 500 €.
    [t] = ab.estate_transfers([500_000.0] * 30, (80,), 70, children=2, rules=rules,
                              life_insurance_share=0.2, life_insurance_premiums="before_limit")
    assert (t.estate, t.life_insurance) == (400_000.0, 100_000.0)
    assert t.duties == pytest.approx(2 * DUTIES_200K, abs=0.01)


def test_life_insurance_after_limit_joins_estate(rules):
    # Après 70 ans : 100 000 € de primes − 30 500 € d'abattement global, soit
    # 34 750 € par enfant ajoutés à la succession taxable.
    [t] = ab.estate_transfers([500_000.0] * 30, (80,), 70, children=2, rules=rules,
                              life_insurance_share=0.2, life_insurance_premiums="after_limit")
    taxable = 200_000 + 34_750 - 100_000
    expected = 403.60 + 403.70 + 573.45 + (taxable - 15_932) * 0.20
    assert t.duties == pytest.approx(2 * expected, abs=0.01)


def test_couple_contract_of_first_deceased_goes_to_children(rules):
    transfers = ab.estate_transfers([400_000.0] * 30, (78, 85), 70, children=2, rules=rules,
                                    life_insurance_share=0.1,
                                    life_insurance_premiums="before_limit",
                                    first_death_rule="spouse_takes_all")
    assert [(t.year, t.estate, t.life_insurance) for t in transfers] == [
        (8, 0.0, 20_000.0), (15, 360_000.0, 20_000.0)]


# --- Fin de vie en établissement (DREES 2019) ---

def test_care_home_published_facts():
    care = ab.load_care_home()
    assert care.share_of_deaths == 0.25
    # 569 200 résidents permanents / (150 000 décès / 0,80) sorties par an.
    assert care.stay_years == pytest.approx(569_200 / 187_500)


@pytest.mark.parametrize(("resources", "expected"), [
    (1_000.0, 12 * (1_885 - 1_000)),   # tranche [910, 1 082[ : 1 885 € par mois
    (910.0, 12 * (1_885 - 910)),       # borne basse incluse
    (2_432.0, 0.0),                    # 2 186 € de reste à charge, couvert par la pension
    (0.0, 12 * 1_791),
])
def test_care_home_shortfall(resources, expected):
    assert ab.care_home_shortfall(resources) == pytest.approx(expected)


def test_care_home_shortfall_negative_resources_refused():
    with pytest.raises(ValueError, match="positif"):
        ab.care_home_shortfall(-1.0)


def test_with_care_home_spreads_the_stay_before_death():
    # Séjour de 2,5 ans finissant au début de l'année 6, à 10 000 € par an.
    path = ab.with_care_home([100_000.0] * 8, 6, 10_000.0, 2.5)
    assert path.tolist() == [100_000.0, 100_000.0, 100_000.0, 100_000.0,
                             95_000.0, 85_000.0, 75_000.0, 75_000.0]


# --- Donations des retraités (Insee, HVP 2023-2024) ---

def test_gift_probability_published():
    assert ab.gift_probability("retraite_cadre") == pytest.approx(0.27)
    # Anciennes professions intermédiaires (16,8 %, 6,1 % des ménages) et anciens
    # employés et ouvriers (9,1 %, 15,3 %), pondérés par leur part des ménages.
    assert ab.gift_probability("retraite_autre_salarie") == pytest.approx(
        (16.8 * 6.1 + 9.1 * 15.3) / 21.4 / 100)


def test_gift_amount_distribution_sums_to_one():
    dist = ab.gift_amount_distribution("retraite_independant")
    assert dist.sum() == pytest.approx(1.0)
    assert dist["100k_plus"] == pytest.approx(0.45)


def test_draw_gift_open_bin_at_lower_bound():
    amounts = [ab.draw_gift("retraite_cadre", np.random.default_rng(seed))
               for seed in range(400)]
    assert max(amounts) == 100_000.0
    assert 0.2 < np.mean([a > 0 for a in amounts]) < 0.34


def test_recalled_gift_raises_duties(rules):
    # 150 000 € reçus au décès, 60 000 € donnés moins de quinze ans avant : l'abattement
    # restant est de 40 000 €, donc 110 000 € taxés au lieu de 50 000 €.
    base = ab.estate_transfers([150_000.0] * 30, (80,), 70, children=1, rules=rules, **NO_AV)
    recalled = ab.estate_transfers([150_000.0] * 30, (80,), 70, children=1, rules=rules,
                                   **NO_AV, prior_gifts=60_000.0, prior_gifts_until=15)
    late = ab.estate_transfers([150_000.0] * 30, (80,), 70, children=1, rules=rules,
                               **NO_AV, prior_gifts=60_000.0, prior_gifts_until=10)
    first_three = 403.60 + 403.70 + 573.45
    assert base[0].duties == pytest.approx(first_three + (50_000 - 15_932) * 0.20, abs=0.01)
    assert recalled[0].duties == pytest.approx(first_three + (110_000 - 15_932) * 0.20,
                                               abs=0.01)
    assert late[0].duties == pytest.approx(base[0].duties)


def test_household_type_wealth_factor_keeps_mean_and_orders_types():
    """Seuls sous 1, couples au-dessus, moyenne 1 sur les foyers retraités (MEN5)."""
    mix = ab._retiree_type_mix(ab.ap.DATA_DIR)
    for csp in ("retraite_cadre", "retraite_independant", "retraite_autre_salarie"):
        factors = {t: ab.household_type_wealth_factor(csp, t) for t in mix.index}
        assert factors["personne_seule"] < factors["autre_menage"] < 1.0
        assert factors["couple_sans_enfant"] > 1.0
        assert sum(factors[t] * mix[t] for t in mix.index) == pytest.approx(1.0)


def test_ownership_rates_copied_from_rpm2024_f30():
    """Recopie à la main de la fiche 2.8, figure 1, colonne 2021."""
    rates = pd.read_csv(ab.OWNERSHIP_FILE).set_index("household_type")["owner_rate"]
    assert rates["personne_seule"] == 43.7
    assert rates["couple_sans_enfant"] == 75.5
    assert rates["ensemble"] == 57.7


def test_retiree_ownership_type_and_unknown_type():
    assert ab.retiree_ownership_type(("M", "F")) == "couple_sans_enfant"
    assert ab.retiree_ownership_type(("F",)) == "personne_seule"
    assert ab.retiree_ownership_type(("?",)) == "autre_menage"
    with pytest.raises(KeyError, match="Type de ménage"):
        ab.household_type_wealth_factor("retraite_cadre", "inconnu")
