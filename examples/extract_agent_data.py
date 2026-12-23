"""
Extrait les tableaux publics Insee et DREES qui calibrent les agents par
catégorie socioprofessionnelle, et les écrit en CSV dans
``market_data/insee/agents/``.

Les fichiers sources ne sont pas dans le dépôt : on les télécharge sur
insee.fr et drees.solidarites-sante.gouv.fr (liens dans
``market_data/insee/agents/README.md``), on les place dans un dossier sous
leur nom d'origine, puis :

    python examples/extract_agent_data.py DOSSIER_DES_SOURCES

Les fichiers .xls (IP1584, ER926, IF25) se lisent avec ``xlrd`` :
``pip install "xlrd>=2.0.1,<3"``.

Aucune valeur n'est modifiée : le script recopie les cellules publiées et
ajoute seulement une clé ``csp`` stable à côté du libellé d'origine.
"""

from __future__ import annotations

import re
import sys
import zipfile
from pathlib import Path

import pandas as pd

OUT = Path(__file__).resolve().parent.parent / "market_data" / "insee" / "agents"

# Libellé Insee -> clé stable. Les libellés sont recopiés tels que publiés.
CSP_KEYS = {
    "Agriculteur": "agriculteur",
    "Artisan, commerçant, chef d'entreprise": "artisan_commercant",
    "Profession libérale": "profession_liberale",
    "Cadre": "cadre",
    "Profession intermédiaire": "profession_intermediaire",
    "Employé": "employe",
    "Ouvrier (qualifié et non qualifié)": "ouvrier",
    "Ouvrier": "ouvrier",
    "Ouvrier qualifié": "ouvrier_qualifie",
    "Ouvrier non qualifié": "ouvrier_non_qualifie",
    "Retraité ancien agriculteur, artisan, commerçant, chef d'entreprise":
        "retraite_independant",
    "Retraité ancien cadre ou prof. libérale": "retraite_cadre",
    "Retraité ancien cadre ou profession libérale": "retraite_cadre",
    "Retraité ancien autre salarié": "retraite_autre_salarie",
    "Autre inactif n’ayant jamais travaillé": "inactif",
    "Ensemble": "ensemble",
    "Inactif non retraité": "inactif_non_retraite",
    "Agriculteurs, artisans, commerçants, chefs d'entreprise": "independant",
    "Cadres et professions intellectuelles supérieures (A)": "cadre",
    "Cadres et professions intellectuelles supérieures": "cadre",
    "Professions intermédiaires": "profession_intermediaire",
    "Employés": "employe",
    "Ouvriers (B)": "ouvrier",
    "Ouvriers": "ouvrier",
    "Ensemble des actifs ayant déjà travaillé": "ensemble_actifs",
}


def _key(label: str) -> str:
    label = " ".join(str(label).split())
    if label not in CSP_KEYS:
        raise KeyError(
            f"Libellé inconnu « {label} » : le fichier source a changé, ajoutez-le à CSP_KEYS "
            "après avoir vérifié qu'il désigne bien la même catégorie."
        )
    return CSP_KEYS[label]


def _rows(df: pd.DataFrame, first: int, last: int) -> pd.DataFrame:
    """Lignes ``first`` à ``last`` incluses, libellé en colonne 0."""
    block = df.iloc[first:last + 1].copy()
    block.insert(0, "csp", [_key(v) for v in block.iloc[:, 0]])
    return block.rename(columns={0: "label"})


def wealth(src: Path) -> None:
    """RPM2024-F26 : patrimoine brut et net par catégorie, début 2021."""
    cols = ["mean", "d1", "median", "d9"]
    gross = pd.read_excel(src / "RPM2024-F26.xlsx", "Tableau complémentaire 1", header=None)
    net = pd.read_excel(src / "RPM2024-F26.xlsx", "Tableau complémentaire 2", header=None)
    g = _rows(gross, 3, 14).set_axis(["csp", "label", *cols], axis=1)
    n = _rows(net, 16, 27).set_axis(["csp", "label", *cols], axis=1)
    if list(g["csp"]) != list(n["csp"]):
        raise ValueError("Les catégories du brut et du net ne sont plus alignées : revoir les "
                         "numéros de lignes de RPM2024-F26.")
    out = g[["csp", "label"]].copy()
    for c in cols:
        out[f"gross_{c}"] = g[c].astype(int).to_numpy()
        out[f"net_{c}"] = n[c].astype(int).to_numpy()
    out.to_csv(OUT / "patrimoine_csp_2021.csv", index=False)


