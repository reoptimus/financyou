"""Rapport au risque à l'écran (ADR 0006) : questionnaire, curseur expert, profil retraite."""

from __future__ import annotations

import pytest

from web_ui.risk_view import (
    DEFAULT_RISK_AVERSION,
    current_question,
    equity_share_text,
    question_text,
    questionnaire,
    retirement_profile_labels,
    risk_aversion,
)


def test_les_questions_s_enchainent_jusqu_a_la_classe() -> None:
    assert current_question([]) == '1/3'
    assert current_question([True]) == '1/2'
    assert current_question([False]) == '1/5'
    assert current_question([False, False]) == '1/10'
    assert current_question([True, True, True]) is None
    assert current_question([True, False]) is None


def test_question_en_mots() -> None:
    text = question_text('1/3')
    assert "d'un tiers" in text and "{cut}" not in text


def test_provenance_de_l_aversion() -> None:
    assert risk_aversion(None) == (DEFAULT_RISK_AVERSION, 'default')
    # Questionnaire inachevé : la valeur par défaut reste.
    assert risk_aversion({'answers': [True]}) == (DEFAULT_RISK_AVERSION, 'default')
    lam, source = risk_aversion({'answers': [True, True, True]})
    assert source == 'questionnaire'
    assert lam == questionnaire().risk_aversion([True, True, True])
    # Le curseur expert l'emporte sur les réponses.
    assert risk_aversion({'answers': [True, True, True], 'manual': 7.5}) == (7.5, 'expert')


def test_repere_de_merton() -> None:
    # Prime 5 %, volatilité 21,1 % : 0,05 / (2 × 0,211²) = 56 % ; λ = 8 : 14 %.
    assert "56\u00a0%" in equity_share_text(2.0)
    assert "14\u00a0%" in equity_share_text(8.0)


def test_profils_retraite_du_plus_dynamique_au_plus_prudent() -> None:
    assert list(retirement_profile_labels()) == [None, 'dynamic', 'balanced', 'prudent']


@pytest.mark.parametrize('answers', [[True, True, True], [False, False, False]])
def test_classes_extremes(answers) -> None:
    lam, _ = risk_aversion({'answers': answers})
    assert lam in questionnaire().classes.values()
