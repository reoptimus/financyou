"""
GSE++ : rendements nets de frais et d'impôts, par scénario, horizon et placement.
Les cas sont recalculés à la main à partir du régime fr-2026.
"""

from __future__ import annotations

import copy

import numpy as np
import pandas as pd
import pytest

from investment_calculator.market_assumptions import load_market_assumptions
from investment_calculator.modules.net_returns import (
    TaxProfile,
    build_net_returns,
    net_return_moments,
)
from investment_calculator.modules.placements import UnsourcedValueError
from investment_calculator.placement_catalog import PlacementCatalog, load_placement_catalog

FR_2026 = load_placement_catalog("fr-2026")
PS = FR_2026.regime.social_rate          # prélèvements sociaux du régime, taux général
PS_AV = FR_2026.regime.reduced_social_rate  # assurance-vie : taux maintenu par la LFSS 2026
PFU_IR = FR_2026.regime.flat_tax_income_rate


def _catalog(entry: float = 0.0, annual: float = 0.0) -> PlacementCatalog:
    """Le catalogue fr-2026 avec des frais connus partout (valeurs de test)."""
    document = copy.deepcopy(FR_2026.document)
    for placement in document["placements"]:
        placement["fees"] = {"entry_rate": entry, "annual_rate": annual}
    return PlacementCatalog(document=document, source=FR_2026.source, regime=FR_2026.regime)


def _gross(column: str, paths: list[list[float]]) -> pd.DataFrame:
    rows = [
        (f"s{s}", float(t + 1), r) for s, path in enumerate(paths) for t, r in enumerate(path)
    ]
    frame = pd.DataFrame(rows, columns=["scenario_id", "time_period", column])
    return frame.set_index(["scenario_id", "time_period"])


PROFILE = TaxProfile(invested_amount=10_000.0)


def test_pea_apres_cinq_ans_seuls_les_prelevements_sociaux() -> None:
    gross = _gross("pea_actions", [[0.10] * 6])
    net = build_net_returns(gross, _catalog(), PROFILE, [6])
    multiple = 1.10 ** 6
    # Formule Ra du R pour le PEA, frais nuls : 1 + (R - 1)(1 - CS).
    assert net.multiples[0, 0, 0] == pytest.approx(1 + (multiple - 1) * (1 - PS))


def test_pea_avant_cinq_ans_impot_et_prelevements() -> None:
    gross = _gross("pea_actions", [[0.10] * 6])
    net = build_net_returns(gross, _catalog(), PROFILE, [3])
    multiple = 1.10 ** 3
    assert net.multiples[0, 0, 0] == pytest.approx(1 + (multiple - 1) * (1 - 0.128 - PS))


def test_anciennete_d_un_pea_deja_ouvert() -> None:
    gross = _gross("pea_actions", [[0.10] * 6])
    profile = TaxProfile(invested_amount=10_000.0, wrapper_seniority={"pea": 4})
    net = build_net_returns(gross, _catalog(), profile, [3])
    assert net.multiples[0, 0, 0] == pytest.approx(1 + (1.10 ** 3 - 1) * (1 - PS))


def test_une_perte_ne_donne_aucun_credit_d_impot() -> None:
    gross = _gross("pea_actions", [[-0.20, 0.05, 0.0]])
    net = build_net_returns(gross, _catalog(), PROFILE, [3])
    assert net.multiples[0, 0, 0] == pytest.approx(0.80 * 1.05)


def test_assurance_vie_huit_ans_abattement() -> None:
    # 10 000 € à 3 % pendant 8 ans : plus-value 2 668 € < abattement 4 600 €.
    gross = _gross("av_uc_actions", [[0.03] * 8])
    net = build_net_returns(gross, _catalog(), PROFILE, [8])
    gain = 1.03 ** 8 - 1
    assert net.multiples[0, 0, 0] == pytest.approx(1 + gain * (1 - PS_AV))


