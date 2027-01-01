"""Pistes de l'écart des successions (examples/run_bequests.py) : indices et mesure."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("run_bequests",
                                                  ROOT / "examples" / "run_bequests.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_real_housing_growth_matches_insee_series(script):
    # Insee 010567059 (moyennes annuelles 49,1 en 2000, 126,975 en 2025) déflaté par
    # l'IPC 001759970.
    assert script.real_housing_growth(2000, 2025) == pytest.approx(0.0217, abs=2e-4)
    assert script.real_housing_growth(2010, 2025) == pytest.approx(-0.0008, abs=2e-4)


def test_age_wealth_slope_from_patrimoine_2021(script):
    assert script.AGE_WEALTH_SLOPE == pytest.approx(-0.0050, abs=1e-4)


def test_survey_deflator_is_one_today_and_shrinks_with_age(script):
    lags = np.array([0, 10, 20, 40])
    for index in ("ipc", "patrimoine"):
        d = script.survey_deflator(lags, "retraite_cadre", index)
        assert d[0] == pytest.approx(1.0)
        assert np.all(np.diff(d) <= 0)
    # Avant 1990, l'IPC reste à sa valeur de 1990 : effet sous-estimé, déclaré.
    ipc = script.survey_deflator(np.array([34, 40]), "retraite_cadre", "ipc")
    assert ipc[0] == pytest.approx(ipc[1])
    patrimoine = script.survey_deflator(lags, "retraite_cadre", "patrimoine")
    assert patrimoine[2] < script.survey_deflator(lags, "retraite_cadre", "ipc")[2]


def test_real_estate_share_of_retired_cadres(script):
    # Patrimoine 2021 : résidence principale 45,3 % + autre immobilier 17,2 %.
    assert script.real_estate_share("retraite_cadre") == pytest.approx(0.625)


def test_pension_growth_from_drees_2025(script):
    g = script.PENSION_REAL_GROWTH
    # Fiche 04 : −9,2 % et −6,5 % en 25 ans (cas types), −8,1 % en 10 ans.
    assert g["tous_pensions_25ans"]["retraite_cadre"] == pytest.approx(-0.0038, abs=1e-4)
    assert g["tous_pensions_25ans"]["retraite_autre_salarie"] == pytest.approx(-0.0027, abs=1e-4)
    assert g["tous_pensions_2013_2023"]["retraite_cadre"] == pytest.approx(-0.0084, abs=1e-4)
