"""
Transmission au décès, scénario par scénario (ADR 0007).

Les montants attendus sont calculés à la main à partir du barème en ligne
directe (service-public.fr F35794) : 200 000 € taxés par enfant donnent
403,60 + 403,70 + 573,45 + 36 813,60 = 38 194,35 € ; 50 000 € donnent
8 194,35 €.
"""

from __future__ import annotations

import numpy as np
import pytest

from investment_calculator.modules.estate_tax import load_inheritance_rules
from investment_calculator.modules.transmission import (
    LIFE_INSURANCE_WRAPPER,
    split_life_insurance,
    transmission,
    transmission_at_death_years,
)

AV = LIFE_INSURANCE_WRAPPER


@pytest.fixture
def rules():
    return load_inheritance_rules()


def _run(rules, *, net, life=0.0, premiums=None, exit_tax=None, index=1.0, age=40,
         children=2, parents=1, existing=0.0):
    terminal = {AV: np.array([life])} if life else {}
    return transmission(
        terminal_value=terminal,
        exit_tax=exit_tax or {},
        net_terminal=np.array([net + life]),
        premiums_by_year={} if premiums is None else {AV: np.array([premiums], dtype=float)},
        existing_premiums={AV: existing},
        price_index=np.array([index]),
        age=age, children=children, rules=rules, parents=parents,
    )


def test_sans_assurance_vie(rules) -> None:
    result = _run(rules, net=600_000)
    assert result.gross_per_child[0] == pytest.approx(300_000)
    assert result.taxes_per_child[0] == pytest.approx(38_194.35)
    assert result.net_per_child[0] == pytest.approx(261_805.65)


def test_impot_de_sortie_non_du_au_deces(rules) -> None:
    """Les plus-values latentes sont purgées : la succession vaut avant impôt de sortie."""
    result = _run(rules, net=590_000, exit_tax={"cto": np.array([10_000.0])})
    assert result.taxes_per_child[0] == pytest.approx(38_194.35)


def test_droits_en_euros_d_aujourd_hui(rules) -> None:
    """1,2 M€ de l'époque avec des prix doublés : 600 000 € d'aujourd'hui."""
    result = _run(rules, net=1_200_000, index=2.0)
    assert result.taxes_per_child[0] == pytest.approx(38_194.35)


def test_couple_deux_successions(rules) -> None:
    """Chaque parent transmet 300 000 € : deux fois 8 194,35 € par enfant."""
    result = _run(rules, net=600_000, parents=2)
    assert result.gross_per_child[0] == pytest.approx(300_000)
    assert result.taxes_per_child[0] == pytest.approx(2 * 8_194.35)


def test_assurance_vie_avant_70_ans(rules) -> None:
    """300 000 € d'AV avant 70 ans : 150 000 € par enfant, sous les 152 500 €."""
    premiums = np.zeros(41)
    premiums[0] = 300_000
    result = _run(rules, net=300_000, life=300_000, premiums=premiums)
    assert result.life_insurance_per_child[0] == pytest.approx(150_000)
    assert result.taxes_per_child[0] == pytest.approx(8_194.35)
    assert result.gross_per_child[0] == pytest.approx(300_000)


def test_epargne_existante_comptee_a_l_annee_0(rules) -> None:
    result = _run(rules, net=300_000, life=300_000, premiums=np.zeros(41), existing=200_000)
    assert result.taxes_per_child[0] == pytest.approx(8_194.35)


def test_assurance_vie_apres_70_ans(rules) -> None:
    """À 70 ans, tout est versé après : 100 000 € de primes, 50 000 € de produits.

    757 B : 100 000 − 30 500 = 69 500 € rejoignent la succession, sous
    l'abattement de 100 000 € ; les produits sont exonérés.
    """
    premiums = np.zeros(21)
    premiums[0] = 100_000
    result = _run(rules, net=0.0, life=150_000, premiums=premiums, age=70, children=1)
    assert result.gross_per_child[0] == pytest.approx(150_000)
    assert result.taxes_per_child[0] == pytest.approx(0.0)


