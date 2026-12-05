"""Mode expert : frontière efficiente d'une durée et répartition retenue."""

from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from investment_calculator.modules.net_returns import net_return_moments
from investment_calculator.placement_catalog import load_placement_catalog
from web_ui.app_enhanced import (
    EXAMPLE_INPUTS,
    frontier_chart,
    placement_points,
    portfolio_point,
)
from web_ui.pipeline import build_profile_config, build_projects, run_projection
from web_ui.saved_inputs import load_inputs

APP = str(Path(__file__).parent.parent / "web_ui" / "app_enhanced.py")


@pytest.fixture(scope="module")
def plan():
    example = load_inputs(EXAMPLE_INPUTS.read_text(encoding="utf-8"))
    income = sum(e["taxable_income"] for e in example["budget"]["earners"])
    results = run_projection(
        build_profile_config({**example["form"], "annual_income": income,
                              "holdings": example["holdings"]}),
        num_scenarios=200, catalog_id="fr-2026", risk_aversion=5.0, couple=True,
        projects=build_projects(example["projects"]),
        available_savings=example["available_savings"],
        budget={**example["budget"], "loans": [], "properties": [], "work_changes": [],
                "rental_regime": "micro_foncier"},
    )
    return results["plan"]


def test_le_plan_garde_les_entrees_de_l_optimisation(plan) -> None:
    assert plan["net_returns"].horizons
    assert plan["weight_constraints"] is not None


def test_un_placement_seul_tombe_sur_son_point(plan) -> None:
    net = plan["net_returns"]
    horizon = int(plan["weights_by_horizon"].columns[0])
    mean, cov = net_return_moments(net, horizon)
    first = mean.index[0]
    weights = pd.Series(0.0, index=mean.index)
    weights[first] = 1.0
    expected, volatility = portfolio_point(net, horizon, weights)
    assert expected == pytest.approx(mean[first])
    assert volatility == pytest.approx(cov.loc[first, first] ** 0.5)
    points = placement_points(net, horizon, load_placement_catalog("fr-2026"))
    assert points.loc[0, "return"] == pytest.approx(mean[first])


def test_le_graphique_marque_votre_repartition() -> None:
    frontier = pd.DataFrame({"return": [0.02, 0.04], "volatility": [0.01, 0.03]})
    placements = pd.DataFrame({"label": ["Livret A"], "return": [0.03], "volatility": [0.003]})
    fig = frontier_chart(frontier, (0.035, 0.025), placements)
    assert [t.name for t in fig.data] == ["Frontière efficiente", "Placements seuls",
                                          "Votre répartition"]
    assert fig.data[2].x[0] == pytest.approx(2.5) and fig.data[2].y[0] == pytest.approx(3.5)


def test_le_mode_expert_est_dans_methode_et_limites() -> None:
    app = AppTest.from_file(APP, default_timeout=300).run()
    next(b for b in app.button if b.label == "Essayer avec un exemple").click().run()
    assert not app.exception
    assert any(e.label == "Mode expert : frontière efficiente par durée" for e in app.expander)
    assert any("Votre répartition à" in c.value for c in app.caption)


def test_la_frontiere_va_jusqu_au_rendement_de_votre_repartition(plan) -> None:
    """Avant : le point de rendement maximal était omis, la frontière s'arrêtait sous
    la répartition retenue."""
    from investment_calculator.modules.placement_optimizer import efficient_frontier

    net, constraints = plan["net_returns"], plan["weight_constraints"]
    for horizon in plan["weights_by_horizon"].columns:
        frontier = efficient_frontier(net, int(horizon), constraints, n_points=20)
        chosen, _ = portfolio_point(net, int(horizon), plan["weights_by_horizon"][horizon])
        assert frontier["return"].max() >= chosen - 1e-9