def holdings(src: Path) -> None:
    """IP1899, figure 1 : taux de détention des actifs par catégorie, début 2021."""
    df = pd.read_excel(src / "ip1899.xlsx", "Figure 1", header=None)
    names = ["share_households", "main_residence", "other_dwelling", "real_estate",
             "tax_free_passbook", "taxed_passbook", "housing_savings", "life_insurance",
             "retirement_savings", "securities", "employee_savings", "financial",
             "professional"]
    _rows(df, 13, 24).set_axis(["csp", "label", *names], axis=1).to_csv(
        OUT / "detention_actifs_csp_2021.csv", index=False)


def living_standard(src: Path) -> None:
    """Niveau de vie médian et moyen par catégorie agrégée, 2024 (ERFS)."""
    rows = []
    for sheet, stat in (("Figure 1", "median"), ("Figure 2", "mean")):
        df = pd.read_excel(src / "reve-niv-vie-csp.xlsx", sheet, header=None)
        year_col = [j for j in range(df.shape[1]) if str(df.iat[3, j]).startswith("2024")]
        if len(year_col) != 1:
            raise ValueError(f"Colonne 2024 introuvable dans « {sheet} ».")
        for i in range(4, 10):
            rows.append((_key(df.iat[i, 0]), stat, int(df.iat[i, year_col[0]])))
    out = pd.DataFrame(rows, columns=["csp", "stat", "value"]).pivot(
        index="csp", columns="stat", values="value").reset_index()
    out[["csp", "median", "mean"]].to_csv(OUT / "niveau_vie_csp_2024.csv", index=False)


def life_expectancy(src: Path) -> None:
    """IP1584, figure 1 : espérance de vie à 35 ans par catégorie et sexe."""
    df = pd.read_excel(src / "ip1584.xls", "Figure 1", header=None)
    labels = [str(v) for v in df.iloc[2, 1:9]]
    rows = []
    for sex, first in (("M", 4), ("F", 11)):
        for i in range(first, first + 5):
            for j, label in enumerate(labels, start=1):
                rows.append((_key(label), label, sex, df.iat[i, 0], float(df.iat[i, j])))
    pd.DataFrame(rows, columns=["csp", "label", "sex", "period", "e35"]).to_csv(
        OUT / "esperance_vie_35_csp.csv", index=False)


def mortality(src: Path, sheet_name: str = "2025") -> None:
    """
    DEC6 : table de mortalité triennale France, années 2023 à 2025 (feuille
    « 2025 »). Le classeur publié a une définition de feuille qu'openpyxl
    rejette ; on lit donc directement le XML.
    """
    path = src / "6_FR_Table_mortalite_triennale.xlsx"
    with zipfile.ZipFile(path) as z:
        book = z.read("xl/workbook.xml").decode()
        rels = z.read("xl/_rels/workbook.xml.rels").decode()
        rid = re.search(rf'<sheet name="{sheet_name}"[^>]*r:id="(rId\d+)"', book)
        if rid is None:
            raise ValueError(f"Feuille « {sheet_name} » absente de {path.name}.")
        rel = re.search(rf'<Relationship[^>]*Id="{rid.group(1)}"[^>]*>', rels)
        assert rel is not None
        target = re.search(r'Target="([^"]+)"', rel.group(0))
        assert target is not None
        sheet = z.read("xl/" + target.group(1).lstrip("/").removeprefix("xl/")).decode()
        strings = [re.sub("<[^>]+>", "", s) for s in
                   re.findall(r"<si>(.*?)</si>", z.read("xl/sharedStrings.xml").decode(), re.S)]
    table = []
    for row in re.findall(r"<row [^>]*>(.*?)</row>", sheet, re.S):
        cells = []
        for attrs, body in re.findall(r"<c ([^>]*?)(?:/>|>(.*?)</c>)", row, re.S):
            v = re.search(r"<v>(.*?)</v>", body or "")
            if v:
                cells.append(strings[int(v.group(1))] if 't="s"' in attrs else v.group(1))
        table.append(cells)
    title = table[0][0].strip()
    if "2023 à 2025" not in title:
        raise ValueError(f"Titre inattendu « {title} » : ce n'est pas la table 2023-2025.")
    rows = [r for r in table if len(r) == 10 and r[0].strip().isdigit()]
    cols = ["age", "survivors_all", "q_all", "e_all", "survivors_f", "q_f", "e_f",
            "survivors_m", "q_m", "e_m"]
    out = pd.DataFrame(rows, columns=cols)
    out["age"] = out["age"].str.strip().astype(int)
    for c in cols[1:]:
        out[c] = pd.to_numeric(out[c]).round(4)
    out.to_csv(OUT / "mortalite_triennale_2023_2025.csv", index=False)


