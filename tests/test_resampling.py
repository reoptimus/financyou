"""Rééchantillonnage de la répartition par durée dans l'application."""

from pathlib import Path

import pytest

from web_ui.pipeline import RESAMPLING_BATCH_SIZE, resampling_batches

APP = str(Path(__file__).parent.parent / "web_ui" / "app_enhanced.py")


def test_paquets_de_cinquante_scenarios():
    assert RESAMPLING_BATCH_SIZE == 50
    assert resampling_batches(1000) == 20
    assert resampling_batches(2000) == 40
    assert resampling_batches(149) == 2


@pytest.mark.parametrize("num_scenarios", [10, 50, 99])
def test_sans_reechantillonnage_sous_deux_paquets(num_scenarios):
    assert resampling_batches(num_scenarios) is None


def test_texte_de_methode():
    from web_ui.app_enhanced import resampling_text

    assert "moyenne de 20 optimisations" in resampling_text(20)
    assert "sans rééchantillonnage" in resampling_text(None)


def test_reglage_par_defaut_mille_scenarios():
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_file(APP, default_timeout=60).run()
    slider = app.slider(key="scenarios_slider")
    assert slider.value == 1000
    assert (slider.min, slider.max) == (100, 2000)
