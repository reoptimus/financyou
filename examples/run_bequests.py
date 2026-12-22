"""
Successions des foyers retraités tirés par CSP : âge au décès, patrimoine
transmis, droits payés par les enfants (première étape de l'enchaînement des
générations).

Pour chaque foyer retraité (agent_retiree, départ fr-2026) :

- patrimoine net tiré (Patrimoine 2021), puis épargne du budget FinancYou
  (dépenses proportionnelles aux revenus), sans intérêts capitalisés : le
  niveau de vie des retraités consomme déjà les revenus de leur patrimoine
  (agent_retiree, COR 2021) ; choix de seb du 2026-12-22 ;
- fin de vie en établissement pour un quart des défunts (DREES 2019) : le
  dernier survivant y passe la durée moyenne de séjour, et le patrimoine paie
  le reste à charge moins sa pension ;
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

import numpy as np
import pandas as pd

from investment_calculator.modules import agent_bequest as ab
from investment_calculator.modules import agent_profiles as ap
from investment_calculator.modules import agent_retiree as ar
from investment_calculator.modules import heir_mobility as hm
from investment_calculator.modules.consumption_units import load_consumption_scale
from investment_calculator.modules.estate_tax import load_inheritance_rules
from investment_calculator.modules.household_budget import household_budget
from investment_calculator.modules.retirement import load_retirement_rules
from investment_calculator.tax_regime import load_regime

REFERENCE_YEAR = 2026


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=500, help="foyers par CSP de retraité")
    args = parser.parse_args()
    regime, scale, rules = load_regime("FR", 2026), load_consumption_scale(), \
        load_retirement_rules()
    inheritance = load_inheritance_rules(regime)
    rng = np.random.default_rng(42)
    heir_rng = np.random.default_rng([42, 1])
    care_rng = np.random.default_rng([42, 2])
    care = ab.load_care_home()
    heirs: list[dict[str, str]] = []
    rows = []
    shares: list[dict[str, float | str]] = []
    for csp in ar.FORMER_CSP:
        for _ in range(args.n):
            d = ar.draw_retiree_detailed(csp, rng, regime, scale, retirement=rules,
                                         reference_year=REFERENCE_YEAR, income_growth=0.0)
            h = d.household
            horizon = ab.LAST_AGE - h.age
            budget = household_budget(regime, h.earners, horizon=horizon,
                                      current_savings=h.current_savings, rent=0.0,
                                      expenses_follow_income=True)
            # Revenus du patrimoine consommés (niveau de vie) : seule l'épargne du
            # budget s'accumule.
            wealth = h.net_wealth + np.concatenate(
                ([0.0], np.cumsum(budget["free_savings"].to_numpy()[:horizon])))
            deaths = ab.death_ages(d.former_csp, d.sexes, h.age, rng)
            # Flux séparé pour l'établissement : les autres tirages restent identiques.
            in_care = bool(care_rng.random() < care.share_of_deaths)
            if in_care:
                survivor = h.earners[int(np.argmax(deaths))]
                pension = survivor.taxable_income * (survivor.replacement_rate or 0.0)
                wealth = ab.with_care_home(wealth, max(deaths) - h.age,
                                           ab.care_home_shortfall(pension / 12, care),
                                           care.stay_years)
            sex = d.sexes[0] if h.adults == 1 else "F"
            children = ab.draw_children(d.former_csp, REFERENCE_YEAR - h.age, rng, sex)
            # Flux séparé : les tirages précédents restent identiques.
            heirs.extend({"csp": csp, "heir_csp": hm.draw_heir(d.former_csp, heir_rng)[1]}
                         for _ in range(children))
            rules_grid = ab.FIRST_DEATH_RULES if h.adults == 2 else ("seul",)
            for rule, prem in itertools.product(rules_grid, ab.LIFE_INSURANCE_PREMIUMS):
                row = {"csp": csp, "rule": rule, "premiums": prem, "children": children,
                       "care_home": float(in_care),
                       "age": h.age, "last_death": max(deaths), "wealth_0": h.net_wealth}
                if children == 0:
                    rows.append({**row, "estate": np.nan, "duties": np.nan, "pays": np.nan})
                    continue
                transfers = ab.estate_transfers(
                    wealth, deaths, h.age, children=children, rules=inheritance,
                    life_insurance_share=ab.life_insurance_share(csp),
                    life_insurance_premiums=prem,
                    first_death_rule=None if rule == "seul" else rule)
                duties = sum(t.duties for t in transfers)
                if rule != "half_to_children" and prem == "before_limit":
                    shares.extend({"csp": csp, "per_child": (t.estate + t.life_insurance)
                                   / children} for t in transfers)
                last = transfers[-1]
                row["heir_age"] = ab.heir_age(REFERENCE_YEAR - h.age, last.deceased_age)
                rows.append({**row, "estate": sum(t.estate + t.life_insurance
                                                  for t in transfers),
                             "duties": duties, "pays": float(duties > 0)})
    df = pd.DataFrame(rows)
    pd.set_option("display.width", 200)
    print("Successions des foyers retraités (euros 2024 constants ; cas central des couples : "
          "spouse_takes_all, choix de seb ; half_to_children en robustesse ; enfants tirés "
          "dans Famille et logements 2011 ; colonnes de succession sur les foyers avec "
          "enfants ; transmis = succession + assurance-vie ; premiums : versements d'AV "
          "tous avant (before_limit) ou tous après (after_limit) 70 ans, deux bornes) :\n")
    g = df.groupby(["csp", "rule", "premiums"])
    out = pd.DataFrame({
        "foyers": g.size(),
        "part_sans_enfant": g["children"].apply(lambda c: (c == 0).mean()),
        "enfants_moyen": g["children"].mean(),
        "age_median": g["age"].median(),
        "dernier_deces_median": g["last_death"].median(),
        "age_heritiers_median": g["heir_age"].median(),
        "patrimoine_0_median": g["wealth_0"].median(),
        "transmis_median": g["estate"].median(),
        "transmis_moyen": g["estate"].mean(),
        "part_payant_droits": g["pays"].mean(),
        "part_etablissement": g["care_home"].mean(),
        "taux_droits_agrege": g["duties"].sum() / g["estate"].sum(),
    })
    print(out.round(3).to_string())

    print("\nPart d'enfant par transmission (succession + assurance-vie, cas central), en %, "
          "face aux héritages reçus d'un parent (Insee, Histoire de vie et Patrimoine "
          "2023-2024, montants déclarés à la date de l'héritage) :\n")
    insee = pd.read_csv(ap.DATA_DIR / "heritages_montant_lien_2024.csv").set_index("link")
    bins = list(insee.columns[1:])
    sh = pd.DataFrame(shares)
    sh["bin"] = pd.cut(sh["per_child"], [-np.inf, 8_000, 30_000, 100_000, np.inf],
                       labels=bins, right=False)
    table = pd.crosstab(sh["csp"], sh["bin"], normalize="index") * 100
    reference = insee.loc[["father", "mother", "both_parents"], bins]
    print(pd.concat([table, reference.rename(index=lambda k: f"insee_{k}")]).round(1)
          .to_string())

    print("\nCSP des enfants (destinées sociales 2024, Insee), en % des enfants :\n")
    h = pd.DataFrame(heirs)
    print((pd.crosstab(h["csp"], h["heir_csp"], normalize="index") * 100).round(1)
          .to_string())

if __name__ == "__main__":
    main()
