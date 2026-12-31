"""
Successions des foyers retraités tirés par CSP : âge au décès, patrimoine
transmis, droits payés par les enfants (première étape de l'enchaînement des
générations).

Pour chaque foyer retraité (agent_retiree, départ fr-2026) :

- patrimoine net tiré (Patrimoine 2021), puis épargne du budget FinancYou
  (dépenses proportionnelles aux revenus), sans intérêts capitalisés : le
  niveau de vie des retraités consomme déjà les revenus de leur patrimoine
  (agent_retiree, COR 2021) ; choix de seb du 2026-12-22 ;
- fin de vie en établissement pour un quart des défunts (DREES 2019) : chaque
  adulte tiré y passe la durée moyenne de séjour avant son décès, et le
  patrimoine paie le reste à charge moins sa pension ;
- donation aux enfants l'année 0 (Insee, HVP 2023-2024 : probabilité et
  montant par CSP de retraité), taxée et rappelée dans les successions des
  quinze années suivantes ;
- chaque levier est chiffré à part face aux héritages de l'Insee (choix de seb
  du 2026-12-23 : leviers sourcés, sans calage) ;
- écart restant avec l'Insee, déclaré tel quel (seb, 2026-12-23) : les parts
  d'enfant de 100 000 € ou plus restent presque deux fois plus fréquentes que
  dans l'enquête, qui compte des héritages parfois anciens, en euros de
  l'époque ;
- pistes de cet écart (2026-12-31), chacune chiffrée à part : mesure de
  l'enquête (survey_measure : durée de présence des héritages et euros de
  l'époque), décumulation (« tous_sans_epargne », « tous_profil_age »), prix
  de l'immobilier (« tous_immo_* »), pensions sous-indexées (DREES 2025,
  « tous_pensions_* »), contrôle macro par les recettes de droits de succession
  (macro_duties) ;
- patrimoine de chaque enfant après la dernière succession (agent_heir) :
  tiré dans la loi de sa CSP, de retraité s'il a passé l'âge légal, plus ce
  qu'il a reçu net de droits ; double compte de l'héritage déjà contenu dans
  le patrimoine tiré encadré par deux bornes (choix de seb du 2026-12-23) ;
- âge au décès de chaque adulte selon la mortalité de son ancienne CSP ;
- droits de succession par fr-2026 (section inheritance validée).

Règle du premier décès (T16) : seb a choisi le 2026-12-13 « le survivant garde
tout » (spouse_takes_all) comme cas central ; « half_to_children » reste
affichée en robustesse. Le nombre d'enfants est tiré par génération (et par
CSP pour 1961-1965) dans l'enquête Famille et logements 2011 ; les foyers
sans enfant sont comptés mais leur succession, hors ligne directe, n'est pas
calculée.

Usage : python examples/run_bequests.py [--n 500]
"""

from __future__ import annotations

import argparse
import itertools
from functools import lru_cache

import numpy as np
import pandas as pd

from investment_calculator.modules import agent_bequest as ab
from investment_calculator.modules import agent_heir, estate_tax
from investment_calculator.modules import agent_profiles as ap
from investment_calculator.modules import agent_retiree as ar
from investment_calculator.modules import heir_mobility as hm
from investment_calculator.modules.consumption_units import load_consumption_scale
from investment_calculator.modules.estate_tax import load_inheritance_rules
from investment_calculator.modules.household_budget import household_budget
from investment_calculator.modules.retirement import load_retirement_rules
from investment_calculator.tax_regime import load_regime

REFERENCE_YEAR = 2026
LEVERS = ("base", "donations", "ehpad_couple", "type_foyer", "tous", "tous_type_foyer",
          "tous_sans_epargne", "tous_profil_age", "tous_immo_2000_2025", "tous_immo_2010_2025",
          "tous_pensions_25ans", "tous_pensions_2013_2023")