def replacement_rates(src: Path) -> None:
    """ER926, graphique 3 : taux de remplacement médian par tranche de salaire."""
    df = pd.read_excel(src / "er926.xls", "Grah3", header=None)
    cols = ["men_all", "men_full", "women_all", "women_full"]
    out = df.iloc[5:19, 1:6].set_axis(["wage_band", *cols], axis=1)
    for c in cols:
        out[c] = pd.to_numeric(out[c]).round(2)
    out.to_csv(OUT / "taux_remplacement_salaire_eir2012.csv", index=False)


def savings_rates(src: Path) -> None:
    """
    Insee Focus n° 338, figures 2 et 3 : taux d'épargne nette 2022 (comptes
    nationaux distribués) par caractéristique du ménage, et revenu disponible
    net et consommation par cinquième de niveau de vie.
    """
    df = pd.read_excel(src / "if338.xlsx", "Figure 3", header=None)
    rows = []
    for i in range(2, 14, 2):
        dimension = " ".join(str(df.iat[i, 0]).split()).rstrip("1")
        for j in range(1, 6):
            group = " ".join(str(df.iat[i, j]).split())
            rows.append((dimension, group, float(df.iat[i + 1, j])))
    pd.DataFrame(rows, columns=["dimension", "group", "net_saving_rate"]).to_csv(
        OUT / "taux_epargne_2022.csv", index=False)
    fig2 = pd.read_excel(src / "if338.xlsx", "Figure 2", header=None)
    quint = fig2.iloc[3:6, 1:7].T.set_axis(
        ["net_saving_rate", "net_disposable_income_per_uc", "consumption_per_uc"], axis=1)
    quint.insert(0, "quintile", list(fig2.iloc[2, 1:7]))
    quint.to_csv(OUT / "epargne_quintiles_2022.csv", index=False)


# Recensement : catégorie détaillée (24 postes) -> clé de CSP_GROUPS.
CENSUS_CSP = {
    "Agriculteurs exploitants": "agriculteur",
    "Artisans": "artisan_commercant",
    "Commerçants et assimilés": "artisan_commercant",
    "Chefs d'entreprise de 10 salariés ou plus": "artisan_commercant",
    "Professions libérales": "profession_liberale",
    "Retraités et autres personnes inactives": "retraite_ou_inactif",
}
CENSUS_PREFIX = (  # le reste se classe par son code de groupe implicite
    ("Cadre", "cadre"), ("Professeur", "cadre"), ("Profession information", "cadre"),
    ("Ingénieur", "cadre"), ("Prof.", "profession_intermediaire"),
    ("Ministre du culte", "profession_intermediaire"),
    ("Techniciens", "profession_intermediaire"), ("Agents de maîtrise",
                                                  "profession_intermediaire"),
    ("Emp", "employe"), ("Polic", "employe"), ("Services direct", "employe"),
    ("Ouvrier", "ouvrier"), ("Conduc", "ouvrier"),
)


def _census_key(label: str) -> str:
    if label in CENSUS_CSP:
        return CENSUS_CSP[label]
    for prefix, key in CENSUS_PREFIX:
        if label.startswith(prefix):
            return key
    raise KeyError(f"Catégorie du recensement inconnue « {label} » : ajoutez-la à CENSUS_CSP.")


def _census_block(path: Path, title: str) -> pd.DataFrame:
    """Bloc d'un fichier tableau détaillé du recensement, repéré par son titre."""
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip('"').startswith(title))
    header = [c.strip('"') for c in lines[start + 1].split(";") if c]
    rows = []
    for line in lines[start + 2:]:
        cells = [c.strip('"') for c in line.split(";") if c]
        if not cells or cells[0] == "Ensemble":
            break
        rows.append([cells[0], *map(int, cells[1:])])
    return pd.DataFrame(rows, columns=header)


def census(src: Path) -> None:
    """RP2023 MEN1 (ménages par taille et CSP) et MEN5 (par type et âge)."""
    men1 = _census_block(src / "td_rp_men1.csv", "MEN1 - Catégorie")
    men1.insert(0, "csp", [_census_key(v) for v in men1.iloc[:, 0]])
    men1.rename(columns={men1.columns[1]: "label"}).to_csv(
        OUT / "menages_taille_csp_2023.csv", index=False)
    men5 = _census_block(src / "td_rp_men5.csv", "MEN5 - Type de ménage détaillé")
    men5.rename(columns={men5.columns[0]: "household_type"}).to_csv(
        OUT / "menages_type_age_2023.csv", index=False)


