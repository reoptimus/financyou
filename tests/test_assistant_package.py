"""Le paquet de l'assistant s'importe sans Streamlit et vise le format de saisie."""

from __future__ import annotations

import subprocess
import sys

from financyou_assistant import DRAFT_FORMAT
from investment_calculator.saisie import FORMAT


def test_le_brouillon_vise_le_format_de_saisie() -> None:
    assert DRAFT_FORMAT == FORMAT


def test_le_paquet_n_importe_pas_streamlit() -> None:
    code = "import sys, financyou_assistant; sys.exit('streamlit' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0