"""Leviers chiffrés séparément (choix de seb du 2026-12-23) : « base » = PR #232
(Ehpad pour le seul dernier survivant), « donations », « ehpad_couple » (chaque
conjoint peut finir en établissement), « tous » (les deux précédents).
« type_foyer » (accord de seb du 2026-12-31) : patrimoine tiré réparti entre
seuls et couples par une approximation (agent_bequest.household_type_wealth_factor) ;
« tous_type_foyer » = « tous » plus ce levier. Le cas « tous » reste celui des
tableaux d'héritiers et de droits.

Pistes de l'écart restant (accord de seb du 2026-12-31), chacune = « tous » plus
un seul changement :
« tous_sans_epargne » : les retraités n'épargnent plus (patrimoine figé, borne
basse de l'épargne face aux 8 % d'IF338) ; « tous_profil_age » : sans épargne,
le patrimoine suit la pente transversale de l'Insee entre 60-69 ans et 70 ans
ou plus (AGE_WEALTH_SLOPE ; effet de génération compris, double compte possible
avec l'Ehpad) ; « tous_immo_2000_2025 », « tous_immo_2010_2025 » : la part
immobilière du patrimoine croît au rythme réel des prix des logements anciens
(Insee 010567059 déflaté par l'IPC 001759970) sur chaque période ; le cas
central ne fait croître aucun actif en euros constants.
« tous_pensions_25ans », « tous_pensions_2013_2023 » : pensions nettes en baisse
réelle après la liquidation (PENSION_REAL_GROWTH, DREES). Option
``--pension-real-growth`` : « tous_pensions », taux saisi, sans source."""

PENSION_REAL_GROWTH = {
    "tous_pensions_25ans": {
        "retraite_cadre": (1 - 0.092) ** (1 / 25) - 1,
        "retraite_autre_salarie": (1 - 0.065) ** (1 / 25) - 1,
        "retraite_independant": (1 - 0.065) ** (1 / 25) - 1,
    },
    "tous_pensions_2013_2023": dict.fromkeys(
        ("retraite_cadre", "retraite_autre_salarie", "retraite_independant"),
        (1 - 0.081) ** (1 / 10) - 1),
}
"""Évolution annuelle réelle de la pension nette déjà liquidée. DREES, Les retraités et
les retraites, édition 2025, fiche 04 (sources/drees_RR2025_fiche04_revalorisation_
pensions.pdf) : « 25ans » = cas types du COR liquidant en 1999, pension nette −9,2 %
(ancien cadre) et −6,5 % (ancien non-cadre) en euros constants de fin 1999 à fin 2024,
soit −0,38 % et −0,27 % par an ; « 2013_2023 » = retraités ayant liquidé avant 2013,
pension nette −8,1 % de fin 2013 à fin 2023 (graphique 1), soit −0,84 % par an.
Les anciens indépendants n'ont pas de cas type : on leur applique celui du non-cadre."""

AGE_WEALTH_SLOPE = (343_800 / 361_400) ** (1 / 10) - 1
"""Pente annuelle du patrimoine net moyen entre les ménages de 60-69 ans (361 400 €)
et de 70 ans ou plus (343 800 €), Insee, enquête Patrimoine 2020-2021
(sources/insee_patrimoine2021_hvp_mtmoymed_patbrut_patnet.xlsx, onglet AGE),
rapportée aux dix ans qui séparent le début des deux classes : environ −0,5 %
par an. Coupe transversale : les générations plus anciennes étaient aussi
moins riches, la pente surestime donc la décumulation."""

SURVEY_YEAR = 2024
"""Année de l'enquête Histoire de vie et Patrimoine (début 2024)."""


@lru_cache(maxsize=1)
def _price_indices() -> tuple[pd.Series, pd.Series]:
    """IPC annuel (Insee 001759970) et prix des logements anciens, moyenne annuelle
    (Insee 010567059, CVS, depuis 1996)."""
    root = ap.DATA_DIR.parents[1] / "insee"
    cpi = pd.read_csv(root / "ipc_001759970_annuel.csv").set_index("year")["cpi_annual_mean"]
    raw = pd.read_csv(root / "ipla_010567059_cvs.csv", sep=";", header=None,
                      names=["period", "value", "code"])
    raw = raw[raw["period"].str.match(r"^\d{4}-T")]
    housing = raw.assign(year=raw["period"].str[:4].astype(int),
                         value=raw["value"].astype(float)).groupby("year")["value"].mean()
    return cpi, housing


def real_housing_growth(start: int, end: int) -> float:
    """Croissance annuelle réelle des prix des logements anciens entre deux années."""
    cpi, housing = _price_indices()
    real = (housing[end] / housing[start]) / (cpi[end] / cpi[start])
    return float(real ** (1 / (end - start)) - 1)