def consumer_prices(src: Path) -> None:
    """
    Indice des prix à la consommation, ensemble des ménages, France, base 2015
    (idBank 001759970, série arrêtée en décembre 2025) : moyenne annuelle des
    années complètes. Source : ``valeurs_mensuelles.csv`` de l'export BDM.
    """
    df = pd.read_csv(src / "valeurs_mensuelles.csv", sep=";", skiprows=4, header=None,
                     usecols=[0, 1], names=["period", "cpi"])
    df["year"] = df["period"].str[:4].astype(int)
    annual = df.groupby("year")["cpi"].agg(["mean", "count"])
    annual = annual[annual["count"] == 12]["mean"].round(4).rename("cpi_annual_mean")
    annual.reset_index().to_csv(OUT.parent / "ipc_001759970_annuel.csv", index=False)


def parent_age(src: Path) -> None:
    """
    Insee Focus n° 25 (2015), figures 1 et 2 : descendance finale et âge moyen
    des mères et des pères à la naissance de leurs enfants, par génération.
    """
    fig1 = pd.read_excel(src / "if25_1.xls", "figure 1", header=None, skiprows=3, nrows=64)
    fig2 = pd.read_excel(src / "if25_1.xls", "figure 2", header=None, skiprows=3, nrows=64)
    out = pd.DataFrame({
        "generation": fig2[0].astype(int),
        "mean_age_mothers": fig2[1], "mean_age_fathers": fig2[2],
        "completed_fertility_women": fig1[1], "completed_fertility_men": fig1[2],
    })
    out.to_csv(OUT / "age_parents_naissance_if25.csv", index=False)


MOBILITY_GROUPS = ("agriculteur", "artisan_commercant", "cadre", "profession_intermediaire",
                   "employe_ouvrier_qualifie", "employe_ouvrier_peu_qualifie")


def social_mobility(src: Path) -> None:
    """
    France, portrait social 2025, fiche 11, figures 3a et 3b : destinées
    sociales des femmes selon le groupe de la mère et des hommes selon le
    groupe du père, en 2024 (enquête Emploi), en %. Les six groupes de
    l'Insee gardent l'ordre publié ; ``ensemble`` est la dernière ligne.
    """
    rows = []
    for sheet, sex in (("Figure 3a", "F"), ("Figure 3b", "M")):
        df = pd.read_excel(src / "FPORSOC25-F11.xlsx", sheet, header=None)
        for i, origin in zip(range(4, 11), (*MOBILITY_GROUPS, "ensemble"), strict=True):
            rows.append({"sex": sex, "origin": origin, "origin_label": df.iat[i, 0],
                         **{g: float(df.iat[i, j]) for j, g in enumerate(MOBILITY_GROUPS, 1)},
                         "total": float(df.iat[i, 7])})
    pd.DataFrame(rows).to_csv(OUT / "destinees_sociales_2024.csv", index=False)


COMPONENTS = ("main_residence", "other_real_estate", "current_accounts", "tax_free_passbook",
              "taxed_passbook", "housing_savings", "life_insurance", "retirement_savings",
              "securities", "employee_savings", "other_financial", "professional_other",
              "professional_business", "vehicles", "residual_other")

COMPOSITION_CSP = {
    "Agriculteurs": "agriculteur",
    "Artisans, commerçants et chefs d'entreprise": "artisan_commercant",
    "Professions libérales": "profession_liberale",
    "Cadres (autre que professions libérales)": "cadre",
    "Professions intermédiaires": "profession_intermediaire",
    "Employés": "employe",
    "Ouvriers": "ouvrier",
    "Retraités ancien agriculteur, artisan, commerçant, chef d'entreprise":
        "retraite_independant",
    "Retraités ancien cadre ou prof. libérale": "retraite_cadre",
    "Retraités ancien autre salarié": "retraite_autre_salarie",
    "Autres inactifs n’ayant jamais travaillé": "inactif",
    "Total": "ensemble",
}


def wealth_composition(src: Path) -> None:
    """
    Insee, Patrimoine et endettement des ménages en 2021, tableau
    ``hvp_mtpatbrut_composante_det`` (onglet PCS) : patrimoine brut moyen et
    part (%) de chaque composante, par CSP de la personne de référence.
    """
    df = pd.read_excel(src / "hvp_mtpatbrut_composante_det_fr.xlsx", "PCS", header=None)
    rows = []
    for i in range(5, len(df)):
        label = df.iat[i, 0]
        if label not in COMPOSITION_CSP:
            continue
        rows.append({"csp": COMPOSITION_CSP[label], "label": label,
                     "gross_wealth_mean": float(df.iat[i, 1]),
                     **{c: float(df.iat[i, j]) for j, c in enumerate(COMPONENTS, 2)}})
    pd.DataFrame(rows).to_csv(OUT / "composition_patrimoine_brut_2021.csv", index=False)


