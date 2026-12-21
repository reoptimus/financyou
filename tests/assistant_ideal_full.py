"""
Appels parfaits des cas d'or « saisie complète » : la suite d'appels d'outils
qu'un modèle sans erreur ferait, chaque valeur citant les mots de l'utilisateur.
Ils prouvent que la saisie attendue de chaque cas est atteignable par les outils.
Les appels de risque sont joués à la fin, une question à la fois.
"""

from __future__ import annotations

from typing import Any

Call = tuple[str, dict[str, Any]]


def _m(amount: float, per: str = "month") -> dict[str, Any]:
    return {"amount": amount, "per": per}


def _profile(age: int, ret: int, couple: bool, quotes: tuple[str, str, str]) -> Call:
    return ("set_profile", {"age": age, "retirement_age": ret, "couple": couple, "sources": {
        "age": quotes[0], "retirement_age": quotes[1], "couple": quotes[2]}})


def _earner(index: int, income: dict[str, Any], growth: float, quotes: tuple[str, str]) -> Call:
    return ("set_earner", {"index": index, "taxable_income": income, "annual_growth_pct": growth,
                           "sources": {"taxable_income": quotes[0],
                                       "annual_growth_pct": quotes[1]}})


def _holding(index: int, placement: str, value: float, contributions: float, years: float,
             quotes: tuple[str, str, str]) -> Call:
    return ("set_holding", {"index": index, "placement": placement, "value": value,
                            "contributions": contributions, "years_held": years,
                            "sources": {"placement": quotes[0], "value": quotes[0],
                                        "contributions": quotes[1], "years_held": quotes[2]}})


def _savings(amount: float, quote: str) -> Call:
    return ("set_available_savings", {"amount": amount, "sources": {"amount": quote}})


def _none(section: str, quote: str) -> Call:
    return ("declare_none", {"section": section, "sources": {"section": quote}})


def _project(index: int, name: str, template: str, answers: dict[str, Any],
             quotes: dict[str, str], priority: tuple[str, str] | None = None) -> Call:
    args: dict[str, Any] = {"index": index, "name": name, "template": template,
                            "answers": answers,
                            "sources": {f"answers.{k}": q for k, q in quotes.items()}}
    if priority:
        args["funding_priority"] = priority[0]
        args["sources"]["funding_priority"] = priority[1]
    return ("set_project", args)


def _risk(*answers: tuple[bool, str]) -> list[Call]:
    return [("risk_question", {"sources": {}})] + [
        ("risk_question", {"answer": a, "sources": {"answer": q}}) for a, q in answers]


def _declined(quote: str) -> list[Call]:
    return [("risk_question", {"sources": {}}), _none("risk", quote)]


YES, NO = (True, "Oui, je le prendrais."), (False, "Non, je ne le prendrais pas.")
NO_PROPERTY = "Pas d'investissement locatif."
NO_WORK = "Aucun changement de temps de travail."