@lru_cache(maxsize=8)
def real_estate_share(csp: str) -> float:
    """Part de l'immobilier (résidence principale et autre) dans le patrimoine brut de la
    CSP de retraité (Insee, Patrimoine 2021)."""
    comp = pd.read_csv(ab.COMPOSITION_FILE).set_index("csp")
    return float(comp.loc[csp, ["main_residence", "other_real_estate"]].sum() / 100)


def survey_deflator(years_ago: np.ndarray, csp: str, index: str) -> np.ndarray:
    """
    Montant nominal à la date de l'héritage rapporté au même montant en euros de
    l'enquête : « ipc » = prix à la consommation seuls (les « euros de l'époque ») ;
    « patrimoine » = part immobilière de la CSP au prix des logements anciens, le
    reste à l'IPC. Avant le début des séries (IPC 1990, logements 1996), l'indice est
    gardé à sa première valeur : l'effet est alors sous-estimé.
    """
    cpi, housing = _price_indices()
    year = SURVEY_YEAR - years_ago
    c = cpi.reindex(np.clip(year, cpi.index.min(), SURVEY_YEAR)).to_numpy() / cpi[SURVEY_YEAR]
    if index == "ipc":
        return c
    h = (housing.reindex(np.clip(year, housing.index.min(), SURVEY_YEAR)).to_numpy()
         / housing[SURVEY_YEAR])
    share = real_estate_share(csp)
    return share * h + (1 - share) * c


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=500, help="foyers par CSP de retraité")
    parser.add_argument(
        "--care-home-years", type=float, default=None,
        help="durée du séjour en établissement, en années ; par défaut celle déduite des "
             "données DREES 2019 (environ 3 ans). Variante prudente demandée par seb le "
             "2026-12-23 : 5 ans, SANS SOURCE.")
    parser.add_argument(
        "--pension-real-growth", type=float, default=None,
        help="évolution réelle annuelle des pensions après la liquidation (−0,005 pour "
             "−0,5 %%) : ajoute le levier « tous_pensions ». SANS SOURCE tant que le chiffre "
             "DREES (Les retraités et les retraites, fiche 04) n'est pas fourni.")
    args = parser.parse_args()
    levers = LEVERS + (("tous_pensions",) if args.pension_real_growth is not None else ())
    if args.pension_real_growth is not None:
        print(f"VARIANTE SANS SOURCE : pensions en évolution réelle de "
              f"{args.pension_real_growth:+.2%} par an après la liquidation.\n")
    housing_growth = {"tous_immo_2000_2025": real_housing_growth(2000, 2025),
                      "tous_immo_2010_2025": real_housing_growth(2010, 2025)}
    survey_rng = np.random.default_rng([42, 5])
    regime, scale, rules = load_regime("FR", 2026), load_consumption_scale(), \
        load_retirement_rules()
    inheritance = load_inheritance_rules(regime)
    rng = np.random.default_rng(42)
    heir_rng = np.random.default_rng([42, 1])
    care_rng = np.random.default_rng([42, 2])
    care = ab.load_care_home()
    stay = care.stay_years if args.care_home_years is None else args.care_home_years
    if args.care_home_years is not None:
        print(f"VARIANTE SANS SOURCE : séjour en établissement de {stay:g} ans au lieu de "
              f"{care.stay_years:.2f} ans (DREES 2019, déduit).\n")
    gift_rng = np.random.default_rng([42, 3])
    donations = estate_tax.load_donation_rules(regime)
    heirs: list[dict[str, str]] = []
    heir_wealth_rng = np.random.default_rng([42, 4])
    heir_rows: list[dict[str, float | str]] = []
    rows = []
    shares: list[dict[str, float | str]] = []
    for csp in ar.FORMER_CSP:
        for _ in range(args.n):
            d = ar.draw_retiree_detailed(csp, rng, regime, scale, retirement=rules,
                                         reference_year=REFERENCE_YEAR, income_growth=0.0)
            h = d.household
            type_factor = ab.household_type_wealth_factor(
                csp, ab.retiree_ownership_type(d.sexes))
            horizon = ab.LAST_AGE - h.age
            budget = household_budget(regime, h.earners, horizon=horizon,
                                      current_savings=h.current_savings, rent=0.0,
                                      expenses_follow_income=True)
            # Revenus du patrimoine consommés (niveau de vie) : seule l'épargne du
            # budget s'accumule.
            free = budget["free_savings"].to_numpy()[:horizon]
            savings_path = h.net_wealth + np.concatenate(([0.0], np.cumsum(free)))
            years = np.arange(horizon + 1)
            paths = {
                "tous_sans_epargne": np.full(horizon + 1, h.net_wealth),
                "tous_profil_age": h.net_wealth * (1 + AGE_WEALTH_SLOPE) ** years,
                **{k: savings_path + real_estate_share(csp) * h.net_wealth
                   * ((1 + g) ** years - 1) for k, g in housing_growth.items()},
            }
            # Approximation : l'épargne du budget est proportionnelle au revenu, donc à
            # la pension une fois tous les adultes retraités.
            growths = {k: g[csp] for k, g in PENSION_REAL_GROWTH.items()}
            if args.pension_real_growth is not None:
                growths["tous_pensions"] = args.pension_real_growth
            for k, g in growths.items():
                paths[k] = h.net_wealth + np.concatenate(
                    ([0.0], np.cumsum(free * (1 + g) ** np.arange(horizon))))
            deaths = ab.death_ages(d.former_csp, d.sexes, h.age, rng)
            # Flux séparés (établissement, donation) : les autres tirages restent identiques.
            in_care = care_rng.random(len(deaths)) < care.share_of_deaths
            survivor = int(np.argmax(deaths))
            gift = ab.draw_gift(csp, gift_rng)
            sex = d.sexes[0] if h.adults == 1 else "F"
            children = ab.draw_children(d.former_csp, REFERENCE_YEAR - h.age, rng, sex)
            kids = [hm.draw_heir(d.former_csp, heir_rng)[1] for _ in range(children)]
            heirs.extend({"csp": csp, "heir_csp": k} for k in kids)
            if children == 0:
                continue
            # Donation plafonnée au patrimoine net, partagée entre les conjoints.
            gift = min(gift, max(h.net_wealth, 0.0) / children)
            gift_tax_per_parent = estate_tax.gift_tax(
                gift / len(deaths), rules=inheritance, donation_rules=donations)
            for lever in levers:
                wealth = paths.get(lever, savings_path).copy()
                lever_gift = gift
                if lever in ("type_foyer", "tous_type_foyer"):
                    wealth += (type_factor - 1.0) * h.net_wealth
                    lever_gift = min(gift, max(type_factor * h.net_wealth, 0.0) / children)
                with_gift = lever == "donations" or lever.startswith("tous")
                lever_tax = (estate_tax.gift_tax(lever_gift / len(deaths), rules=inheritance,
                                                 donation_rules=donations)
                             if lever_gift != gift else gift_tax_per_parent)
                if with_gift:
                    wealth -= lever_gift * children
                adults_in_care = (
                    [i for i in range(len(deaths)) if in_care[i]]
                    if lever == "ehpad_couple" or lever.startswith("tous")
                    else ([survivor] if in_care[survivor] else []))
                for i in adults_in_care:
                    earner = h.earners[i]
                    pension = earner.taxable_income * (earner.replacement_rate or 0.0)
                    wealth = ab.with_care_home(wealth, deaths[i] - h.age,
                                               ab.care_home_shortfall(pension / 12, care),
                                               stay)
                recalled = lever_tax.recalled if with_gift else 0.0
                gift_duties = (lever_tax.duties * len(deaths) * children
                               if with_gift else 0.0)
                rules_grid = ab.FIRST_DEATH_RULES if h.adults == 2 else ("seul",)
                for rule, prem in itertools.product(rules_grid, ab.LIFE_INSURANCE_PREMIUMS):
                    central = rule != "half_to_children" and prem == "before_limit"
                    if lever != "tous" and not central:
                        continue
                    transfers = ab.estate_transfers(
                        wealth, deaths, h.age, children=children, rules=inheritance,
                        life_insurance_share=ab.life_insurance_share(csp),
                        life_insurance_premiums=prem,
                        first_death_rule=None if rule == "seul" else rule,
                        prior_gifts=recalled, prior_gifts_until=donations.recall_years)
                    if central and lever == "tous":
                        received = agent_heir.received_per_child(
                            transfers, [gift_tax_per_parent] * len(deaths))
                        last = transfers[-1].deceased_age
                        age_kid = ab.heir_age(REFERENCE_YEAR - h.age, last)
                        birth_kid = REFERENCE_YEAR - h.age + last - age_kid
                        for kid in kids:
                            law, drawn = agent_heir.draw_heir_wealth(
                                kid, birth_kid, age_kid, rules, heir_wealth_rng)
                            heir_rows.append({
                                "csp": csp, "heir_csp": kid, "law": law, "drawn": drawn,
                                "received": received,
                                **{f"after_{c}": agent_heir.heir_wealth(drawn, received, c)
                                   for c in agent_heir.WEALTH_CORRECTIONS}})
                    if central:
                        shares.extend({"csp": csp, "lever": lever,
                                       "per_child": (t.estate + t.life_insurance) / children,
                                       "heir_age": ab.heir_age(REFERENCE_YEAR - h.age,
                                                               t.deceased_age),
                                       "heir_csp": kids[int(survey_rng.integers(children))]}
                                      for t in transfers)
                    if lever != "tous":
                        continue
                    duties = sum(t.duties for t in transfers) + gift_duties
                    rows.append({
                        "csp": csp, "rule": rule, "premiums": prem, "children": children,
                        "care_home": float(len(adults_in_care) > 0), "age": h.age,
                        "last_death": max(deaths), "wealth_0": h.net_wealth,
                        "gift": gift * children,
                        "heir_age": ab.heir_age(REFERENCE_YEAR - h.age,
                                                transfers[-1].deceased_age),
                        "estate": sum(t.estate + t.life_insurance for t in transfers),
                        "duties": duties, "pays": float(duties > 0),
                        "estate_duties": duties - gift_duties, "deaths": len(deaths)})
    df = pd.DataFrame(rows)
    pd.set_option("display.width", 200)
    print("Successions des foyers retraités (euros 2024 constants ; cas central des couples : "
          "spouse_takes_all, choix de seb ; half_to_children en robustesse ; enfants tirés "
          "dans Famille et logements 2011 ; foyers avec enfants seulement ; tous les "
          "leviers (donations, Ehpad des deux conjoints) ; droits = successions et "
          "donations ; transmis = succession + assurance-vie ; premiums : versements d'AV "
          "tous avant (before_limit) ou tous après (after_limit) 70 ans, deux bornes) :\n")
    g = df.groupby(["csp", "rule", "premiums"])
    out = pd.DataFrame({
        "foyers": g.size(),
        "enfants_moyen": g["children"].mean(),
        "age_median": g["age"].median(),
        "dernier_deces_median": g["last_death"].median(),
        "age_heritiers_median": g["heir_age"].median(),
        "patrimoine_0_median": g["wealth_0"].median(),
        "transmis_median": g["estate"].median(),
        "transmis_moyen": g["estate"].mean(),
        "donne_moyen": g["gift"].mean(),
        "part_payant_droits": g["pays"].mean(),
        "part_etablissement": g["care_home"].mean(),
        "taux_droits_agrege": g["duties"].sum() / g["estate"].sum(),
    })
    print(out.round(3).to_string())

    print("\nPart d'enfant par transmission (succession + assurance-vie, cas central, tous "
          "les leviers), en %, face aux héritages reçus d'un parent (Insee, Histoire de vie "
          "et Patrimoine 2023-2024, montants déclarés à la date de l'héritage) :\n")
    insee = pd.read_csv(ap.DATA_DIR / "heritages_montant_lien_2024.csv").set_index("link")
    bins = list(insee.columns[1:])
    sh = pd.DataFrame(shares)
    sh["bin"] = pd.cut(sh["per_child"], [-np.inf, 8_000, 30_000, 100_000, np.inf],
                       labels=bins, right=False)
    every = sh[sh["lever"] == "tous"]
    table = pd.crosstab(every["csp"], every["bin"], normalize="index") * 100
    reference = insee.loc[["father", "mother", "both_parents"], bins]
    print(pd.concat([table, reference.rename(index=lambda k: f"insee_{k}")]).round(1)
          .to_string())

    print("\nContribution de chaque levier : part (%) des parts d'enfant de 100 000 € ou "
          "plus, cas central ; ensemble pondéré par la part des ménages de chaque CSP de "
          "retraité (Insee, HVP 2023-2024) :\n")
    big = (sh.assign(big=sh["bin"] == bins[-1]).groupby(["lever", "csp"])["big"].mean()
           .unstack() * 100)
    weights = pd.Series({c: ab.retiree_household_share(c) for c in big.columns})
    big["ensemble_pondere"] = (big[weights.index] * weights).sum(axis=1) / weights.sum()
    big = big.reindex(list(levers))
    print(big.round(1).to_string())
    print(f"\nInsee, héritages reçus d'un parent : {insee.loc['father', bins[-1]]:.1f} % "
          f"(père), {insee.loc['mother', bins[-1]]:.1f} % (mère), "
          f"{insee.loc['both_parents', bins[-1]]:.1f} % (les deux parents).")

    if "tous_immo_2000_2025" in levers:
        print("\nCroissance réelle des prix des logements anciens (Insee 010567059 / IPC) : "
              + ", ".join(f"{k.removeprefix('tous_immo_')} {g:+.2%}/an"
                          for k, g in housing_growth.items()) + f" ; pente d'âge du "
              f"patrimoine {AGE_WEALTH_SLOPE:+.2%}/an.")
    survey_measure(every, weights, bins[-1], insee.loc["both_parents", bins[-1]], survey_rng)
    print("\nCumul indicatif, mesure de l'enquête appliquée à « tous_profil_age » (deux "
          "pistes à la fois, pour voir si l'écart peut se fermer) :")
    survey_measure(sh[sh["lever"] == "tous_profil_age"], weights, bins[-1],
                   insee.loc["both_parents", bins[-1]], survey_rng)
    macro_duties(df, weights)

    print("\nCSP des enfants (destinées sociales 2024, Insee), en % des enfants :\n")
    h = pd.DataFrame(heirs)
    print((pd.crosstab(h["csp"], h["heir_csp"], normalize="index") * 100).round(1)
          .to_string())

    ratio = agent_heir.non_heir_wealth_ratio()
    print("\nPatrimoine des enfants après la dernière succession (cas central, tous les "
          "leviers ; euros constants). Loi de patrimoine de leur CSP, de retraité s'ils ont "
          "passé l'âge légal ; reçu = donation et successions nettes de droits. Deux bornes "
          f"du double compte (choix de seb du 2026-12-23) : « non_heirs », patrimoine tiré × "
          f"{ratio:.3f} (ménages n'ayant pas hérité / ensemble, Insee 2021) ; « none », "
          "patrimoine tiré tel quel :\n")
    hw = pd.DataFrame(heir_rows)
    for key in ("law", "csp"):
        g = hw.groupby(key)
        print(pd.DataFrame({
            "enfants": g.size(),
            "tire_median": g["drawn"].median(),
            "recu_median": g["received"].median(),
            "recu_moyen": g["received"].mean(),
            **{f"apres_{c}_median": g[f"after_{c}"].median()
               for c in agent_heir.WEALTH_CORRECTIONS},
            **{f"part_heritee_{c}": g["received"].sum() / g[f"after_{c}"].sum()
               for c in agent_heir.WEALTH_CORRECTIONS},
        }).round(3).to_string())
        print()