def test_cto_dividendes_imposes_chaque_annee() -> None:
    gross = _gross("cto_actions", [[0.06, 0.06]])
    net = build_net_returns(gross, _catalog(), PROFILE, [2])
    d = load_market_assumptions().dividend_yield
    rate = PFU_IR + PS
    value, basis = 1.0, 1.0
    for _ in range(2):
        tax = value * d * rate
        basis += value * d - tax
        value = value * 1.06 - tax
    expected = value - (value - basis) * rate
    assert net.multiples[0, 0, 0] == pytest.approx(expected)


def test_cto_obligations_fonds_de_capitalisation_impose_a_la_sortie() -> None:
    """
    Régression : les obligations du CTO voyaient toute la part positive de
    leur rendement imposée chaque année comme un coupon. En fonds de
    capitalisation, seule la plus-value finale est imposée, une fois.
    """
    gross = _gross("cto_obligations", [[0.04, -0.02, 0.05]])
    net = build_net_returns(gross, _catalog(), PROFILE, [3])
    value = 1.04 * 0.98 * 1.05
    expected = value - (value - 1.0) * (PFU_IR + PS)
    assert net.multiples[0, 0, 0] == pytest.approx(expected)


def test_livret_a_sans_impot() -> None:
    gross = _gross("livret_a", [[0.015] * 4])
    net = build_net_returns(gross, FR_2026, PROFILE, [4])
    assert net.multiples[0, 0, 0] == pytest.approx(1.015 ** 4)


def test_frais_d_entree_preleves_sur_le_versement() -> None:
    gross = _gross("livret_a", [[0.0] * 2])
    net = build_net_returns(gross, _catalog(entry=0.02), PROFILE, [2])
    assert net.multiples[0, 0, 0] == pytest.approx(0.98)


def test_frais_d_entree_non_sources_refuses() -> None:
    gross = _gross("pea_actions", [[0.1, 0.1]])
    document = copy.deepcopy(FR_2026.document)
    document["placements"][2]["fees"]["entry_rate"] = None  # pea_actions
    catalog = PlacementCatalog(document=document, source=FR_2026.source, regime=FR_2026.regime)
    with pytest.raises(UnsourcedValueError, match="entry_rate"):
        build_net_returns(gross, catalog, PROFILE, [2])


def test_horizon_hors_des_scenarios_refuse() -> None:
    gross = _gross("livret_a", [[0.01] * 3])
    with pytest.raises(ValueError, match="entre 1 et 3"):
        build_net_returns(gross, FR_2026, PROFILE, [4])


def test_montant_nul_refuse() -> None:
    with pytest.raises(ValueError, match="strictement positif"):
        TaxProfile(invested_amount=0.0)


def test_moments_sur_les_scenarios() -> None:
    paths = [[0.10] * 6, [0.0] * 6, [-0.05] * 6]
    gross = _gross("pea_actions", paths).join(_gross("livret_a", [[0.015] * 6] * 3))
    net = build_net_returns(gross, _catalog(), PROFILE, [6])
    mean, cov = net_return_moments(net, 6)
    annual = net.annualized(6)
    assert list(mean.index) == ["pea_actions", "livret_a"]
    assert mean["livret_a"] == pytest.approx(0.015)
    assert cov.loc["livret_a", "livret_a"] == pytest.approx(0.0)
    np.testing.assert_allclose(cov.to_numpy(), annual.cov().to_numpy())
    assert annual.loc["s2", "pea_actions"] == pytest.approx(0.95 - 1)


