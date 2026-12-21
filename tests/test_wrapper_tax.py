"""
Étape 1.D.1 : impôt de sortie par enveloppe, calculé à partir du régime.

Les attendus sont recalculés à la main à partir des paramètres du régime (taux,
abattement, seuil) lus dans le fichier, pas recopiés : un changement de
millésime ne casse pas le test, une erreur de formule le casse.
"""

import copy

import numpy as np
import pytest

from investment_calculator.tax_regime import TaxRegime, TaxRegimeError, load_regime
from investment_calculator.wrapper_tax import (
    RealEstateLot,
    annuity_tax,
    liquidation_tax,
    real_estate_liquidation_tax,
)


@pytest.fixture(scope='module')
def regime():
    return load_regime('FR', 2026)


def _rule(regime, wrapper, **context):
    return regime.select_withdrawal_rule(wrapper, **context)


def test_cto_taxes_gain_at_flat_tax(regime):
    res = liquidation_tax(regime, 'cto', contributions=100_000, final_value=[150_000, 80_000],
                          holding_years=10)
    rate = regime.flat_tax_income_rate + regime.social_rate
    assert res.gain.tolist() == [50_000, 0]
    assert res.total_tax[0] == pytest.approx(50_000 * rate)
    # Moins-value imputable (11 de l'article 150-0 D du CGI) : crédit au même taux.
    assert res.total_tax[1] == pytest.approx(-20_000 * rate)
    assert res.net_value.tolist() == pytest.approx([150_000 - 50_000 * rate,
                                                     80_000 + 20_000 * rate])


def test_moins_value_imputable_seulement_ou_le_regime_le_dit(regime):
    # Audit des rendements négatifs (2026-12-17) : le crédit ne vaut que pour une
    # enveloppe dont le régime porte capital_loss_carryforward_years.
    assert regime.wrapper('cto')['capital_loss_carryforward_years'] == 10
    for wrapper in ('pea', 'assurance_vie', 'livret_a'):
        assert 'capital_loss_carryforward_years' not in regime.wrapper(wrapper)
        res = liquidation_tax(regime, wrapper, contributions=100_000, final_value=80_000,
                              holding_years=3)
        assert res.total_tax[0] == 0.0
        assert res.net_value[0] == 80_000


def test_le_credit_rend_l_impot_du_cto_symetrique(regime):
    # Gain et perte de même taille : impôt et crédit s'annulent en moyenne.
    res = liquidation_tax(regime, 'cto', contributions=100.0, final_value=[90.0, 110.0],
                          holding_years=1)
    assert res.total_tax.sum() == pytest.approx(0.0)


def test_pea_after_five_years_pays_only_social(regime):
    res = liquidation_tax(regime, 'pea', contributions=100_000, final_value=150_000,
                          holding_years=6)
    assert res.income_tax[0] == 0.0
    assert res.social_tax[0] == pytest.approx(50_000 * regime.social_rate)


def test_pea_before_five_years_pays_both(regime):
    res = liquidation_tax(regime, 'pea', contributions=100_000, final_value=150_000,
                          holding_years=3)
    rule = _rule(regime, 'pea', holding_years=3)
    assert res.income_tax[0] == pytest.approx(50_000 * rule['income_tax_rate'])
    assert res.social_tax[0] > 0


def test_livret_a_is_exempt(regime):
    res = liquidation_tax(regime, 'livret_a', contributions=20_000, final_value=24_000,
                          holding_years=5)
    assert res.total_tax[0] == 0.0
    assert res.net_value[0] == 24_000


def test_assurance_vie_allowance_and_reduced_rate(regime):
    rule = _rule(regime, 'assurance_vie', holding_years=10, premiums_paid=100_000)
    allowance = rule['allowance']['amount_single']
    res = liquidation_tax(regime, 'assurance_vie', contributions=100_000, final_value=150_000,
                          holding_years=10)
    assert res.income_tax[0] == pytest.approx((50_000 - allowance) * rule['income_tax_rate'])
    assert res.social_tax[0] == pytest.approx(50_000 * regime.reduced_social_rate)


def test_assurance_vie_couple_doubles_the_allowance(regime):
    single = liquidation_tax(regime, 'assurance_vie', contributions=100_000,
                             final_value=150_000, holding_years=10)
    couple = liquidation_tax(regime, 'assurance_vie', contributions=100_000,
                             final_value=150_000, holding_years=10, couple=True)
    rule = _rule(regime, 'assurance_vie', holding_years=10, premiums_paid=100_000)
    extra = rule['allowance']['amount_single'] * rule['income_tax_rate']
    assert single.income_tax[0] - couple.income_tax[0] == pytest.approx(extra)