DEATHS_2024 = 643_168
"""Décès en France en 2024, chiffre définitif (Insee Résultats, « Les décès en 2024 et en
séries longues »)."""

ESTATE_DUTIES_2023 = 16.6e9
"""Recettes de droits de succession 2023, 16,6 Md€ (Cour des comptes, « Les droits de
succession », septembre 2024, cité par la Direction des affaires juridiques de Bercy) ;
SOURCE SECONDAIRE, rapport non lu en entier : à confirmer."""


def macro_duties(df: pd.DataFrame, weights: pd.Series) -> None:
    """
    Piste 5 : droits de succession simulés par décès, portés aux décès de 2024,
    face aux recettes. Cas central, foyers retraités avec enfants seulement : les
    décès d'actifs et les successions hors ligne directe (sans enfant) manquent,
    le total simulé est donc une borne basse de la ligne directe.
    """
    central = df[(df["rule"] != "half_to_children") & (df["premiums"] == "before_limit")]
    g = central.groupby("csp")
    per_death = g["estate_duties"].sum() / g["deaths"].sum()
    deaths_per_household = g["deaths"].mean()
    # Pondération par ménage, puis par décès : un couple compte deux décès.
    w = weights * deaths_per_household.reindex(weights.index)
    mean_per_death = float((per_death.reindex(weights.index) * w).sum() / w.sum())
    total = mean_per_death * DEATHS_2024
    print("\nPiste 5, droits de succession par décès (cas central, hors donations) :\n")
    print(pd.DataFrame({"droits_par_deces": per_death,
                        "deces_par_foyer": deaths_per_household}).round(1).to_string())
    print(f"\nMoyenne pondérée {mean_per_death:,.0f} € par décès × {DEATHS_2024:,} décès "
          f"(2024) = {total / 1e9:.1f} Md€, face à {ESTATE_DUTIES_2023 / 1e9:.1f} Md€ de "
          "recettes 2023 (source secondaire). Décès de tous âges et successions sans enfant "
          "inclus dans les recettes, pas dans la simulation.")


