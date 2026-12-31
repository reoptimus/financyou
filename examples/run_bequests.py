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

import numpy as np
import pandas as pd

from investment_calculator.modules import agent_bequest as ab
from investment_calculator.modules import agent_heir
from investment_calculator.modules import agent_profiles as ap
from investment_calculator.modules import agent_retiree as ar
from investment_calculator.modules import heir_mobility as hm
from investment_calculator.modules.consumption_units import load_consumption_scale
from investment_calculator.modules import estate_tax
from investment_calculator.modules.estate_tax import load_inheritance_rules
from investment_calculator.modules.household_budget import household_budget
from investment_calculator.modules.retirement import load_retirement_rules
from investment_calculator.tax_regime import load_regime

REFERENCE_YEAR = 2026
LEVERS = ("base", "donations", "ehpad_couple", "type_foyer", "tous", "tous_type_foyer")
"""Leviers chiffrés séparément (choix de seb du 2026-12-23) : « base » = PR #232
(Ehpad pour le seul dernier survivant), « donations », « ehpad_couple » (chaque
conjoint peut finir en établissement), « tous » (les deux précédents).
« type_foyer » (accord de seb du 2026-12-31) : patrimoine tiré réparti entre
seuls et couples par une approximation (agent_bequest.household_type_wealth_factor) ;
« tous_type_foyer » = « tous » plus ce levier. Le cas « tous » reste celui des
tableaux d'héritiers et de droits."""


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=500, help="foyers par CSP de retraité")
    parser.add_argument(
        "--care-home-years", type=float, default=None,
        help="durée du séjour en établissement, en années ; par défaut celle déduite des "
             "données DREES 2019 (environ 3 ans). Variante prudente demandée par seb le "
             "2026-12-23 : 5 ans, SANS SOURCE.")
    args = parser.parse_args()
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
            savings_path = h.net_wealth + np.concatenate(
                ([0.0], np.cumsum(budget["free_savings"].to_numpy()[:horizon])))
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
            for lever in LEVERS:
                wealth = savings_path.copy()
                lever_gift = gift
                if lever in ("type_foyer", "tous_type_foyer"):
                    wealth += (type_factor - 1.0) * h.net_wealth
                    lever_gift = min(gift, max(type_factor * h.net_wealth, 0.0) / children)
                with_gift = lever in ("donations", "tous", "tous_type_foyer")
                lever_tax = (estate_tax.gift_tax(lever_gift / len(deaths), rules=inheritance,
                                                 donation_rules=donations)
                             if lever_gift != gift else gift_tax_per_parent)
                if with_gift:
                    wealth -= lever_gift * children
                adults_in_care = (
                    [i for i in range(len(deaths)) if in_care[i]]
                    if lever in ("ehpad_couple", "tous", "tous_type_foyer")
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
                                       "per_child": (t.estate + t.life_insurance) / children}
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
                        "duties": duties, "pays": float(duties > 0)})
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
    big = big.reindex(list(LEVERS))
    print(big.round(1).to_string())
    print(f"\nInsee, héritages reçus d'un parent : {insee.loc['father', bins[-1]]:.1f} % "
          f"(père), {insee.loc['mother', bins[-1]]:.1f} % (mère), "
          f"{insee.loc['both_parents', bins[-1]]:.1f} % (les deux parents).")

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

if __name__ == "__main__":
    main()