def test_partage_au_prorata_des_primes() -> None:
    premiums = np.zeros((1, 40))
    premiums[0, 0] = 100
    premiums[0, 35] = 100
    early, late, gains = split_life_insurance(np.array([300.0]), premiums, 30)
    assert early[0] == pytest.approx(150)
    assert late[0] == pytest.approx(100)
    assert gains[0] == pytest.approx(50)


def test_partage_sans_prime_positive() -> None:
    early, late, gains = split_life_insurance(np.array([80.0]), np.zeros((1, 5)), 2)
    assert (early[0], late[0], gains[0]) == (80.0, 0.0, 0.0)


@pytest.mark.parametrize(("children", "parents"), [(0, 1), (2, 3)])
def test_saisies_refusees(rules, children, parents) -> None:
    with pytest.raises(ValueError, match="enfant"):
        _run(rules, net=100_000, children=children, parents=parents)


# --- Prélèvements sociaux au décès (chantier 3 PR 5) -------------------------------

def _validated_social():
    import copy
    from dataclasses import replace

    from investment_calculator.modules.estate_tax import load_death_social_contributions
    from investment_calculator.tax_regime import load_regime

    regime = load_regime("FR")
    document = copy.deepcopy(regime.document)
    document["inheritance"]["social_contributions_at_death"]["validation"]["validated_by"] = "test"
    return load_death_social_contributions(replace(regime, document=document))


def test_prelevements_au_deces_non_valides_non_comptes() -> None:
    import copy
    from dataclasses import replace

    from investment_calculator.modules.estate_tax import load_death_social_contributions
    from investment_calculator.tax_regime import load_regime

    regime = load_regime("FR")
    document = copy.deepcopy(regime.document)
    document["inheritance"]["social_contributions_at_death"]["validation"]["validated_by"] = None
    assert load_death_social_contributions(replace(regime, document=document)) is None


def test_prelevements_au_deces_valides_par_une_personne() -> None:
    """Règle validée par SebG le 2026-12-11."""
    from investment_calculator.modules.estate_tax import load_death_social_contributions

    assert load_death_social_contributions().validated_by == "SebG"


def test_prelevements_au_deces_lus_dans_le_regime() -> None:
    social = _validated_social()
    assert social.wrappers == ("assurance_vie", "pea")
    assert social.rates == pytest.approx({"assurance_vie": 0.172, "pea": 0.186})


def test_prelevements_au_deces_sur_les_gains(rules) -> None:
    """
    AV 300 000 € dont 100 000 € de gains : 17 200 € prélevés (17,2 %), 282 800 € versés.
    PEA 100 000 € dont 50 000 € de gains : 9 300 € dus par la succession (18,6 %).
    CTO 200 000 € dont 80 000 € de gains : rien (plus-values purgées).
    Un enfant : succession 290 700 €, 190 700 € taxés au barème
    (403,60 + 403,70 + 573,45 + 34 953,60 = 36 334,35 €) ; AV 282 800 − 152 500
    = 130 300 € à 20 % = 26 060 €.
    """
    premiums = np.zeros(41)
    premiums[0] = 200_000
    result = transmission(
        terminal_value={AV: np.array([300_000.0]), "pea": np.array([100_000.0]),
                        "cto": np.array([200_000.0])},
        terminal_basis={AV: np.array([200_000.0]), "pea": np.array([50_000.0]),
                        "cto": np.array([120_000.0])},
        exit_tax={}, net_terminal=np.array([600_000.0]),
        premiums_by_year={AV: premiums[None, :]}, existing_premiums={},
        price_index=np.array([1.0]), age=40, children=1, rules=rules,
        social=_validated_social(),
    )
    assert result.social_contributions_per_child[0] == pytest.approx(26_500)
    assert result.life_insurance_per_child[0] == pytest.approx(282_800)
    assert result.gross_per_child[0] == pytest.approx(573_500)
    assert result.taxes_per_child[0] == pytest.approx(36_334.35 + 26_060)
    assert any("assurance_vie (17,2 %)" in gap and "pea (18,6 %)" in gap
               for gap in result.known_gaps)


