"""
Part de l'assurance-vie dans l'optimum des agents, avec et sans la valeur de la
transmission (bequest_value), comparée aux données observées.

Même tirage que ``run_reform_experiment.py`` et ``diagnose_life_insurance.py``
(foyers par CSP, horizon jusqu'à la retraite borné à 5-30 ans, λ = γ de Cagetti
2003). Référence : AV évaluée à sa vraie échelle, rachats étalés sur la durée de
retraite du foyer (choix de seb du 2026-12-14). Variante : la même, chaque
placement valant la moyenne pondérée par la mortalité de son rachat et de ce
qu'il laisse aux enfants (poids de legs 1, choix de seb du 2026-12-18).

Hypothèses propres à ce script (déclarées, pas des données) :

- nombre d'enfants : Insee, enquête Famille et logements 2011 (agent_bequest),
  génération 1961-1965 par CSP pour les actifs nés après 1965 (hors enquête) ;
- patrimoine au décès, pour le taux marginal des droits : patrimoine net tiré
  plus les versements du plan, en euros d'aujourd'hui ;
- couple : un contrat d'assurance-vie sur chaque tête, enfants bénéficiaires, donc
  deux abattements du 990 I par enfant (choix de seb du 2026-12-18) ;
- foyer sans enfant : transmission non valorisée par défaut ; avec
  ``--childless-heirs nephews_nieces`` (cas central choisi par seb le 2026-12-18) ou
  ``siblings`` (robustesse), héritiers de ce lien (inheritance.other_heirs), au
  nombre de ``--childless-heir-count`` (1 par défaut : aucune source sur leur
  nombre). Barèmes validés par seb le 2026-12-18.

Cibles observées (affichées, pas calées) : détention d'assurance-vie par CSP,
Insee 2021 (IP1899, market_data/insee/agents/detention_actifs_csp_2021.csv) ;
part de l'assurance-vie dans les flux de placement des ménages, comparable aux
versements du modèle (un flux, pas un encours) : collecte nette d'assurance-vie
hors épargne retraite (ACPR, « L'assurance-vie en 2025 », mai 2026 : 44,0 Md€
en 2025, 22,8 Md€ en 2024) rapportée au flux net des principaux placements
financiers (Banque de France, Stat Info « Épargne des ménages 2025T4 », mai
2026 : 128,4 Md€ en 2025, 129,3 Md€ en 2024). L'encours (32,9 % du patrimoine
financier, assurance-vie et épargne retraite) n'est pas comparable à des
versements. Part des UC dans les primes d'assurance-vie (versements bruts, pas
la collecte nette, que les rachats sur le fonds en euros font baisser) : 38,3 %
en 2025, 37,9 % en 2024 (ACPR, même étude, p. 8).

Variante ``--uc-bonus`` (choix de seb du 2026-12-18) : le fonds en euros sert le
taux sans bonification, et la bonification si les UC font assez des versements
au contrat (``support.uc_linked_bonus`` du catalogue,
:func:`policy_experiment.optimal_allocation_uc_bonus`). ``--bonus-years`` et
``--min-uc-share`` remplacent les valeurs du catalogue (sensibilité).

Usage : python examples/run_life_insurance_bequest.py [--n 40] [--scenarios 1000]
"""

from __future__ import annotations

import argparse
import time
from dataclasses import replace

import numpy as np
import pandas as pd

from investment_calculator.modules import agent_bequest as ab
from investment_calculator.modules import agent_household as ah
from investment_calculator.modules import agent_profiles as ap
from investment_calculator.modules import benchmark_consumption as bc
from investment_calculator.modules import policy_experiment as pe
from investment_calculator.modules.bequest_value import (
    BequestValuation,
    last_death_distribution,
    other_heir_tax_rates,
    transmitted_share,
)
from investment_calculator.modules.consumption_units import load_consumption_scale
from investment_calculator.modules.estate_tax import (
    load_death_social_contributions,
    load_inheritance_rules,
    load_other_heir_rules,
)
from investment_calculator.modules.heir_returns import heir_tax_rates
from investment_calculator.modules.household_tax import household_shares, marginal_rate
from investment_calculator.modules.net_returns import TaxProfile
from investment_calculator.modules.placements import build_gross_placements, load_uc_linked_bonus
from investment_calculator.modules.retirement import load_retirement_rules
from investment_calculator.modules.scenario_generator import ScenarioGenerator
from investment_calculator.placement_catalog import load_placement_catalog

REFERENCE_YEAR = 2026
BEQUEST_WEIGHT = 1.0  # choix de seb du 2026-12-18
# Collecte nette AV hors épargne retraite (ACPR) / flux net des placements (BdF), Md€.
OBSERVED_FLOW_SHARE = {2024: 22.8 / 129.3, 2025: 44.0 / 128.4}
# Part des UC dans les primes d'assurance-vie (ACPR, « L'assurance-vie en 2025 », p. 8).
OBSERVED_UC_PREMIUM_SHARE = {2024: 0.379, 2025: 61.0 / 159.1}