def test_assurance_vie_premiums_above_threshold_split_the_gain(regime):
    low = _rule(regime, 'assurance_vie', holding_years=10, premiums_paid=1)
    high = _rule(regime, 'assurance_vie', holding_years=10, premiums_paid=10**9)
    threshold = low['when']['premiums_paid']['lte']
    contributions, final = 2 * threshold, 2 * threshold + 100_000
    res = liquidation_tax(regime, 'assurance_vie', contributions=contributions,
                          final_value=final, holding_years=10)
    allowance = low['allowance']['amount_single']
    # moitié de la plus-value sous le seuil (taux réduit), moitié au-delà ; l'abattement
    # s'impute d'abord sur la fraction au taux réduit.
    expected = (50_000 - allowance) * low['income_tax_rate'] + 50_000 * high['income_tax_rate']
    assert res.income_tax[0] == pytest.approx(expected)


def test_assurance_vie_before_eight_years_is_taxed_without_allowance(regime):
    res = liquidation_tax(regime, 'assurance_vie', contributions=100_000, final_value=150_000,
                          holding_years=5)
    rule = _rule(regime, 'assurance_vie', holding_years=5, premiums_paid=100_000)
    assert 'allowance' not in rule
    assert res.income_tax[0] == pytest.approx(50_000 * rule['income_tax_rate'])


@pytest.mark.parametrize('wrapper', ['per', 'immobilier_direct'])
def test_unsupported_wrappers_are_refused_explicitly(regime, wrapper):
    with pytest.raises(NotImplementedError, match=wrapper):
        liquidation_tax(regime, wrapper, contributions=1, final_value=2, holding_years=10)


def test_negative_inputs_are_refused(regime):
    with pytest.raises(ValueError, match='positifs'):
        liquidation_tax(regime, 'cto', contributions=-1, final_value=1, holding_years=1)
    with pytest.raises(ValueError, match='négative'):
        liquidation_tax(regime, 'cto', contributions=1, final_value=-1, holding_years=1)


def test_net_value_never_exceeds_final_value_and_tax_grows_with_gain(regime):
    values = np.linspace(0, 400_000, 81)
    for wrapper in ('cto', 'pea', 'assurance_vie', 'livret_a'):
        res = liquidation_tax(regime, wrapper, contributions=100_000, final_value=values,
                              holding_years=10)
        if wrapper == 'cto':
            # Moins-value imputable : la valeur nette dépasse la valeur sous le prix de revient.
            assert (res.net_value[values >= 100_000] <= values[values >= 100_000] + 1e-9).all()
        else:
            assert (res.net_value <= values + 1e-9).all()
        assert (np.diff(res.total_tax) >= -1e-9).all()
        assert (np.diff(res.net_value) >= -1e-9).all()


# --------------------------------------------------------------------------- #
# Plus-values immobilières : lots, abattements, surtaxe
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("years, income, social", [
    (5, 0.0, 0.0),
    (6, 0.06, 0.0165),
    (21, 0.96, 0.264),
    (22, 1.0, 0.28),
    (23, 1.0, 0.37),
    (30, 1.0, 1.0),
    (6.9, 0.06, 0.0165),
])
def test_abattement_pour_duree_de_detention_suit_le_bofip(regime, years, income, social):
    """BOI-RFPI-PVI-20-20, § 60 et § 70 : seules les années révolues comptent."""
    assert regime.real_estate_holding_allowance(years, against='income_tax') == pytest.approx(
        income
    )
    assert regime.real_estate_holding_allowance(
        years, against='social_contributions'
    ) == pytest.approx(social)


def test_cession_immobiliere_chaque_lot_a_son_abattement(regime):
    rule = _rule(regime, 'immobilier_direct', holding_years=0)
    ir_rate, ps_rate = rule['income_tax_rate'], regime.resolve_social_rate(rule)
    lots = [RealEstateLot(10_000, 20_000.0, 25), RealEstateLot(10_000, 20_000.0, 3)]
    res = real_estate_liquidation_tax(regime, 'immobilier_direct', lots)
    social_25 = 1.0 - regime.real_estate_holding_allowance(25, against='social_contributions')
    # Le lot de 25 ans est exonéré d'impôt sur le revenu ; celui de 3 ans n'a aucun abattement.
    assert res.income_tax[0] == pytest.approx(10_000 * ir_rate)
    assert res.social_tax[0] == pytest.approx(10_000 * ps_rate * (1 + social_25))
    assert res.gain[0] == 20_000
    assert res.net_value[0] == pytest.approx(40_000 - res.total_tax[0])