def test_sans_regle_validee_la_lacune_est_dite(rules) -> None:
    result = _run(rules, net=600_000)
    assert result.social_contributions_per_child[0] == 0
    assert any("non comptés" in gap and "décès" in gap for gap in result.known_gaps)
    assert not any(gap.startswith("Un seul parent") for gap in result.known_gaps)


def test_immobilier_dans_la_succession(rules) -> None:
    """400 000 € placés et 200 000 € de biens : comme 600 000 € de succession."""
    result = transmission(
        terminal_value={}, exit_tax={}, net_terminal=np.array([400_000.0]),
        premiums_by_year={}, existing_premiums={}, price_index=np.array([1.0]),
        age=40, children=2, rules=rules, real_estate=np.array([200_000.0]),
    )
    assert result.taxes_per_child[0] == pytest.approx(38_194.35)
    assert result.gross_per_child[0] == pytest.approx(300_000)
    assert result.real_estate_per_child is not None
    assert result.real_estate_per_child[0] == pytest.approx(100_000)


def test_immobilier_en_euros_d_aujourd_hui_et_par_parent(rules) -> None:
    """Prix doublés, couple : 400 000 € de biens de l'époque, 100 000 € par enfant."""
    result = transmission(
        terminal_value={}, exit_tax={}, net_terminal=np.array([800_000.0]),
        premiums_by_year={}, existing_premiums={}, price_index=np.array([2.0]),
        age=40, children=2, rules=rules, parents=2, real_estate=np.array([400_000.0]),
    )
    assert result.real_estate_per_child[0] == pytest.approx(100_000)
    assert result.taxes_per_child[0] == pytest.approx(2 * 8_194.35)


def test_sans_bien_rien_ne_change(rules) -> None:
    assert _run(rules, net=600_000).real_estate_per_child is None


def test_assurance_vie_videe_payee_sur_les_autres_biens(rules) -> None:
    """
    Une assurance-vie vidée par les retraits finit à −100 000 € : le déficit est
    payé sur les 700 000 € du reste, soit 600 000 € de succession. Avant la
    correction, le calcul s'arrêtait sur « Montant négatif pour
    life_insurance_before_limit ».
    """
    premiums = np.zeros(41)
    premiums[0] = 50_000
    result = _run(rules, net=700_000, life=-100_000, premiums=premiums)
    assert result.gross_per_child[0] == pytest.approx(300_000)
    assert result.life_insurance_per_child[0] == pytest.approx(0)
    assert result.taxes_per_child[0] == pytest.approx(38_194.35)
    assert not result.exhausted[0]


def test_placements_epuises_rien_n_est_recu(rules) -> None:
    result = _run(rules, net=-50_000)
    assert result.gross_per_child[0] == 0
    assert result.taxes_per_child[0] == 0
    assert result.exhausted[0]
    # Reste à charge du foyer, en euros d'aujourd'hui : ce que rien ne couvre.
    assert result.shortfall[0] == pytest.approx(50_000)


def test_reste_a_charge_en_euros_d_aujourd_hui_apres_l_immobilier(rules) -> None:
    result = transmission(
        terminal_value={}, exit_tax={}, net_terminal=np.array([-300_000.0, 50_000.0]),
        premiums_by_year={}, existing_premiums={}, price_index=np.array([2.0, 2.0]),
        age=40, children=2, rules=rules, real_estate=np.array([100_000.0, 0.0]),
    )
    assert result.shortfall.tolist() == [pytest.approx(100_000), 0.0]


def test_bien_immobilier_paie_la_dette_des_placements(rules) -> None:
    """−100 000 € de placements, 700 000 € de maison : 600 000 € transmis."""
    result = transmission(
        terminal_value={}, exit_tax={}, net_terminal=np.array([-100_000.0]),
        premiums_by_year={}, existing_premiums={}, price_index=np.array([1.0]),
        age=40, children=2, rules=rules, real_estate=np.array([700_000.0]),
    )
    assert result.gross_per_child[0] == pytest.approx(300_000)
    assert result.exhausted[0]
    assert result.shortfall[0] == 0


# Âge de décès tiré dans chaque scénario (avenant ADR 0007 du 2026-12-13).

def _simulated_plan():
    from tests.test_tranche_simulation import _plan_with_withdrawals
    return _plan_with_withdrawals()