INHERITANCE_BINS = ("below_8k", "8k_30k", "30k_100k", "100k_plus")
INHERITANCE_LINKS = {"Grands-Parents": "grandparents", "Père": "father", "Mère": "mother",
                     "Les deux parents": "both_parents", "Autres": "others",
                     "Ensemble": "all"}


def inheritance_amounts(src: Path) -> None:
    """
    Insee, Transmissions intergénérationnelles en 2024 (enquête Histoire de vie
    et Patrimoine 2023-2024), tableau ``hvp_herit`` onglet PERS_ORIG_TRANSM :
    répartition (%) des héritages reçus par montant, selon le lien avec le
    défunt. Lignes « ns » (non significatives) écartées.
    """
    df = pd.read_excel(src / "hvp_herit_FR.xlsx", "PERS_ORIG_TRANSM", header=None)
    rows = []
    for i in range(4, len(df)):
        label = df.iat[i, 0]
        if label not in INHERITANCE_LINKS:
            continue
        rows.append({"link": INHERITANCE_LINKS[label], "label": label,
                     **{c: float(df.iat[i, j]) for j, c in enumerate(INHERITANCE_BINS, 1)}})
    pd.DataFrame(rows).to_csv(OUT / "heritages_montant_lien_2024.csv", index=False)


GIFT_GROUPS = ("agriculteur", "artisan_commercant", "profession_liberale", "cadre",
               "profession_intermediaire", "employe", "ouvrier", "retraite_independant",
               "retraite_cadre", "retraite_profession_intermediaire",
               "retraite_employe_ouvrier", "inactif", "ensemble")
GIFT_BINS = ("below_20k", "20k_50k", "50k_100k", "100k_plus")


def _hvp_block(path: Path, sheet: str, columns: int) -> pd.DataFrame:
    """Lignes 4 à 16 d'un tableau HVP 2024 par PCS (12 groupes et l'ensemble)."""
    df = pd.read_excel(path, sheet, header=None).iloc[4:17, :columns + 1]
    if len(df) != len(GIFT_GROUPS):
        raise ValueError(f"{path.name} / {sheet} : {len(df)} lignes au lieu de "
                         f"{len(GIFT_GROUPS)} ; la mise en page de l'Insee a changé.")
    return df.reset_index(drop=True)


def gifts(src: Path) -> None:
    """
    Insee, Transmissions intergénérationnelles en 2024 (Histoire de vie et
    Patrimoine 2023-2024), par PCS de la personne de référence :

    - ``hvp_cadrage_menages`` (PARMEN_PCS) : part des ménages ayant déjà versé
      une donation ;
    - ``hvp_caract_herit_donat`` (PCS) : part des ménages donateurs et de
      l'ensemble des ménages ;
    - ``hvp_donat_vers_enfhod`` (PCS) : répartition des donations versées aux
      enfants hors domicile par montant. « ns » devient vide.
    """
    gave = _hvp_block(src / "hvp_cadrage_menages_FR.xlsx", "PARMEN_PCS", 3)
    shares = _hvp_block(src / "hvp_caract_herit_donat_FR.xlsx", "PCS", 4)
    amounts = _hvp_block(src / "hvp_donat_vers_enfhod_FR.xlsx", "PCS", 4)
    out = pd.DataFrame({"group": GIFT_GROUPS, "label": amounts[0],
                        "share_gave": gave[3].astype(float),
                        "donor_share": shares[3].astype(float),
                        "household_share": shares[4].astype(float)})
    for j, col in enumerate(GIFT_BINS, 1):
        out[col] = pd.to_numeric(amounts[j], errors="coerce")
    out.to_csv(OUT / "donations_2024.csv", index=False)


def main(src: Path) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for step in (wealth, holdings, living_standard, life_expectancy, mortality,
                 replacement_rates, savings_rates, census, consumer_prices, parent_age,
                 social_mobility, wealth_composition, inheritance_amounts,
                 gifts):
        step(src)
        print(f"{step.__name__} : écrit")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage : python examples/extract_agent_data.py DOSSIER_DES_SOURCES")
    main(Path(sys.argv[1]))