def test_cession_immobiliere_moins_value_d_un_lot_non_imputee(regime):
    lots = [RealEstateLot(10_000, 15_000.0, 2), RealEstateLot(10_000, 5_000.0, 2)]
    res = real_estate_liquidation_tax(regime, 'immobilier_direct', lots)
    assert res.gain[0] == 5_000


def test_cession_immobiliere_surtaxe_seuil_par_conjoint(regime):
    """BOI-RFPI-TPVIE-20, § 40 : le seuil de 50 000 € s'apprécie par conjoint."""
    rule = _rule(regime, 'immobilier_direct', holding_years=0)
    lots = [RealEstateLot(0, 100_000.0, 1)]
    seul = real_estate_liquidation_tax(regime, 'immobilier_direct', lots)
    couple = real_estate_liquidation_tax(regime, 'immobilier_direct', lots, couple=True)
    assert seul.income_tax[0] == pytest.approx(
        100_000 * rule['income_tax_rate'] + regime.real_estate_surtax_due(100_000)
    )
    assert couple.income_tax[0] == pytest.approx(100_000 * rule['income_tax_rate']), (
        "Pour un couple, chaque conjoint a 50 000 € de plus-value : pas de surtaxe."
    )


def test_cession_immobiliere_par_scenario(regime):
    res = real_estate_liquidation_tax(
        regime, 'immobilier_direct', [RealEstateLot(100_000, np.array([200_000.0, 90_000.0]), 10)]
    )
    assert res.gain.tolist() == [100_000, 0]
    assert res.total_tax[1] == 0.0
    assert res.net_value[1] == 90_000


def test_cession_immobiliere_sans_lot_refusee(regime):
    with pytest.raises(ValueError, match="Aucun lot"):
        real_estate_liquidation_tax(regime, 'immobilier_direct', [])


def test_rachats_etales_un_abattement_par_an(regime):
    # 100 000 € versés, 200 000 € à 10 ans : en dix rachats, chaque année emporte
    # 10 000 € de plus-value, dont l'abattement annuel couvre 4 600 €.
    rule = _rule(regime, 'assurance_vie', holding_years=10, premiums_paid=100_000)
    allowance = rule['allowance']['amount_single']
    res = liquidation_tax(regime, 'assurance_vie', contributions=100_000, final_value=200_000,
                          holding_years=10, withdrawal_years=10)
    assert res.income_tax[0] == pytest.approx(10 * (10_000 - allowance) * rule['income_tax_rate'])
    once = liquidation_tax(regime, 'assurance_vie', contributions=100_000, final_value=200_000,
                           holding_years=10)
    assert res.social_tax[0] == pytest.approx(once.social_tax[0])
    assert res.income_tax[0] < once.income_tax[0]


def test_rachats_etales_franchissent_huit_ans(regime):
    # Sortie à 6 ans en quatre rachats : les deux premiers (6 et 7 ans) au taux d'avant
    # huit ans, sans abattement ; les deux suivants (8 et 9 ans) avec abattement.
    before = _rule(regime, 'assurance_vie', holding_years=6, premiums_paid=100_000)
    after = _rule(regime, 'assurance_vie', holding_years=8, premiums_paid=100_000)
    allowance = after['allowance']['amount_single']
    res = liquidation_tax(regime, 'assurance_vie', contributions=100_000, final_value=140_000,
                          holding_years=6, withdrawal_years=4)
    expected = (2 * 10_000 * before['income_tax_rate']
                + 2 * max(10_000 - allowance, 0.0) * after['income_tax_rate'])
    assert res.income_tax[0] == pytest.approx(expected)


def test_rachats_etales_sans_effet_sur_le_pea(regime):
    once = liquidation_tax(regime, 'pea', contributions=100_000, final_value=150_000,
                           holding_years=6)
    spread = liquidation_tax(regime, 'pea', contributions=100_000, final_value=150_000,
                             holding_years=6, withdrawal_years=5)
    assert spread.total_tax[0] == pytest.approx(once.total_tax[0])


def test_rachats_etales_nombre_invalide(regime):
    with pytest.raises(ValueError, match="withdrawal_years"):
        liquidation_tax(regime, 'pea', contributions=1.0, final_value=2.0, holding_years=6,
                        withdrawal_years=0)