def _at_death(plan, rules, years, **kwargs):
    index = np.ones(plan.value_paths.shape)
    return transmission_at_death_years(
        state_at=plan.state_at, death_years=np.asarray(years), price_index=index,
        existing_premiums={AV: 7_000.0}, age=40, children=2, rules=rules, **kwargs,
    )


def test_deces_a_l_horizon_comme_la_transmission_du_plan(rules) -> None:
    plan = _simulated_plan()
    n, horizon = plan.value_paths.shape[0], plan.value_paths.shape[1] - 1
    draw = _at_death(plan, rules, [horizon] * n, net_terminal=plan.net_terminal,
                     exit_tax=plan.exit_tax)
    direct = transmission(
        terminal_value=plan.terminal_value, exit_tax=plan.exit_tax,
        net_terminal=plan.net_terminal, premiums_by_year=plan.premiums_by_year,
        terminal_basis=plan.terminal_basis, existing_premiums={AV: 7_000.0},
        price_index=np.ones(n), age=40, children=2, rules=rules,
    )
    assert not draw.outlived.any()
    np.testing.assert_allclose(draw.transmission.net_per_child, direct.net_per_child)


def test_deces_tire_annee_par_annee_dans_l_ordre_des_scenarios(rules) -> None:
    plan = _simulated_plan()
    n, horizon = plan.value_paths.shape[0], plan.value_paths.shape[1] - 1
    years = np.arange(n) % horizon  # avant l'horizon, plusieurs années mêlées
    draw = _at_death(plan, rules, years)
    for k in (0, 1, n - 1):
        state = plan.state_at(int(years[k]))
        alone = transmission(
            terminal_value={w: v[[k]] for w, v in state.value.items()}, exit_tax={},
            net_terminal=state.total[[k]],
            premiums_by_year={w: p[[k]] for w, p in state.premiums_by_year.items()},
            existing_premiums={AV: 7_000.0}, price_index=np.ones(1), age=40, children=2,
            rules=rules,
        )
        assert draw.transmission.net_per_child[k] == pytest.approx(alone.net_per_child[0])


def test_vie_plus_longue_que_le_plan_non_comptee(rules) -> None:
    plan = _simulated_plan()
    n, horizon = plan.value_paths.shape[0], plan.value_paths.shape[1] - 1
    years = np.where(np.arange(n) % 4 == 0, horizon + 3, horizon - 1)
    draw = _at_death(plan, rules, years)
    assert draw.outlived_share == pytest.approx(np.mean(np.arange(n) % 4 == 0))
    assert draw.transmission.net_per_child.size == int((~draw.outlived).sum())
    assert _at_death(plan, rules, [horizon + 1] * n).transmission is None


def test_deces_tire_saisies_refusees(rules) -> None:
    plan = _simulated_plan()
    with pytest.raises(ValueError, match="une par scénario"):
        _at_death(plan, rules, [1, 2])
    with pytest.raises(ValueError, match="négative"):
        _at_death(plan, rules, [-1] * plan.value_paths.shape[0])


def test_un_patrimoine_deficitaire_ne_transmet_pas_son_assurance_vie(rules) -> None:
    """
    300 000 € d'assurance-vie, −500 000 € sur les autres placements, maison de
    100 000 € : le foyer doit 100 000 € de plus qu'il n'a. L'assurance-vie aurait
    payé ses dépenses : rien n'est transmis, et le reste à charge vaut 100 000 €.
    """
    premiums = np.zeros(41)
    premiums[0] = 200_000
    result = transmission(
        terminal_value={AV: np.array([300_000.0])}, exit_tax={},
        net_terminal=np.array([-200_000.0]),
        premiums_by_year={AV: np.array([premiums])}, existing_premiums={AV: 0.0},
        price_index=np.array([1.0]), age=40, children=2, rules=rules,
        real_estate=np.array([100_000.0]),
    )
    assert result.shortfall[0] == pytest.approx(100_000)
    assert result.gross_per_child[0] == 0
    assert result.life_insurance_per_child[0] == 0
    assert result.net_per_child[0] == 0