def test_sur_les_vrais_scenarios_l_impot_reduit_moyenne_et_volatilite() -> None:
    from investment_calculator.modules.placements import build_gross_placements
    from investment_calculator.modules.scenario_generator import ScenarioGenerator

    scenarios = ScenarioGenerator(random_seed=42).generate(
        {"num_scenarios": 300, "time_horizon": 10, "timestep": 1.0, "use_stochastic": False}
    )["scenarios"]
    catalog = _catalog()
    gross = build_gross_placements(scenarios, catalog, ["av_uc_actions"])
    net = build_net_returns(gross, catalog, PROFILE, [10])
    after = net.annualized(10)["av_uc_actions"]
    before = gross["av_uc_actions"].groupby(level=0).apply(lambda r: (1 + r).prod() ** 0.1 - 1)
    assert after.mean() < before.mean()
    assert after.std() < before.std()


def test_impot_paye_pea_egal_ecart_au_brut() -> None:
    """Sans frais ni impôt annuel, l'impôt payé est la valeur brute moins la valeur nette."""
    gross = _gross("pea_actions", [[0.10] * 6])
    net = build_net_returns(gross, _catalog(), PROFILE, [3, 6])
    assert net.taxes_paid is not None
    for h_index, horizon in enumerate((3, 6)):
        brut = 1.10 ** horizon
        assert net.taxes_paid[0, h_index, 0] == pytest.approx(brut - net.multiples[0, h_index, 0])


def test_impot_paye_cto_dividendes_annuels_et_sortie() -> None:
    """CTO : l'impôt sur les dividendes de chaque année s'ajoute à l'impôt de sortie."""
    gross = _gross("cto_actions", [[0.06, 0.06]])
    net = build_net_returns(gross, _catalog(), PROFILE, [2])
    d = load_market_assumptions().dividend_yield
    rate = PFU_IR + PS
    value, basis, paid = 1.0, 1.0, 0.0
    for _ in range(2):
        tax = value * d * rate
        paid += tax
        basis += value * d - tax
        value = value * 1.06 - tax
    assert net.taxes_paid is not None
    assert net.taxes_paid[0, 0, 0] == pytest.approx(paid + (value - basis) * rate)


def test_livret_a_aucun_impot_paye() -> None:
    gross = _gross("livret_a", [[0.015] * 4])
    net = build_net_returns(gross, FR_2026, PROFILE, [4])
    assert net.taxes_paid is not None
    assert net.taxes_paid[0, 0, 0] == 0.0


def test_montant_par_enveloppe_fixe_l_abattement() -> None:
    # 100 000 € à 3 % pendant 8 ans : plus-value de 26 677 €, au-delà de l'abattement.
    # Évaluée à 10 000 € réellement placés en AV, l'abattement couvre toute la plus-value.
    gross = _gross("av_uc_actions", [[0.03] * 8])
    whole = build_net_returns(gross, _catalog(), TaxProfile(invested_amount=100_000.0), [8])
    scaled = build_net_returns(
        gross, _catalog(),
        TaxProfile(invested_amount=100_000.0, wrapper_amounts={"assurance_vie": 10_000.0}), [8])
    gain = 1.03 ** 8 - 1
    assert scaled.multiples[0, 0, 0] == pytest.approx(1 + gain * (1 - PS_AV))
    assert whole.multiples[0, 0, 0] < scaled.multiples[0, 0, 0]


def test_montant_par_enveloppe_sans_effet_sur_le_pea() -> None:
    gross = _gross("pea_actions", [[0.05] * 10])
    whole = build_net_returns(gross, _catalog(), TaxProfile(invested_amount=100_000.0), [10])
    scaled = build_net_returns(
        gross, _catalog(),
        TaxProfile(invested_amount=100_000.0, wrapper_amounts={"pea": 1_000.0},
                   withdrawal_years=5), [10])
    assert scaled.multiples[0, 0, 0] == pytest.approx(whole.multiples[0, 0, 0])


@pytest.mark.parametrize("kwargs", [{"wrapper_amounts": {"assurance_vie": 0.0}},
                                    {"withdrawal_years": 0}])
def test_profil_echelle_invalide(kwargs) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ValueError):
        TaxProfile(invested_amount=1.0, **kwargs)
