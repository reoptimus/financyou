"""
Préférences face au risque (ADR 0006) : questionnaire de loteries et gestion
pilotée du PER, données d'entrée sourcées.
"""

from __future__ import annotations

import json
import math

import pytest

from investment_calculator.modules import risk_preferences
from investment_calculator.modules.risk_preferences import (
    indifference_risk_aversion,
    load_glide_path,
    load_questionnaire,
    long_run_equity_share,
)


@pytest.fixture(scope='module')
def questionnaire():
    return load_questionnaire()


@pytest.fixture(scope='module')
def glide_path():
    return load_glide_path()


def test_les_donnees_non_validees_sont_refusees(tmp_path, monkeypatch) -> None:
    for document_id in ("lottery-bjks-1997", "per-gestion-pilotee-2019"):
        source = risk_preferences.PREFERENCES_DIR / f"{document_id}.json"
        document = json.loads(source.read_text(encoding="utf-8"))
        assert document["validated_by"], f"{document_id} doit être validé"
        document["validated_by"] = None
        (tmp_path / source.name).write_text(json.dumps(document), encoding="utf-8")
    monkeypatch.setattr(risk_preferences, "PREFERENCES_DIR", tmp_path)
    with pytest.raises(ValueError, match="n'est pas validé"):
        load_questionnaire()
    with pytest.raises(ValueError, match="n'est pas validé"):
        load_glide_path()
    assert load_glide_path(allow_unvalidated=True).profile_labels
    monkeypatch.undo()
    with pytest.raises(FileNotFoundError, match="lottery-bjks-1997"):
        load_questionnaire("inconnu")


def test_seuils_d_indifference_crra() -> None:
    # Une réduction de moitié : indifférence à γ = 1 (utilité logarithmique).
    assert indifference_risk_aversion(0.5) == pytest.approx(1.0, abs=1e-6)
    # 0,5·2^(1−γ) + 0,5·(1−x)^(1−γ) = 1 en chaque seuil.
    for cut in (0.1, 0.2, 1 / 3, 0.75):
        gamma = indifference_risk_aversion(cut)
        assert 0.5 * 2 ** (1 - gamma) + 0.5 * (1 - cut) ** (1 - gamma) == pytest.approx(1.0)
    assert indifference_risk_aversion(1 / 3) == pytest.approx(2.0, abs=1e-6)
    with pytest.raises(ValueError, match="entre 0 et 1"):
        indifference_risk_aversion(1.0)


def test_le_questionnaire_classe_chaque_parcours(questionnaire) -> None:
    assert questionnaire.classify([False, False, False]) == 'class_1'
    assert questionnaire.classify([False, False, True]) == 'class_2'
    assert questionnaire.classify([False, True]) == 'class_3'
    assert questionnaire.classify([True, False]) == 'class_4'
    assert questionnaire.classify([True, True, False]) == 'class_5'
    assert questionnaire.classify([True, True, True]) == 'class_6'
    # La plus prudente des classes a la plus forte aversion.
    values = [questionnaire.risk_aversion(a) for a in
              ([False, False, False], [False, False, True], [False, True], [True, False],
               [True, True, False], [True, True, True])]
    assert values == sorted(values, reverse=True)
    with pytest.raises(ValueError, match="inachevé"):
        questionnaire.classify([True])
    with pytest.raises(ValueError, match="s'arrête"):
        questionnaire.classify([True, False, True])


def test_les_classes_ont_des_seuils_emboites(questionnaire) -> None:
    bounds = questionnaire.class_bounds()
    assert bounds['class_1'][0] == pytest.approx(indifference_risk_aversion(0.1))
    assert bounds['class_1'][1] == math.inf
    assert bounds['class_4'] == pytest.approx((1.0, 2.0), abs=1e-6)
    assert bounds['class_6'] == pytest.approx((0.0, indifference_risk_aversion(0.75)))


def test_parts_minimales_de_la_gestion_pilotee(glide_path) -> None:
    share = glide_path.minimum_low_risk_share
    assert [share('prudent', y) for y in (20, 10, 6, 5, 3, 2, 0)] == [
        0.30, 0.60, 0.60, 0.80, 0.80, 0.90, 0.90]
    assert [share('balanced', y) for y in (11, 10, 5, 2)] == [0.0, 0.20, 0.50, 0.70]
    assert [share('dynamic', y) for y in (6, 5, 2)] == [0.0, 0.30, 0.50]
    assert 'av_fonds_euros' in glide_path.low_risk_placements
    assert 'cto_actions' not in glide_path.low_risk_placements
    with pytest.raises(ValueError, match="Profil"):
        share('audacieux', 3)


def test_part_d_actions_de_long_terme() -> None:
    share = long_run_equity_share(5.0, expected_return=0.08, volatility=0.18,
                                  risk_free_rate=0.03)
    assert share == pytest.approx(0.05 / (5 * 0.18 ** 2))
    assert long_run_equity_share(0.5, expected_return=0.08, volatility=0.18,
                                 risk_free_rate=0.03) == 1.0
    with pytest.raises(ValueError, match="strictement"):
        long_run_equity_share(0.0, expected_return=0.08, volatility=0.18, risk_free_rate=0.03)
