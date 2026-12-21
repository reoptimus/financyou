"""
CSP des héritiers (destinées sociales 2024, France portrait social 2025, fiche 11).

Valeurs attendues relues dans le tableur Insee : fils de père cadre, 53,4 %
cadres (ou libéraux) ; fille de mère agricultrice, 7,5 % agricultrices.
"""

from __future__ import annotations

import numpy as np
import pytest

from investment_calculator.modules import heir_mobility as hm


def test_table_rows_sum_to_100():
    df = hm._table(hm.MOBILITY_FILE)
    groups = [c for c in df.columns if c not in ("origin_label", "total")]
    assert ((df[groups].sum(axis=1) - 100).abs() <= 0.25).all()  # arrondis publiés : jusqu'à 100,2


@pytest.mark.parametrize("csp", hm.ORIGIN_ROW)
@pytest.mark.parametrize("sex", ["F", "M"])
def test_distribution_sums_to_one(csp, sex):
    dist = hm.heir_csp_distribution(csp, sex)
    assert set(dist) == set(hm.HEIR_CSP)
    assert sum(dist.values()) == pytest.approx(1.0)


def test_published_cells():
    son = hm.heir_csp_distribution("cadre", "M")
    assert son["cadre"] + son["profession_liberale"] == pytest.approx(0.534, abs=1e-3)
    daughter = hm.heir_csp_distribution("agriculteur", "F")
    assert daughter["agriculteur"] == pytest.approx(0.075, abs=1e-3)


def test_employee_origin_is_weighted_mean():
    # Fils d'ouvrier : cadres = (27,1 × 17,1 + 9,9 × 13,5) / 37,0 = 16,14 %.
    d = hm.heir_csp_distribution("ouvrier", "M")
    assert d["cadre"] + d["profession_liberale"] == pytest.approx(
        (27.1 * 17.1 + 9.9 * 13.5) / 37.0 / 100, abs=1e-3)
    assert hm.heir_csp_distribution("employe", "M") == hm.heir_csp_distribution("ouvrier", "M")


def test_unknown_origin_refused():
    with pytest.raises(KeyError, match="inactif"):
        hm.heir_csp_distribution("inactif", "F")


def test_draw_heir_frequencies():
    rng = np.random.default_rng(42)
    draws = [hm.draw_heir("cadre", rng) for _ in range(4000)]
    sons = [c for s, c in draws if s == "M"]
    assert 0.47 < len(sons) / len(draws) < 0.53
    share = np.mean([c in ("cadre", "profession_liberale") for c in sons])
    assert share == pytest.approx(0.534, abs=0.03)
