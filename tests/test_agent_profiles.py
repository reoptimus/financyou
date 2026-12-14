"""Générateur de profils d'agents par CSP : les lois redonnent les valeurs publiées."""

import numpy as np
import pytest

from investment_calculator.modules import agent_profiles as ap

DATA = ap.load_agent_data()


@pytest.mark.parametrize("csp", sorted(ap.CSP_GROUPS))
@pytest.mark.parametrize("kind", ["net", "gross"])
def test_patrimoine_redonne_les_quatre_valeurs_publiees(csp: str, kind: str) -> None:
    """D1, médiane, D9 et moyenne simulés à 2 % près des valeurs de RPM2024-F26."""
    x = ap.sample_wealth(csp, 400_000, np.random.default_rng(42), kind=kind)
    row = DATA.wealth.loc[csp]
    for got, stat in ((np.quantile(x, 0.1), "d1"), (np.median(x), "median"),
                      (np.quantile(x, 0.9), "d9")):
        assert got == pytest.approx(row[f"{kind}_{stat}"], rel=0.02)
    # La moyenne d'une queue de Pareto d'indice proche de 1,4 converge lentement.
    assert x.mean() == pytest.approx(row[f"{kind}_mean"], rel=0.05)


def test_indice_de_pareto_dans_une_plage_plausible() -> None:
    alphas = [ap.pareto_tail_index(c) for c in ap.CSP_GROUPS]
    assert min(alphas) > 1.2
    assert max(alphas) < 3.0


def test_niveau_de_vie_mediane_et_moyenne() -> None:
    x = ap.sample_living_standard("cadre", 400_000, np.random.default_rng(42))
    assert np.median(x) == pytest.approx(41_030, rel=0.01)
    assert x.mean() == pytest.approx(47_870, rel=0.01)


def test_niveau_de_vie_absent_pour_les_retraites() -> None:
    with pytest.raises(ValueError, match="ERFS"):
        ap.sample_living_standard("retraite_cadre", 10, np.random.default_rng(0))


def test_detention_aux_taux_publies() -> None:
    h = ap.sample_holdings("cadre", 200_000, np.random.default_rng(42))
    assert h["life_insurance"].mean() == pytest.approx(0.505, abs=0.005)
    assert h["main_residence"].mean() == pytest.approx(0.692, abs=0.005)


def test_detention_ouvriers_ponderee() -> None:
    """Ouvriers : 8,6 % qualifiés à 45,7 % propriétaires, 3,9 % non qualifiés à 27,3 %."""
    h = ap.sample_holdings("ouvrier", 200_000, np.random.default_rng(42))
    expected = (8.6 * 45.7 + 3.9 * 27.3) / (8.6 + 3.9) / 100
    assert h["main_residence"].mean() == pytest.approx(expected, abs=0.005)


def test_esperance_de_vie_de_la_table() -> None:
    """Le calcul retrouve l'espérance de vie à 35 ans publiée dans la table 2023-2025."""
    for sex in ("f", "m"):
        q = DATA.mortality[f"q_{sex}"].to_numpy() / 100_000
        assert ap._life_expectancy(q, 35) == pytest.approx(DATA.mortality.loc[35, f"e_{sex}"],
                                                           abs=0.02)


@pytest.mark.parametrize("sex", ["F", "M"])
def test_ecart_cadre_ouvrier_reproduit(sex: str) -> None:
    le = DATA.life_expectancy
    recent = le[(le["period"] == "2009-2013") & (le["sex"] == sex)].set_index("csp")["e35"]
    gap = ap._life_expectancy(ap.csp_survival("cadre", sex), 35) - ap._life_expectancy(
        ap.csp_survival("ouvrier", sex), 35)
    assert gap == pytest.approx(recent["cadre"] - recent["ouvrier"], abs=0.02)


def test_csp_inconnue() -> None:
    with pytest.raises(KeyError, match="CSP inconnue"):
        ap.sample_holdings("astronaute", 1, np.random.default_rng(0))


def test_esperance_de_vie_par_csp_et_sexe_inconnu() -> None:
    f = ap.csp_life_expectancy("cadre", "F", 64)
    m = ap.csp_life_expectancy("cadre", "M", 64)
    assert f > m > ap.csp_life_expectancy("ouvrier", "M", 64)
    assert ap.csp_life_expectancy("cadre", "?", 64) == pytest.approx(0.5 * (f + m))
    with pytest.raises(ValueError):
        ap.csp_life_expectancy("cadre", "F", 105)
