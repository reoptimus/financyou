"""
Données publiques des agents par CSP (market_data/insee/agents) : les CSV
recopient bien les valeurs publiées et restent cohérents.
"""

from pathlib import Path

import pandas as pd
import pytest

DATA = Path(__file__).resolve().parent.parent / "market_data" / "insee" / "agents"


def _read(name: str) -> pd.DataFrame:
    return pd.read_csv(DATA / name)


def test_patrimoine_valeurs_publiees() -> None:
    """Valeurs lues dans RPM2024-F26 (cadres, ensemble)."""
    df = _read("patrimoine_csp_2021.csv").set_index("csp")
    assert df.loc["cadre", "gross_mean"] == 512_300
    assert df.loc["cadre", "gross_d1"] == 23_800
    assert df.loc["cadre", "net_median"] == 247_000
    assert df.loc["ensemble", "gross_median"] == 177_200
    assert df.loc["ensemble", "net_d9"] == 633_200
    assert len(df) == 12


@pytest.mark.parametrize("kind", ["gross", "net"])
def test_patrimoine_quantiles_ordonnes(kind: str) -> None:
    df = _read("patrimoine_csp_2021.csv")
    assert (df[f"{kind}_d1"] < df[f"{kind}_median"]).all()
    assert (df[f"{kind}_median"] < df[f"{kind}_d9"]).all()
    assert (df[f"{kind}_median"] < df[f"{kind}_mean"]).all()


def test_detention_actifs() -> None:
    df = _read("detention_actifs_csp_2021.csv").set_index("csp")
    assert df.loc["cadre", "life_insurance"] == 50.5
    assert df.loc["employe", "main_residence"] == 36.4
    assert df.drop(columns="label").ge(0).all().all()
    assert df.drop(columns="label").le(100).all().all()
    # Répartition des ménages : 99 %, le reste est hors CSP déterminable
    # (note 4 de la figure 1 de l'IP1899).
    assert 98.5 < df["share_households"].sum() <= 100


def test_niveau_de_vie_2024() -> None:
    df = _read("niveau_vie_csp_2024.csv").set_index("csp")
    assert df.loc["cadre", "median"] == 41_030
    assert df.loc["ouvrier", "mean"] == 25_600
    assert (df["median"] < df["mean"]).all()


def test_mortalite_2023_2025() -> None:
    df = _read("mortalite_triennale_2023_2025.csv")
    assert df["age"].tolist() == list(range(len(df)))
    assert df.loc[0, "survivors_all"] == 100_000
    assert df.loc[0, "q_m"] == 449
    for sex in ("all", "f", "m"):
        assert df[f"survivors_{sex}"].is_monotonic_decreasing
        assert df[f"q_{sex}"].between(0, 100_000).all()
    assert df.loc[0, "e_f"] > df.loc[0, "e_m"]


def test_esperance_vie_csp() -> None:
    df = _read("esperance_vie_35_csp.csv")
    recent = df[df["period"] == "2009-2013"].set_index(["sex", "csp"])["e35"]
    assert recent[("M", "cadre")] == 49.0
    assert recent[("M", "ouvrier")] == 42.6
    assert recent[("F", "cadre")] == 53.0
    assert len(df) == 2 * 5 * 8


def test_taux_remplacement() -> None:
    df = _read("taux_remplacement_salaire_eir2012.csv")
    assert len(df) == 14
    assert df.loc[df["wage_band"] == "> 4 000", "men_all"].item() == 59.9
    rates = df[["men_all", "men_full", "women_all", "women_full"]]
    # Seule case non publiée : hommes sous 1 000 euros (effectif trop faible).
    assert rates.isna().sum().sum() == 2
    assert rates.stack().dropna().between(0, 120).all()