def _quotients(csp: str, sex: str) -> np.ndarray:
    if sex == "?":
        mean: np.ndarray = 0.5 * (ap.csp_survival(csp, "F") + ap.csp_survival(csp, "M"))
        return mean
    return ap.csp_survival(csp, sex)


def _sexes(h: ah.AgentHousehold) -> list[str]:
    sexes = list(h.earner_sexes)
    return sexes + ["?"] * max(h.adults - len(sexes), 0)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=40, help="foyers par CSP")
    parser.add_argument("--scenarios", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", default="outputs/assurance_vie_transmission.csv")
    parser.add_argument("--childless-heirs", default="none",
                        choices=("none", "nephews_nieces", "siblings"),
                        help="héritiers d'un foyer sans enfant (none : non valorisé)")
    parser.add_argument("--childless-heir-count", type=int, default=1)
    parser.add_argument("--allow-unvalidated", action="store_true",
                        help="accepter inheritance.other_heirs non validé (essai)")
    parser.add_argument("--uc-bonus", action="store_true",
                        help="variante : bonification du fonds en euros liée aux UC")
    parser.add_argument("--allow-unvalidated-bonus", action="store_true",
                        help="accepter uc_linked_bonus non validé (essai)")
    parser.add_argument("--bonus-years", type=int, default=None,
                        help="années de bonification (remplace le catalogue)")
    parser.add_argument("--min-uc-share", type=float, default=None,
                        help="part minimale d'UC (remplace le catalogue)")
    args = parser.parse_args()
    t0 = time.time()
    gen = ScenarioGenerator(random_seed=args.seed).generate({
        "num_scenarios": args.scenarios, "time_horizon": 30, "timestep": 1.0,
        "use_stochastic": True, "currency": "EUR", "filter_explosive_rates": False,
        "yield_curve_id": "eiopa-fr-2026-09"})
    catalog = load_placement_catalog("fr-2026")
    regime = catalog.regime
    rules = load_inheritance_rules(regime)
    social = load_death_social_contributions(regime)
    other = (None if args.childless_heirs == "none" else
             load_other_heir_rules(args.childless_heirs, regime,
                                   allow_unvalidated=args.allow_unvalidated))
    gross = build_gross_placements(gen["scenarios"], catalog)
    rule = None
    if args.uc_bonus:
        rule = load_uc_linked_bonus(catalog, allow_unvalidated=args.allow_unvalidated_bonus)
        if args.bonus_years is not None:
            rule = replace(rule, bonus_years=args.bonus_years)
        if args.min_uc_share is not None:
            rule = replace(rule, min_uc_share=args.min_uc_share)
        print(f"Variante bonification : {rule}")
        without_bonus = build_gross_placements(gen["scenarios"], catalog, uc_bonus=rule)
        with_bonus = build_gross_placements(gen["scenarios"], catalog, uc_bonus=rule,
                                            bonus_active=True)
    scale, retirement = load_consumption_scale(), load_retirement_rules()
    rng = np.random.default_rng(args.seed)
    rng_children = np.random.default_rng([args.seed, 2])
    rows = []
    for csp in ah.SAVINGS_GROUP:
        gamma = bc.lifecycle_preferences(csp).risk_aversion
        for i in range(args.n):
            h = ah.draw_household(csp, rng, regime, scale, income_growth=0.0,
                                  retirement=retirement, reference_year=REFERENCE_YEAR)
            # Tirage des enfants fait pour chaque foyer, pour garder les mêmes tirages.
            birth = min(max(REFERENCE_YEAR - h.age, ab.FIRST_GENERATION), ab.LAST_GENERATION)
            children = ab.draw_children(csp, birth, rng_children)
            years = min(e.retirement_year or 30 for e in h.earners)
            horizon = int(min(max(years, 5), 30))
            total = h.current_savings * horizon
            if total <= 0:
                continue
            taxable = sum(e.taxable_income for e in h.earners)
            shares = household_shares(regime, adults=h.adults, dependents=len(h.child_ages))
            spread = ah.retirement_duration(h)
            profile = TaxProfile(invested_amount=total, couple=h.adults == 2,
                                 marginal_income_tax_rate=marginal_rate(regime, taxable, shares),
                                 withdrawal_years=spread)
            deaths = last_death_distribution([_quotients(csp, s) for s in _sexes(h)], h.age)
            phi = transmitted_share(deaths, horizon, spread)
            row: dict[str, object] = {
                "csp": csp, "agent": i, "age": h.age, "horizon": horizon,
                "withdrawal_years": spread, "contributions": total,
                "net_wealth": h.net_wealth, "children": children, "phi": phi,
                "holds_av": bool(h.holdings.get("life_insurance", False)),
            }
            w, _, _ = pe.optimal_allocation(gross, catalog, profile, horizon, total, gamma,
                                            at_wrapper_scale=True)
            row["av_ref"] = float(w.filter(like="av_").sum())
            heirs = children if children >= 1 else (
                args.childless_heir_count if other is not None else 0)
            if heirs >= 1:
                estate = h.net_wealth + total
                rates = (heir_tax_rates(rules, social, estate_share=estate / heirs,
                                        life_insurance_share=0.0) if children >= 1 else
                         other_heir_tax_rates(rules, other, social,  # type: ignore[arg-type]
                                              estate_share=estate / heirs))
                row["estate_rate"] = rates.estate
                bequest = BequestValuation(share=phi, weight=BEQUEST_WEIGHT, rates=rates,
                                           children=heirs,
                                           allowance_per_beneficiary=rules.before_limit_allowance,
                                           insured=h.adults)
                if rule is None:
                    w, _, _ = pe.optimal_allocation(gross, catalog, profile, horizon, total,
                                                    gamma, at_wrapper_scale=True, bequest=bequest)
                else:
                    w, _, _, row["bonus"] = pe.optimal_allocation_uc_bonus(
                        without_bonus, with_bonus, catalog, rule, profile, horizon, total,
                        gamma, at_wrapper_scale=True, bequest=bequest)
                for pid, x in w.items():
                    row[f"w|{pid}"] = float(x)
            row["av_bequest"] = (float(sum(v for k, v in row.items()
                                           if k.startswith("w|av_")))
                                 if heirs >= 1 else row["av_ref"])
            rows.append(row)
        print(f"{csp} : fait ({time.time() - t0:.0f} s)", flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(args.out, index=False)
    report(df)


def report(df: pd.DataFrame) -> None:
    pd.set_option("display.width", 200)
    observed = pd.read_csv(ap.DATA_DIR / "detention_actifs_csp_2021.csv").set_index("csp")
    ouvriers = observed.loc[["ouvrier_qualifie", "ouvrier_non_qualifie"]]
    observed.loc["ouvrier"] = (ouvriers["life_insurance"] * ouvriers["share_households"]).sum() \
        / ouvriers["share_households"].sum()
    g = df.groupby("csp")
    table = pd.DataFrame({
        "foyers": g.size(),
        "sans_enfant": g.children.apply(lambda s: (s == 0).mean()),
        "phi_median": g.phi.median(),
        "taux_droits_median": g.estate_rate.median() if "estate_rate" in df else np.nan,
        "part_AV_ref": g.av_ref.mean(),
        "part_AV_transmission": g.av_bequest.mean(),
        "detient_AV_ref": g.av_ref.apply(lambda s: (s > 0.005).mean()),
        "detient_AV_transmission": g.av_bequest.apply(lambda s: (s > 0.005).mean()),
        "detention_Insee_2021": observed["life_insurance"].reindex(list(g.groups)) / 100,
    })
    print("\nAssurance-vie par CSP (part moyenne de l'allocation ; détention = part des "
          "foyers avec plus de 0,5 % en AV) :")
    print(table.round(3).to_string())
    weights = df.contributions
    for col in ("av_ref", "av_bequest"):
        print(f"Part de l'AV pondérée par les versements ({col}) : "
              f"{(df[col] * weights).sum() / weights.sum():.1%}")
    for year, share in OBSERVED_FLOW_SHARE.items():
        print(f"Observé {year} (collecte nette AV hors retraite / flux des placements des "
              f"ménages) : {share:.1%}")
    cols_av = [c for c in df.columns if c.startswith("w|av_")]
    if cols_av:
        av = (df[cols_av].sum(axis=1) * weights).sum()
        uc = (df[[c for c in cols_av if c != "w|av_fonds_euros"]].sum(axis=1) * weights).sum()
        print(f"Part des UC dans les versements d'AV (optimum avec transmission) : "
              f"{uc / av:.1%}" if av > 0 else "Aucun versement en AV.")
        for year, share in OBSERVED_UC_PREMIUM_SHARE.items():
            print(f"Observé {year} (UC / primes d'assurance-vie, ACPR) : {share:.1%}")
    if "bonus" in df:
        print(f"Foyers qui prennent la bonification : {df.bonus.fillna(False).mean():.1%}")
    bands = pd.cut(df.horizon, [4, 7, 12, 20, 30], labels=["5-7", "8-12", "13-20", "21-30"])
    print("\nPar horizon :")
    print(df.groupby(bands, observed=True)[["phi", "av_ref", "av_bequest"]].mean()
          .round(3).to_string())
    cols = [c for c in df.columns if c.startswith("w|")]
    if cols:
        print("\nOptimum avec transmission, poids moyen par placement et CSP :")
        w = df[cols]
        w.columns = [c[2:] for c in cols]
        print(w.groupby(df.csp).mean().round(3).to_string())


if __name__ == "__main__":
    main()