def survey_measure(shares: pd.DataFrame, weights: pd.Series, big_bin: str, insee_big: float,
                   rng: np.random.Generator) -> None:
    """
    Piste 1 : les successions simulées vues comme l'enquête les mesure.

    L'enquête compte, chez les ménages vivants début 2024, tous les héritages reçus
    au cours de leur vie, au montant de l'époque. Si les flux sont stables, un
    héritage reçu à l'âge a par un enfant qui meurt à l'âge D est présent dans
    l'enquête pendant D − a années, avec une ancienneté uniforme sur [0, D − a] :
    chaque part simulée est pondérée par D − a, son ancienneté tirée, puis son
    montant ramené aux euros de l'époque (survey_deflator). L'âge au décès de
    l'enfant suit la mortalité de sa CSP de retraité. Hypothèses déclarées : flux
    stationnaires en euros constants du patrimoine, ménages en logement ordinaire
    seulement, personne de référence et conjoint non distingués.
    """
    print("\nPiste 1, mesure de l'enquête : part (%) des parts d'enfant de 100 000 € ou plus "
          "(cas central, tous les leviers), pondérée par la durée de présence dans l'enquête "
          "et ramenée aux euros de l'époque de l'héritage :\n")
    df = shares.reset_index(drop=True).copy()
    age = np.maximum(np.round(df["heir_age"].to_numpy()).astype(int), 18)
    death = np.array([ab.draw_death_age(agent_heir.RETIREE_CSP[k], s, int(a), rng)
                      for k, s, a in zip(df["heir_csp"], rng.choice(["F", "M"], len(df)), age,
                                         strict=True)])
    presence = np.maximum(death - age, 0)
    lag = np.floor(rng.random(len(df)) * presence).astype(int)
    out = {}
    for label, deflate in (("euros_constants", None), ("ipc", "ipc"),
                           ("patrimoine", "patrimoine")):
        amount = df["per_child"].to_numpy().copy()
        if deflate is not None:
            for csp in df["csp"].unique():
                m = (df["csp"] == csp).to_numpy()
                amount[m] *= survey_deflator(lag[m], csp, deflate)
        out[label] = pd.Series(amount >= 100_000).groupby(df["csp"]).apply(
            lambda b: np.average(b, weights=presence[b.index]) * 100)
    table = pd.DataFrame(out).T
    flux = pd.Series(df["per_child"].to_numpy() >= 100_000).groupby(df["csp"]).mean() * 100
    table.loc["flux_futurs (sans pondération)"] = flux
    table["ensemble_pondere"] = (table[weights.index] * weights).sum(axis=1) / weights.sum()
    table = table.reindex(["flux_futurs (sans pondération)", "euros_constants", "ipc",
                           "patrimoine"])
    print(table.round(1).to_string())
    print(f"\nAncienneté médiane des héritages présents dans l'enquête : "
          f"{np.median(np.repeat(lag, presence)):.0f} ans ; Insee, deux parents : "
          f"{insee_big:.1f} % ({big_bin}).")


if __name__ == "__main__":
    main()
