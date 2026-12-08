"""
Projets en euros d'aujourd'hui (ADR 0005) : leurs montants suivent les prix,
sauf les annuités d'un crédit, fixes à partir de l'achat.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from investment_calculator.modules.household_cash_flow import Project, project_flows
from web_ui.pipeline import build_projects
from web_ui.project_templates import project_row

INFLATION = 0.02
HORIZON = 10


def _studies(**changes: object) -> Project:
    fields: dict = {'name': "Études", 'start_year': 2, 'initial_payment': 8_000.0,
                    'annual_payment': 8_000.0, 'duration_years': 3, 'exit_amount': -1_000.0}
    return Project(**{**fields, **changes})


def test_sans_inflation_les_montants_sont_ceux_saisis() -> None:
    flows = project_flows(_studies(), HORIZON)
    np.testing.assert_allclose(flows[2:6], [8_000.0, 8_000.0, 8_000.0, 7_000.0])


def test_chaque_montant_suit_les_prix_de_son_annee() -> None:
    flows = project_flows(_studies(inflation=INFLATION), HORIZON)
    prices = (1 + INFLATION) ** np.arange(HORIZON + 1)
    np.testing.assert_allclose(flows, project_flows(_studies(), HORIZON) * prices)


def test_les_annuites_d_un_credit_restent_fixes() -> None:
    row = project_row('loan', "Cuisine", {'start': 3, 'principal': 20_000.0, 'rate': 4.0,
                                          'years': 4})
    assert row['fixed_annual_payment'] is True
    (loan,) = build_projects([row])
    nominal = project_flows(replace(loan, inflation=INFLATION), HORIZON)
    # Emprunt de l'année 3 en euros de l'année 3 : annuités fixes ensuite.
    expected = row['annual_payment'] * (1 + INFLATION) ** 3
    np.testing.assert_allclose(nominal[4:8], expected)
    assert nominal[8] == 0.0


def test_un_ancien_projet_a_credit_garde_des_annuites_fixes() -> None:
    # Saisie enregistrée avant le champ fixed_annual_payment : le modèle suffit.
    row = {'name': "Cuisine", 'start_year': 1, 'initial_payment': 0.0,
           'annual_payment': 5_000.0, 'duration_years': 2, 'resale': 0.0, 'template': 'loan'}
    (loan,) = build_projects([row])
    assert loan.fixed_annual_payment
    (free,) = build_projects([{**row, 'template': 'custom'}])
    assert not free.fixed_annual_payment


def test_une_inflation_invalide_est_refusee() -> None:
    with pytest.raises(ValueError, match="supérieur à −100 %"):
        _studies(inflation=float('inf'))