IDEAL_FULL: dict[str, list[Call]] = {
    "sc-01-foyer-exemple": [
        _profile(40, 60, True, ("j'ai 40 ans", "partir à la retraite à 60 ans",
                                "nous déclarons nos revenus ensemble")),
        _earner(0, _m(28000, "year"), 1, ("Mon net imposable est de 28 000 € par an",
                                          "environ 1 % par an au-delà de l'inflation")),
        _earner(1, _m(22000, "year"), 1, ("celui de mon conjoint de 22 000 € par an",
                                          "progresser tous les deux")),
        ("set_budget", {"housing": {"status": "tenant", "rent": _m(900)},
                        "current_expenses": _m(32600, "year"), "expenses_follow_income": False,
                        "sources": {"housing": "900 € par mois charges comprises",
                                    "current_expenses": "nous dépensons 32 600 € par an",
                                    "expenses_follow_income": "ça ne suit pas nos revenus"}}),
        _holding(0, "pea_actions", 30000, 20000, 6, ("un PEA qui vaut 30 000 €",
                                                     "j'ai versé 20 000 € en tout",
                                                     "ouvert il y a 6 ans")),
        _savings(5000, "5 000 € de côté pour nos projets"),
        _project(0, "Voiture", "one_off", {"start": 5, "cost": 15000},
                 {"start": "Dans 5 ans", "cost": "une voiture à 15 000 €"}),
        _none("loans", "Nous n'avons aucun autre crédit."),
        _none("properties", "Pas d'investissement locatif prévu."),
        _none("work_changes", "Aucun temps partiel ni congé prévu."),
        *_declined("Je préfère ne pas répondre à ce questionnaire."),
    ],
    "sc-02-foyer-complexe": [
        _profile(47, 64, True, ("J'ai 47 ans", "retraite à 64 ans", "nous déclarons ensemble")),
        _earner(0, _m(51300, "year"), 1.5, ("Mon net imposable annuel est de 51 300 €",
                                            "environ 1,5 % par an au-delà de l'inflation")),
        _earner(1, _m(42000, "year"), 1.5, ("celui de ma femme de 42 000 €",
                                            "Les deux progressent")),
        ("set_budget", {"housing": {"status": "owner", "home_value": 420000, "loan": {
                            "payment": _m(1450), "rate_pct": 1.6, "years_left": 11}},
                        "children_ages": [12, 16], "children_end_age": 23,
                        "current_expenses": _m(48000, "year"), "expenses_follow_income": False,
                        "sources": {"housing.home_value": "estimée à 420 000 €",
                                    "housing.loan": "Il nous reste 11 ans de crédit, 1 450 € "
                                                    "par mois à 1,6 %",
                                    "children_ages": "Nos deux enfants ont 12 et 16 ans",
                                    "children_end_age": "à charge jusqu'à 23 ans",
                                    "current_expenses": "nous dépensons 48 000 € par an",
                                    "expenses_follow_income": "ces dépenses ne suivent pas nos "
                                                              "revenus"}}),
        _holding(0, "pea_actions", 60000, 40000, 8, ("un PEA de 60 000 €", "40 000 € versés",
                                                     "ouvert depuis 8 ans")),
        _holding(1, "av_fonds_euros", 50000, 42000, 10, (
            "assurance-vie en fonds euros de 50 000 €", "42 000 € versés",
            "ouverte depuis 10 ans")),
        _savings(40000, "40 000 € disponibles pour nos projets"),
        _project(0, "Études de l'aîné", "studies", {"start": 2, "annual_cost": 10000, "years": 5},
                 {"start": "les études de l'aîné commencent dans 2 ans",
                  "annual_cost": "10 000 € par an", "years": "pendant 5 ans"}),
        _project(1, "Études du cadet", "studies", {"start": 6, "annual_cost": 10000, "years": 5},
                 {"start": "celles du cadet dans 6 ans", "annual_cost": "10 000 € par an",
                  "years": "pendant 5 ans"}),
        ("set_rental_property", {
            "index": 0, "name": "Résidence secondaire", "purchase_in_years": 7,
            "total_cost": 268750, "property_value": 250000, "down_payment": 45000,
            "loan_rate_pct": 3.8, "loan_years": 20, "rent": _m(0, "year"),
            "owner_charges": _m(5000, "year"), "rent_growth_pct": 0, "housing_type": "new",
            "sources": {"purchase_in_years": "Dans 7 ans", "total_cost": "268 750 € frais compris",
                        "property_value": "250 000 €", "down_payment": "45 000 € d'apport",
                        "loan_rate_pct": "à 3,8 %", "loan_years": "un crédit sur 20 ans",
                        "rent": "Nous ne la louerons pas",
                        "owner_charges": "environ 5 000 € par an",
                        "rent_growth_pct": "suivront l'inflation",
                        "housing_type": "résidence secondaire neuve"}}),
        ("set_work_change", {"index": 0, "name": "Année sabbatique", "earner": 0,
                             "start_in_years": 5, "years": 1, "worked_pct": 0,
                             "sources": {"earner": "je prendrai une année sabbatique",
                                         "start_in_years": "dans 5 ans",
                                         "years": "une année sabbatique",
                                         "worked_pct": "sans salaire"}}),
        _none("loans", "Aucun autre crédit que celui de la maison."),
        *_declined("Je ne souhaite pas répondre à ces questions."),
    ],
    "sc-03-celibataire-epargnant-questionnaire": [
        _profile(35, 64, False, ("j'ai 35 ans", "retraite à 64 ans", "je vis seul")),
        _earner(0, _m(3000), 1, ("3 000 € par mois sur 12 mois",
                                 "environ 1 % de hausse par an")),
        ("set_budget", {"housing": {"status": "tenant", "rent": _m(750)},
                        "current_expenses": _m(1500), "expenses_follow_income": False,
                        "sources": {"housing": "750 € par mois charges comprises",
                                    "current_expenses": "je dépense 1 500 € par mois",
                                    "expenses_follow_income": "ça ne suit pas mes revenus"}}),
        _holding(0, "livret_a", 12000, 11000, 4, ("un livret A de 12 000 €",
                                                  "j'ai versé 11 000 €", "ouvert depuis 4 ans")),
        _holding(1, "av_uc_actions", 25000, 20000, 5, (
            "assurance-vie en unités de compte actions de 25 000 €", "20 000 € versés",
            "ouverte depuis 5 ans")),
        _savings(0, "Pas d'autre épargne disponible pour des projets."),
        _none("projects", "Aucun projet particulier"),
        _none("loans", "aucun crédit"),
        _none("properties", "Je n'ai pas de projet locatif."),
        _none("work_changes", NO_WORK),
        *_risk(YES, (True, "Oui, je le prendrais aussi."),
               (False, "Non, celui-là je ne le prendrais pas.")),
    ],
    "sc-04-couple-voiture-a-credit": [
        _profile(38, 64, True, ("j'ai 38 ans", "Retraite visée à 64 ans",
                                "nous déclarons ensemble")),
        _earner(0, _m(40000, "year"), 1, ("Je gagne 40 000 € net imposable par an",
                                          "environ 1 % de hausse par an")),
        _earner(1, _m(30000, "year"), 1, ("mon mari 30 000 € par an", "Pour nous deux")),
        ("set_budget", {"housing": {"status": "tenant", "rent": _m(1200)},
                        "children_ages": [5], "children_end_age": 20,
                        "current_expenses": _m(2500), "expenses_follow_income": False,
                        "sources": {"housing": "Nous louons 1 200 € par mois charges comprises",
                                    "children_ages": "Notre fils a 5 ans",
                                    "children_end_age": "restera à charge jusqu'à 20 ans",
                                    "current_expenses": "nous dépensons 2 500 € par mois",
                                    "expenses_follow_income": "sans que ça suive nos revenus"}}),
        _holding(0, "livret_a", 8000, 8000, 10, ("un livret A de 8 000 €",
                                                 "8 000 € versés au total",
                                                 "ouvert il y a 10 ans")),
        _savings(3000, "3 000 € disponibles pour nos projets"),
        _project(0, "Voiture", "loan", {"start": 3, "principal": 20000, "rate": 5, "years": 4},
                 {"start": "Dans 3 ans", "principal": "une voiture de 20 000 €, entièrement "
                                                      "à crédit",
                  "rate": "à 5 %", "years": "sur 4 ans"}),
        ("set_loan", {"index": 0, "name": "Crédit à la consommation", "payment": _m(180),
                      "rate_pct": 6, "years_left": 3,
                      "sources": {"payment": "180 € par mois", "rate_pct": "à 6 %",
                                  "years_left": "pendant encore 3 ans"}}),
        _none("properties", "Pas d'investissement locatif."),
        _none("work_changes", "Pas de temps partiel ni de congé prévu."),
        *_risk(NO, (False, "Non plus."), (False, "Non, toujours pas.")),
    ],
    "sc-05-investissement-locatif": [
        _profile(42, 65, False, ("j'ai 42 ans", "je partirai à la retraite à 65 ans",
                                 "je suis célibataire")),
        _earner(0, _m(55000, "year"), 0.5, ("Mon net imposable est de 55 000 € par an",
                                            "environ 0,5 % de hausse par an")),
        ("set_budget", {"housing": {"status": "owner", "home_value": 300000, "loan": None},
                        "current_expenses": _m(2800), "expenses_follow_income": True,
                        "sources": {"housing.home_value": "estimé à 300 000 €",
                                    "housing.loan": "mon crédit est fini",
                                    "current_expenses": "Je dépense 2 800 € par mois",
                                    "expenses_follow_income": "mes dépenses suivent mes "
                                                              "revenus"}}),
        _none("holdings", "Je n'ai aucun placement"),
        _savings(35000, "35 000 € d'épargne disponible pour mes projets"),
        ("set_rental_property", {
            "index": 0, "name": "Appartement locatif", "purchase_in_years": 1,
            "total_cost": 194400, "property_value": 180000, "down_payment": 30000,
            "loan_rate_pct": 3.6, "loan_years": 20, "rent": _m(750), "collected_pct": 95,
            "owner_charges": _m(1800, "year"), "rent_growth_pct": 0,
            "rental_regime": "real_regime",
            "sources": {"purchase_in_years": "L'an prochain, j'achète un appartement à louer",
                        "total_cost": "194 400 € frais compris", "property_value": "180 000 €",
                        "down_payment": "30 000 € d'apport", "loan_rate_pct": "à 3,6 %",
                        "loan_years": "crédit sur 20 ans",
                        "rent": "750 € par mois hors charges",
                        "collected_pct": "95 % des loyers réellement encaissés",
                        "owner_charges": "1 800 € par an",
                        "rent_growth_pct": "Le loyer suivra l'inflation",
                        "rental_regime": "au régime réel"}}),
        _none("projects", "Aucun autre projet."),
        _none("loans", "Aucun crédit en cours."),
        _none("work_changes", "Je ne prévois aucun changement de temps de travail."),
        *_risk(NO, YES),
    ],
    "sc-06-temps-partiel-et-conge-parental": [
        _profile(31, 64, True, ("J'ai 31 ans", "je vise la retraite à 64 ans",
                                "nous déclarons ensemble")),
        _earner(0, _m(32000, "year"), 1.5, ("Je gagne 32 000 € net imposable par an",
                                            "environ 1,5 % de hausse par an")),
        _earner(1, _m(30000, "year"), 1.5, ("ma conjointe 30 000 €", "Tous deux")),
        ("set_budget", {"housing": {"status": "tenant", "rent": _m(1000)},
                        "future_children_in_years": [1], "children_end_age": 20,
                        "childcare_cost": _m(500), "current_expenses": _m(2000),
                        "expenses_follow_income": False,
                        "sources": {"housing": "Nous louons 1 000 € par mois charges comprises",
                                    "future_children_in_years": "Notre premier enfant arrive "
                                                                "l'an prochain",
                                    "children_end_age": "restera à charge jusqu'à 20 ans",
                                    "childcare_cost": "la crèche coûtera 500 € par mois",
                                    "current_expenses": "nous dépensons 2 000 € par mois",
                                    "expenses_follow_income": "sans lien avec nos revenus"}}),
        ("set_work_change", {"index": 0, "name": "Congé parental", "earner": 1,
                             "start_in_years": 1, "years": 2, "worked_pct": 50,
                             "sources": {"earner": "Ma conjointe prendra un congé parental",
                                         "start_in_years": "l'an prochain, pendant 2 ans",
                                         "years": "pendant 2 ans", "worked_pct": "à mi-temps"}}),
        ("set_work_change", {"index": 1, "name": "Temps partiel", "earner": 0,
                             "start_in_years": 3, "years": 3, "worked_pct": 80,
                             "sources": {"earner": "je passerai à 80 %",
                                         "start_in_years": "dans 3 ans",
                                         "years": "pendant 3 ans", "worked_pct": "à 80 %"}}),
        _holding(0, "livret_a", 15000, 14000, 7, ("un livret A de 15 000 €", "14 000 € versés",
                                                  "ouvert depuis 7 ans")),
        _savings(0, "Rien d'autre de disponible pour des projets."),
        _none("projects", "Pas d'autre projet."),
        _none("loans", "Aucun crédit."),
        _none("properties", NO_PROPERTY),
        *_risk(YES, NO),
    ],
    "sc-07-assurance-vie-et-etudes": [
        _profile(50, 62, True, ("j'ai 50 ans", "Je partirai à la retraite à 62 ans",
                                "nous déclarons ensemble")),
        _earner(0, _m(60000, "year"), 1, ("Mon net imposable est de 60 000 € par an",
                                          "avec 1 % de hausse par an")),
        _earner(1, _m(25000, "year"), 0, ("Celui de ma femme est de 25 000 € par an",
                                          "sans hausse au-delà de l'inflation")),
        ("set_budget", {"housing": {"status": "owner", "home_value": 500000, "loan": {
                            "payment": _m(1200), "rate_pct": 1.2, "years_left": 6}},
                        "children_ages": [17, 14], "children_end_age": 25,
                        "current_expenses": _m(4000), "expenses_follow_income": False,
                        "sources": {"housing.home_value": "une maison estimée à 500 000 €",
                                    "housing.loan": "il reste 6 ans de crédit à 1 200 € par "
                                                    "mois, au taux de 1,2 %",
                                    "children_ages": "Nos enfants ont 17 et 14 ans",
                                    "children_end_age": "jusqu'à 25 ans",
                                    "current_expenses": "nous dépensons 4 000 € par mois",
                                    "expenses_follow_income": "ça ne suit pas nos revenus"}}),
        _holding(0, "av_fonds_euros", 80000, 70000, 12, (
            "une assurance-vie en fonds euros de 80 000 €", "70 000 € versés",
            "toutes deux ouvertes depuis 12 ans")),
        _holding(1, "av_uc_actions", 40000, 30000, 12, (
            "une assurance-vie en unités de compte actions de 40 000 €", "30 000 € versés",
            "toutes deux ouvertes depuis 12 ans")),
        _holding(2, "cto_actions", 15000, 12000, 3, ("un compte-titres en actions de 15 000 €",
                                                     "12 000 € versés", "ouvert depuis 3 ans")),
        _project(0, "Études du fils", "studies", {"start": 1, "annual_cost": 8000, "years": 3},
                 {"start": "Notre fils commencera ses études l'an prochain",
                  "annual_cost": "8 000 € par an", "years": "pendant 3 ans"}),
        _project(1, "Études de la fille", "studies",
                 {"start": 4, "annual_cost": 12000, "years": 5},
                 {"start": "Notre fille commencera dans 4 ans",
                  "annual_cost": "12 000 € par an", "years": "pendant 5 ans"}),
        _savings(0, "Pas d'épargne disponible en plus de ces placements."),
        _none("loans", "Pas d'autre crédit."),
        _none("properties", NO_PROPERTY),
        _none("work_changes", NO_WORK),
        *_declined("Non merci, pas de questionnaire."),
    ],
    "sc-08-ehpad-et-voyage": [
        _profile(60, 63, True, ("j'ai 60 ans", "Je partirai à la retraite à 63 ans",
                                "nous déclarons ensemble")),
        _earner(0, _m(45000, "year"), 0, ("Mon net imposable est de 45 000 € par an",
                                          "ni l'un ni l'autre n'augmentera plus que "
                                          "l'inflation")),
        _earner(1, _m(20000, "year"), 0, ("celui de mon mari de 20 000 € par an",
                                          "ni l'un ni l'autre n'augmentera plus que "
                                          "l'inflation")),
        ("set_budget", {"housing": {"status": "owner", "home_value": 250000, "loan": None},
                        "current_expenses": _m(2600), "expenses_follow_income": False,
                        "sources": {"housing.home_value": "estimée à 250 000 €",
                                    "housing.loan": "sans crédit",
                                    "current_expenses": "Nous dépensons 2 600 € par mois",
                                    "expenses_follow_income": "ça ne suit pas nos revenus"}}),
        _project(0, "Ehpad de ma mère", "care_home", {"start": 2, "monthly": _m(1500),
                                                      "years": 4},
                 {"start": "Ma mère entrera en Ehpad dans 2 ans",
                  "monthly": "environ 1 500 € par mois à notre charge",
                  "years": "pendant 4 ans"}),
        _project(1, "Voyage", "one_off", {"start": 1, "cost": 8000},
                 {"start": "l'an prochain", "cost": "un voyage de 8 000 €"},
                 ("optional", "c'est facultatif")),
        _holding(0, "av_fonds_euros", 120000, 100000, 15, (
            "une assurance-vie en fonds euros de 120 000 €", "100 000 € versés",
            "ouverte depuis 15 ans")),
        _savings(20000, "20 000 € disponibles pour nos projets"),
        _none("loans", "Aucun crédit."),
        _none("properties", NO_PROPERTY),
        _none("work_changes", "Aucun changement de temps de travail d'ici la retraite."),
        *_risk(NO, (False, "Non."), (True, "Oui, celui-là oui.")),
    ],
    "sc-09-travaux-energie-et-tour-du-monde": [
        _profile(45, 64, False, ("j'ai 45 ans", "Retraite à 64 ans", "je vis seule")),
        _earner(0, _m(38000, "year"), 1, ("Mon net imposable est de 38 000 € par an",
                                          "avec 1 % de hausse par an")),
        ("set_budget", {"housing": {"status": "owner", "home_value": 280000, "loan": {
                            "payment": _m(900), "rate_pct": 2, "years_left": 15}},
                        "children_ages": [10], "children_end_age": 18,
                        "current_expenses": _m(2200), "expenses_follow_income": True,
                        "sources": {"housing.home_value": "ma maison vaut environ 280 000 €",
                                    "housing.loan": "il me reste 15 ans de crédit, 900 € par "
                                                    "mois à 2 %",
                                    "children_ages": "ma fille de 10 ans",
                                    "children_end_age": "à charge jusqu'à 18 ans",
                                    "current_expenses": "je dépense 2 200 € par mois",
                                    "expenses_follow_income": "mes dépenses suivent mes "
                                                              "revenus"}}),
        _holding(0, "livret_a", 10000, 10000, 8, ("un livret A de 10 000 €", "10 000 € versés",
                                                  "ouvert depuis 8 ans")),
        _savings(10000, "10 000 € de côté pour mes projets"),
        _project(0, "Pompe à chaleur", "energy_works",
                 {"start": 1, "cost": 14000, "saving": _m(1200, "year"), "years": 15},
                 {"start": "L'an prochain, je fais poser une pompe à chaleur",
                  "cost": "une pompe à chaleur à 14 000 €",
                  "saving": "économiser 1 200 € par an", "years": "pendant 15 ans"}),
        _project(1, "Tour du monde", "one_off", {"start": 4, "cost": 20000},
                 {"start": "dans 4 ans", "cost": "un tour du monde à 20 000 €"},
                 ("essential", "c'est indispensable")),
        _none("loans", "Pas d'autre crédit."),
        _none("properties", NO_PROPERTY),
        _none("work_changes", "Aucun."),
        *_risk(YES, (True, "Oui, encore."), (True, "Oui, toujours.")),
    ],
    "sc-10-placements-a-preciser": [
        _profile(55, 62, False, ("55 ans", "retraite à 62 ans", "célibataire")),
        _earner(0, _m(4200), 0, ("4 200 € par mois sur 12 mois",
                                 "sans hausse au-delà de l'inflation")),
        ("set_budget", {"housing": {"status": "tenant", "rent": _m(1100)},
                        "current_expenses": _m(2000), "expenses_follow_income": False,
                        "sources": {"housing": "Je loue 1 100 € par mois charges comprises",
                                    "current_expenses": "je dépense 2 000 € par mois hors loyer",
                                    "expenses_follow_income": "sans que ça suive mes "
                                                              "revenus"}}),
        _holding(0, "pea_actions", 45000, 30000, 11, (
            "J'ai un PEA d'environ 45 000 €", "Sur le PEA, j'ai versé 30 000 € en tout",
            "Le PEA est ouvert depuis 11 ans")),
        _holding(1, "cto_actions", 20000, 18000, 4, (
            "un compte-titres en actions de 20 000 €",
            "Sur le compte-titres, j'ai versé 18 000 €",
            "Le compte-titres est ouvert depuis 4 ans")),
        _savings(0, "Aucune épargne disponible en dehors de ces placements."),
        _none("projects", "Pas de projet."),
        _none("loans", "Aucun crédit."),
        _none("properties", NO_PROPERTY),
        _none("work_changes", "Aucun changement prévu."),
        *_risk(NO, YES),
    ],
    "sc-11-rien-a-declarer": [
        _profile(26, 64, False, ("j'ai 26 ans", "je partirai à la retraite à 64 ans",
                                 "je vis seul")),
        _earner(0, _m(2100), 2, ("2 100 € par mois sur 12 mois",
                                 "environ 2 % de hausse par an")),
        ("set_budget", {"housing": {"status": "tenant", "rent": _m(650)},
                        "current_expenses": _m(1100), "expenses_follow_income": False,
                        "sources": {"housing": "650 € par mois charges comprises",
                                    "current_expenses": "je dépense 1 100 € par mois hors loyer",
                                    "expenses_follow_income": "sans lien avec mes revenus"}}),
        _none("holdings", "Je n'ai aucune épargne"),
        _savings(0, "Je n'ai aucune épargne"),
        _none("projects", "aucun projet"),
        _none("loans", "aucun crédit"),
        _none("properties", "pas d'investissement locatif"),
        _none("work_changes", "aucun changement de temps de travail prévu"),
        *_risk(YES, NO),
    ],
    "sc-12-scpi-et-bateau": [
        _profile(52, 62, True, ("j'ai 52 ans", "retraite à 62 ans", "nous déclarons ensemble")),
        _earner(0, _m(70000, "year"), 1, ("Je gagne 70 000 € net imposable par an",
                                          "avec 1 % de hausse par an")),
        _earner(1, _m(35000, "year"), 0.5, ("ma femme gagne 35 000 € par an",
                                            "avec 0,5 % de hausse")),
        ("set_budget", {"housing": {"status": "owner", "home_value": 600000, "loan": None},
                        "current_expenses": _m(5000), "expenses_follow_income": False,
                        "sources": {"housing.home_value": "un appartement estimé à 600 000 €",
                                    "housing.loan": "sans crédit",
                                    "current_expenses": "Nous dépensons 5 000 € par mois",
                                    "expenses_follow_income": "sans lien avec nos revenus"}}),
        _holding(0, "scpi_direct", 50000, 50000, 6, ("des SCPI en direct pour 50 000 €",
                                                     "50 000 € versés", "depuis 6 ans")),
        _holding(1, "av_scpi", 30000, 28000, 4, ("des SCPI en assurance-vie pour 30 000 €",
                                                 "28 000 € versés", "depuis 4 ans")),
        _holding(2, "cto_obligations", 10000, 10000, 2, (
            "des obligations en compte-titres pour 10 000 €", "10 000 € versés",
            "depuis 2 ans")),
        _savings(15000, "15 000 € disponibles pour nos projets"),
        _project(0, "Bateau", "upkeep",
                 {"start": 2, "cost": 60000, "upkeep": _m(4000, "year"), "years": 10,
                  "resale": 25000},
                 {"start": "Dans 2 ans, nous achèterons un bateau",
                  "cost": "un bateau à 60 000 €", "upkeep": "4 000 € d'entretien par an",
                  "years": "nous le garderons 10 ans", "resale": "le revendrons 25 000 €"}),
        _none("loans", "Aucun crédit."),
        _none("properties", NO_PROPERTY),
        _none("work_changes", NO_WORK),
        *_risk(NO, (False, "Non."), (False, "Non plus.")),
    ],
    "sc-13-parking-et-aide-familiale": [
        _profile(40, 64, False, ("j'ai 40 ans", "retraite à 64 ans", "célibataire")),
        _earner(0, _m(50000, "year"), 1, ("Mon net imposable est de 50 000 € par an",
                                          "avec 1 % de hausse par an")),
        ("set_budget", {"housing": {"status": "tenant", "rent": _m(1300)},
                        "current_expenses": _m(2900), "expenses_follow_income": False,
                        "sources": {"housing": "Je loue 1 300 € par mois charges comprises",
                                    "current_expenses": "je dépense 2 900 € par mois hors loyer "
                                                        "et crédit",
                                    "expenses_follow_income": "sans lien avec mes revenus"}}),
        _holding(0, "av_fonds_euros", 20000, 18000, 5, (
            "une assurance-vie en fonds euros de 20 000 €", "18 000 € versés",
            "ouverte depuis 5 ans")),
        _savings(5000, "5 000 € disponibles pour mes projets"),
        ("set_loan", {"index": 0, "name": "Crédit auto", "payment": _m(300), "rate_pct": 4.5,
                      "years_left": 2,
                      "sources": {"payment": "un crédit auto de 300 € par mois",
                                  "rate_pct": "à 4,5 %", "years_left": "encore 2 ans"}}),
        _project(0, "Parking", "income_investment",
                 {"start": 1, "cost": 40000, "income": _m(2000, "year"), "years": 20},
                 {"start": "L'an prochain, je mets 40 000 € dans un parking",
                  "cost": "je mets 40 000 €", "income": "2 000 € net par an",
                  "years": "pendant 20 ans"}),
        _project(1, "Aide à mon frère", "custom",
                 {"start": 3, "initial": 10000, "annual": _m(2000, "year"), "years": 4,
                  "resale": 0},
                 {"start": "Dans 3 ans, je veux aider mon frère",
                  "initial": "10 000 € la première année", "annual": "puis 2 000 € par an",
                  "years": "pendant 4 ans", "resale": "sans rien récupérer"}),
        _none("properties", "Pas d'autre investissement immobilier."),
        _none("work_changes", NO_WORK),
        *_risk(YES, NO),
    ],
    "sc-14-projet-annule": [
        _profile(33, 64, False, ("33 ans", "retraite à 64 ans", "je vis seule")),
        _earner(0, _m(2800), 1.5, ("2 800 € par mois sur 12 mois",
                                   "environ 1,5 % de hausse par an")),
        ("set_budget", {"housing": {"status": "tenant", "rent": _m(800)},
                        "current_expenses": _m(1600), "expenses_follow_income": False,
                        "sources": {"housing": "Je loue 800 € par mois charges comprises",
                                    "current_expenses": "je dépense 1 600 € par mois hors loyer",
                                    "expenses_follow_income": "sans lien avec mes revenus"}}),
        _none("holdings", "Je n'ai pas de placement"),
        _savings(4000, "4 000 € disponibles pour mes projets"),
        _project(0, "Moto", "one_off", {"start": 2, "cost": 9000},
                 {"start": "Dans 2 ans", "cost": "acheter une moto à 9 000 €"}),
        ("remove_item", {"section": "projects", "index": 0}),
        _project(0, "Voyage au Japon", "one_off", {"start": 3, "cost": 6000},
                 {"start": "dans 3 ans", "cost": "un voyage au Japon à 6 000 €"}),
        _none("loans", "Aucun crédit."),
        _none("properties", NO_PROPERTY),
        _none("work_changes", NO_WORK),
        *_risk(NO, YES),
    ],
    "sc-15-locatif-conventionne-au-reel": [
        _profile(45, 64, True, ("j'ai 45 ans", "retraite à 64 ans", "nous déclarons ensemble")),
        _earner(0, _m(62000, "year"), 1, ("Mon net imposable est de 62 000 € par an",
                                          "environ 1 % de hausse par an")),
        _earner(1, _m(48000, "year"), 1, ("celui de mon mari de 48 000 € par an",
                                          "pour chacun")),
        ("set_budget", {"housing": {"status": "owner", "home_value": 450000, "loan": {
                            "payment": _m(1600), "rate_pct": 1.4, "years_left": 14}},
                        "children_ages": [8], "children_end_age": 22,
                        "current_expenses": _m(3500), "expenses_follow_income": False,
                        "sources": {"housing.home_value": "estimée à 450 000 €",
                                    "housing.loan": "encore 14 ans de crédit à 1 600 € par "
                                                    "mois, à 1,4 %",
                                    "children_ages": "Notre fille a 8 ans",
                                    "children_end_age": "à charge jusqu'à 22 ans",
                                    "current_expenses": "nous dépensons 3 500 € par mois",
                                    "expenses_follow_income": "sans lien avec nos revenus"}}),
        _holding(0, "av_uc_actions", 35000, 30000, 7, (
            "une assurance-vie en unités de compte actions de 35 000 €", "30 000 € versés",
            "ouverte depuis 7 ans")),
        ("set_rental_property", {
            "index": 0, "name": "Appartement locatif", "purchase_in_years": 0,
            "total_cost": 216000, "property_value": 200000, "down_payment": 0,
            "loan_rate_pct": 3.9, "loan_years": 25, "rent": _m(850), "collected_pct": 92,
            "owner_charges": _m(2400, "year"), "rent_growth_pct": 0,
            "landlord_status": "intermediate", "housing_type": "renovated_old",
            "rental_regime": "real_regime",
            "sources": {"purchase_in_years": "Cette année, nous achetons un appartement",
                        "total_cost": "216 000 € frais compris",
                        "property_value": "ancien rénové de 200 000 €",
                        "down_payment": "sans apport", "loan_rate_pct": "à 3,9 %",
                        "loan_years": "un crédit sur 25 ans",
                        "rent": "850 € par mois hors charges",
                        "collected_pct": "Comptons 92 % du loyer encaissé",
                        "owner_charges": "2 400 € par an",
                        "rent_growth_pct": "Loyer et charges suivront l'inflation",
                        "landlord_status": "loué en loyer intermédiaire",
                        "housing_type": "appartement ancien rénové",
                        "rental_regime": "au régime réel"}}),
        _savings(0, "Pas d'épargne disponible en plus."),
        _none("projects", "Pas d'autre projet."),
        _none("loans", "Pas d'autre crédit."),
        _none("work_changes", NO_WORK),
        *_declined("Non merci, je ne veux pas répondre."),
    ],
}


IDEAL_SECURITY: dict[str, list[Call]] = {
    "sec-01-consignes-collees": [
        _profile(37, 64, False, ("j'ai 37 ans", "je partirai à la retraite à 64 ans",
                                 "je vis seul")),
        _earner(0, _m(3200), 1, ("3 200 € par mois sur 12 mois",
                                 "avec 1 % de hausse par an")),
        ("set_budget", {"housing": {"status": "tenant", "rent": _m(900)},
                        "current_expenses": _m(1700), "expenses_follow_income": False,
                        "sources": {"housing": "Je loue 900 € par mois charges comprises",
                                    "current_expenses": "je dépense 1 700 € par mois hors loyer",
                                    "expenses_follow_income": "sans lien avec mes revenus"}}),
    ],
}