# --------------------------------------------------------------------------- #
# Sortie en rente du PER
# --------------------------------------------------------------------------- #

@pytest.fixture(scope='module')
def regime_rente_validee(regime):
    """Le régime, avec l'abattement des pensions marqué validé (pour les tests seulement)."""
    document = copy.deepcopy(regime.document)
    document['income_tax']['pension_allowance']['validation'] = {
        'validated_by': 'test', 'validated_on': '2026-12-18'
    }
    return TaxRegime(document=document, source=regime.source)


def _allowance(regime):
    return regime.document['income_tax']['pension_allowance']


def test_rente_refusee_tant_que_l_abattement_n_est_pas_valide(regime):
    document = copy.deepcopy(regime.document)
    document['income_tax']['pension_allowance']['validation'] = {'validated_by': None}
    non_valide = TaxRegime(document=document, source=regime.source)
    with pytest.raises(TaxRegimeError, match='validated_by'):
        annuity_tax(non_valide, 'per', 24_000, age_at_first_payment=64)


def test_abattement_des_pensions_valide_dans_fr_2026(regime):
    assert _allowance(regime)['validation']['validated_by'] == 'SebG'
    res = annuity_tax(regime, 'per', 24_000, age_at_first_payment=64)
    assert res.total_tax[0] == pytest.approx(2_885.60)


def test_rente_imposee_comme_une_pension_et_prelevements_sur_une_fraction(regime_rente_validee):
    """Service-public F36526 : abattement de 10 % ; PS sur 40 % de la rente entre 60 et 69 ans."""
    r = regime_rente_validee
    rule = r.select_withdrawal_rule('per', exit_form='annuity')
    rente = 24_000.0
    taxable = rente - rente * _allowance(r)['rate']
    res = annuity_tax(r, 'per', rente, age_at_first_payment=64)
    assert res.income_tax[0] == pytest.approx(r.income_tax_due(taxable))
    assert res.social_tax[0] == pytest.approx(rente * 0.40 * r.resolve_social_rate(rule))
    # Avant la correction : barème et prélèvements sur toute la rente, sans abattement.
    ancien = r.income_tax_due(rente) + rente * r.resolve_social_rate(rule)
    assert res.total_tax[0] < ancien


@pytest.mark.parametrize('age,share', [(45, 0.70), (49.9, 0.70), (50, 0.50), (59, 0.50),
                                       (60, 0.40), (69.9, 0.40), (70, 0.30), (85, 0.30)])
def test_fraction_soumise_aux_prelevements_selon_l_age(regime_rente_validee, age, share):
    r = regime_rente_validee
    rule = r.select_withdrawal_rule('per', exit_form='annuity')
    res = annuity_tax(r, 'per', 10_000, age_at_first_payment=age)
    assert res.social_tax[0] == pytest.approx(10_000 * share * r.resolve_social_rate(rule))


def test_abattement_minimum_et_plafond(regime_rente_validee):
    r = regime_rente_validee
    section = _allowance(r)
    petite = section['minimum_per_pensioner'] / section['rate'] / 2
    assert r.pension_allowance(petite) == pytest.approx(section['minimum_per_pensioner'])
    assert r.pension_allowance(100.0) == pytest.approx(100.0)
    assert r.pension_allowance(1e6) == pytest.approx(section['maximum_per_household'])
    assert r.pension_allowance(0.0) == 0.0


def test_impot_marginal_avec_d_autres_pensions_deja_au_plafond(regime_rente_validee):
    """L'abattement est déjà épuisé par les autres pensions : la rente est imposée en entier."""
    r = regime_rente_validee
    cap = _allowance(r)['maximum_per_household']
    autres, salaire, rente = 60_000.0, 5_000.0, 12_000.0
    res = annuity_tax(r, 'per', [rente, 0.0], age_at_first_payment=63, other_pensions=autres,
                      other_taxable_income=salaire, shares=2.0)
    avant = salaire + autres - cap
    attendu = r.income_tax_due(avant + rente, shares=2.0) - r.income_tax_due(avant, shares=2.0)
    assert res.income_tax[0] == pytest.approx(attendu)
    assert res.income_tax[1] == pytest.approx(0.0)
    assert res.net_value[1] == pytest.approx(0.0)


def test_rente_negative_refusee(regime_rente_validee):
    with pytest.raises(ValueError, match='positifs'):
        annuity_tax(regime_rente_validee, 'per', -1.0, age_at_first_payment=64)
