"""
Outils du modèle pour le reste de la saisie : avoirs, épargne disponible,
projets, crédits, biens locatifs, changements professionnels, questionnaire de
risque.

Comme pour le profil et le budget, le modèle recopie ce que dit l'utilisateur
avec ses unités, et le code convertit : annualisation, pourcentages, annuité
d'un crédit (par les modèles de projets de l'application), rendement locatif.
Le texte des questions de risque vient du questionnaire de l'application, mot
pour mot : le modèle ne le reformule pas.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from functools import cache
from typing import Any

from financyou_assistant.draft import LISTS, Draft
from financyou_assistant.llm import ToolSpec

__all__ = ["DECLARE_NONE", "RISK_TOOL", "SECTION_HANDLERS", "SECTION_TOOLS", "section_missing"]

DECLARE_NONE = "declare_none"
RISK_TOOL = "risk_question"

_MONEY = {
    "type": "object", "additionalProperties": False, "required": ["amount", "per"],
    "properties": {"amount": {"type": "number", "minimum": 0},
                   "per": {"enum": ["month", "year"],
                           "description": "month si l'utilisateur parle par mois."}},
    "description": "Montant tel que dit par l'utilisateur, en euros, avec sa période.",
}
_EUROS = {"type": "number", "minimum": 0, "description": "En euros, tel que dit."}
_PCT = {"type": "number", "description": "En points de pourcentage, tel que dit : 3,5 % → 3.5."}
_YEARS = {"type": "integer", "minimum": 0, "maximum": 100}
_INDEX = {"type": "integer", "minimum": 0,
          "description": "Rang de l'élément dans sa liste, à partir de 0. Un rang existant "
                         "remplace l'élément ; le rang suivant le dernier en ajoute un."}
_NAME = {"type": "string", "minLength": 1, "description": "Nom court, dans les mots de "
                                                          "l'utilisateur."}
_SOURCES = {
    "type": "object", "additionalProperties": {"type": "string"},
    "description": "Pour chaque champ renseigné (sauf index, name et template), la phrase "
                   "exacte de l'utilisateur qui le justifie, recopiée mot pour mot.",
}
# Champs qu'aucune citation ne justifie : ils désignent l'élément, ils ne sont pas des valeurs.
QUOTE_EXEMPT = {"index", "name", "template", "sources"}

# Rubriques dont l'utilisateur peut dire qu'il n'a rien.
NONE_SECTIONS = ("holdings", "projects", "loans", "properties", "work_changes", "risk")


def _schema(properties: dict[str, Any], required: tuple[str, ...]) -> dict[str, Any]:
    return {"type": "object", "additionalProperties": False,
            "required": ["sources", *required],
            "properties": {**properties, "sources": _SOURCES}}


@cache
def _placements() -> dict[str, str]:
    """Placements du contrat de saisie, avec leur libellé dans le catalogue."""
    from investment_calculator.placement_catalog import PACKAGE_CATALOG_DIR
    from investment_calculator.saisie import SCHEMA_PATH

    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    ids = schema["$defs"]["holding"]["properties"]["placement"]["enum"]
    catalog = json.loads((PACKAGE_CATALOG_DIR / "fr-2026.json").read_text(encoding="utf-8"))
    labels = {p["id"]: p.get("label", p["id"]) for p in catalog["placements"]}
    return {i: labels.get(i, i) for i in ids}


def _templates() -> Any:
    from web_ui.project_templates import TEMPLATES

    return TEMPLATES


# Période des réponses de modèle de projet qui sont des flux ; les autres
# montants sont versés en une fois.
_FLOWS = {("care_home", "monthly"): "month", ("studies", "annual_cost"): "year",
          ("upkeep", "upkeep"): "year", ("energy_works", "saving"): "year",
          ("income_investment", "income"): "year", ("custom", "annual"): "year"}


def _template_text() -> str:
    lines = []
    for key, template in _templates().items():
        fields = ", ".join(f"{f.key} ({f.label})" for f in template.fields)
        lines.append(f"- {key} : {template.label}. Réponses : {fields}.")
    return "\n".join(lines)


def _tools() -> list[ToolSpec]:
    placements = _placements()
    return [
        ToolSpec("set_holding", "Un avoir déjà placé, qui reste dans son placement. "
                 "Placements possibles : " + " ; ".join(f"{k} = {v}" for k, v in
                                                       placements.items()) + ".",
                 _schema({
                     "index": _INDEX,
                     "placement": {"enum": list(placements)},
                     "value": {**_EUROS, "description": "Valeur actuelle (€)."},
                     "contributions": {**_EUROS, "description": "Total des versements faits "
                                                                "depuis l'ouverture (€)."},
                     "years_held": {"type": "number", "minimum": 0, "maximum": 100,
                                    "description": "Depuis combien d'années l'enveloppe est "
                                                   "ouverte."},
                 }, ("index", "placement", "value", "contributions", "years_held"))),
        ToolSpec("set_available_savings", "Épargne déjà disponible pour financer les projets, "
                 "en plus des avoirs placés (0 si aucune).",
                 _schema({"amount": _EUROS}, ("amount",))),
        ToolSpec("set_project", "Un projet daté, décrit par un modèle de projet et les "
                 "réponses à ses questions. Le programme calcule les versements, et "
                 "l'annuité d'une dépense à crédit. Un montant de flux (par mois ou par "
                 "an) se donne avec sa période ; un montant versé en une fois, en nombre. "
                 "Les durées sont en années, « dans combien d'années » compte à partir "
                 "d'aujourd'hui (0 = cette année), les taux en points. Modèles :\n"
                 + _template_text(),
                 _schema({
                     "index": _INDEX, "name": _NAME,
                     "template": {"enum": list(_templates())},
                     "answers": {"type": "object", "additionalProperties": {
                         "anyOf": [{"type": "number", "minimum": 0}, _MONEY]}},
                     "funding_priority": {"enum": ["essential", "important", "optional"],
                                          "description": "Seulement si l'utilisateur dit à "
                                                         "quel point le projet doit être "
                                                         "financé : indispensable, important, "
                                                         "facultatif."},
                 }, ("index", "name", "template", "answers"))),
        ToolSpec("set_loan", "Un crédit en cours autre que celui de la résidence principale "
                 "(auto, consommation, travaux).",
                 _schema({
                     "index": _INDEX, "name": _NAME,
                     "payment": {**_MONEY, "description": "Échéance, avec sa période."},
                     "rate_pct": {**_PCT, "minimum": 0, "maximum": 30},
                     "years_left": {"type": "integer", "minimum": 0, "maximum": 50,
                                    "description": "Années de remboursement restantes."},
                 }, ("index", "name", "payment", "rate_pct", "years_left"))),
        ToolSpec("set_rental_property", "Un bien acheté à crédit, cette année ou plus tard, "
                 "et loué nu (ou non loué : loyer à 0). Le programme calcule le rendement "
                 "brut à partir du loyer et du coût total.",
                 _schema({
                     "index": _INDEX, "name": _NAME,
                     "purchase_in_years": {**_YEARS, "maximum": 60,
                                           "description": "Achat dans combien d'années "
                                                          "(0 = cette année)."},
                     "total_cost": {**_EUROS, "description": "Coût total de l'achat, frais "
                                                             "compris (€)."},
                     "property_value": {**_EUROS, "description": "Valeur du bien hors frais "
                                                                 "(€)."},
                     "down_payment": {**_EUROS, "description": "Apport (€)."},
                     "loan_rate_pct": {**_PCT, "minimum": 0, "maximum": 30},
                     "loan_years": {"type": "integer", "minimum": 0, "maximum": 40},
                     "rent": {**_MONEY, "description": "Loyer HORS charges, avec sa période ; "
                                                       "0 si le bien n'est pas loué."},
                     "collected_pct": {**_PCT, "minimum": 0, "maximum": 100,
                                       "description": "Part du loyer réellement encaissée "
                                                      "(vacance, impayés). Pas demandée si "
                                                      "le bien n'est pas loué."},
                     "owner_charges": {**_MONEY, "description": "Charges du propriétaire "
                                                                "(taxe foncière, copropriété, "
                                                                "entretien), avec leur période."},
                     "rent_growth_pct": {**_PCT, "minimum": -20, "maximum": 20,
                                         "description": "Hausse annuelle du loyer et des "
                                                        "charges au-delà de l'inflation."},
                     "landlord_status": {"enum": ["intermediate", "social", "very_social"],
                                         "description": "Seulement si l'utilisateur parle "
                                                        "d'un conventionnement (loyer "
                                                        "intermédiaire, social, très social)."},
                     "housing_type": {"enum": ["new", "renovated_old"],
                                      "description": "Neuf, ou ancien rénové. Seulement si "
                                                     "l'utilisateur le dit : ne le demandez "
                                                     "pas."},
                     "rental_regime": {"enum": ["micro_foncier", "real_regime"],
                                       "description": "Régime d'imposition des loyers du "
                                                      "foyer, pour tous ses biens loués."},
                 }, ("index", "name", "purchase_in_years", "total_cost", "property_value",
                     "down_payment", "loan_rate_pct", "loan_years", "rent", "owner_charges",
                     "rent_growth_pct"))),
        ToolSpec("set_work_change", "Un temps partiel ou un congé à venir : le salaire de "
                 "l'adulte est réduit pendant la période.",
                 _schema({
                     "index": _INDEX, "name": _NAME,
                     "earner": {"type": "integer", "minimum": 0, "maximum": 1,
                                "description": "0 : l'utilisateur ; 1 : son conjoint."},
                     "start_in_years": {**_YEARS, "description": "Début dans combien "
                                                                 "d'années (0 = cette année)."},
                     "years": {"type": "integer", "minimum": 1, "maximum": 100},
                     "worked_pct": {**_PCT, "minimum": 0, "maximum": 100,
                                    "description": "Part du temps travaillée : 80 pour un "
                                                   "temps partiel à 80 %, 0 pour un congé "
                                                   "sans solde."},
                 }, ("index", "name", "earner", "start_in_years", "years", "worked_pct"))),
        ToolSpec("remove_item", "Retire un élément saisi par erreur, quand l'utilisateur le "
                 "demande ou se corrige.", {
                     "type": "object", "additionalProperties": False,
                     "required": ["section", "index"],
                     "properties": {"section": {"enum": list(LISTS)}, "index": _INDEX}}),
        ToolSpec(DECLARE_NONE, "L'utilisateur a dit n'avoir rien dans cette rubrique, ou, "
                 "pour risk, ne pas vouloir répondre au questionnaire.",
                 _schema({"section": {"enum": list(NONE_SECTIONS)}}, ("section",))),
        ToolSpec(RISK_TOOL, "Questionnaire de risque de l'application. Appelez sans answer "
                 "pour poser la première question ; ensuite, à chaque réponse de "
                 "l'utilisateur, appelez avec answer (true s'il accepte), et la question "
                 "suivante lui est posée. Le texte des questions est fourni par le "
                 "programme : ne le reformulez pas.",
                 {"type": "object", "additionalProperties": False, "required": ["sources"],
                  "properties": {"answer": {"type": "boolean"}, "sources": _SOURCES}}),
    ]


SECTION_TOOLS: list[ToolSpec] = _tools()


def _annual(money: Mapping[str, Any]) -> float:
    return float(money["amount"]) * (12 if money["per"] == "month" else 1)


def _fraction(pct: float) -> float:
    return round(float(pct) / 100, 10)


def _holding(args: Mapping[str, Any], draft: Draft, sources: Mapping[str, str]) -> None:
    item = {"placement": args["placement"], "value": float(args["value"]),
            "contributions": float(args["contributions"]),
            "years_held": float(args["years_held"])}
    draft.set_item("holdings", args["index"], item, sources)


def _savings(args: Mapping[str, Any], draft: Draft, sources: Mapping[str, str]) -> None:
    draft.payload["available_savings"] = float(args["amount"])
    if "amount" in sources:
        draft.sources["available_savings"] = sources["amount"]
    draft.covered.add("available_savings")


def _project(args: Mapping[str, Any], draft: Draft, sources: Mapping[str, str]) -> None:
    from web_ui.project_templates import project_row

    template_id = args["template"]
    template = _templates()[template_id]
    keys = [f.key for f in template.fields]
    unknown = sorted(set(args["answers"]) - set(keys))
    if unknown:
        raise ValueError(f"réponses inconnues pour le modèle {template_id} : "
                         f"{', '.join(unknown)}. Réponses attendues : {', '.join(keys)}.")
    answers: dict[str, float] = {}
    for key, given in args["answers"].items():
        period = _FLOWS.get((template_id, key))
        if isinstance(given, Mapping):
            if period is None:
                raise ValueError(f"answers.{key} est versé en une fois : donnez un nombre, "
                                 "sans période.")
            yearly = _annual(given)
            answers[key] = yearly / 12 if period == "month" else yearly
        else:
            answers[key] = float(given)
    kinds = {f.key: f.kind for f in template.fields}
    for key, value in answers.items():
        if kinds[key] in ("year", "years") and value != int(value):
            raise ValueError(f"answers.{key} : {value} n'est pas un nombre entier d'années.")
    row = project_row(template_id, args["name"], answers)
    priority = args.get("funding_priority", template.suggested_priority)
    item = {**row, "funding_priority": priority, "template": template_id,
            "answers": {k: answers[k] for k in keys if k in answers}}
    draft.set_item("projects", args["index"], item, sources)


def _loan(args: Mapping[str, Any], draft: Draft, sources: Mapping[str, str]) -> None:
    item = {"name": args["name"], "annual_payment": _annual(args["payment"]),
            "rate": _fraction(args["rate_pct"]), "years_left": args["years_left"]}
    draft.set_item("loans", args["index"], item, sources)


def _property(args: Mapping[str, Any], draft: Draft, sources: Mapping[str, str]) -> None:
    rent = _annual(args["rent"])
    if rent > 0 and "collected_pct" not in args:
        raise ValueError("bien loué sans part du loyer encaissée : demandez-la "
                         "(vacance, impayés).")
    cost = float(args["total_cost"])
    if cost <= 0:
        raise ValueError("coût total nul : demandez le coût de l'achat, frais compris.")
    # Bien non loué : la part encaissée n'a pas d'effet, elle vaut 100 %.
    collected = _fraction(args["collected_pct"]) if "collected_pct" in args else 1.0
    item = {
        "name": args["name"], "price": cost, "down_payment": float(args["down_payment"]),
        "loan_rate": _fraction(args["loan_rate_pct"]), "loan_years": args["loan_years"],
        "gross_yield": rent / cost, "collected_share": collected,
        "annual_charges": _annual(args["owner_charges"]),
        "rent_growth": _fraction(args["rent_growth_pct"]),
        "purchase_year": args["purchase_in_years"],
        "market_value": float(args["property_value"]),
        "landlord_status": args.get("landlord_status"),
        "housing_type": args.get("housing_type"),
    }
    draft.set_item("properties", args["index"], item,
                   {k: v for k, v in sources.items() if k != "rental_regime"})
    if "rental_regime" in args:
        draft.payload["rental_regime"] = args["rental_regime"]
        draft.sources["rental_regime"] = sources["rental_regime"]
        draft.covered.add("rental_regime")


def _work_change(args: Mapping[str, Any], draft: Draft, sources: Mapping[str, str]) -> None:
    item = {"name": args["name"], "earner": args["earner"],
            "start_year": args["start_in_years"], "years": args["years"],
            "worked_share": _fraction(args["worked_pct"])}
    draft.set_item("work_changes", args["index"], item, sources)


def _remove(args: Mapping[str, Any], draft: Draft, sources: Mapping[str, str]) -> None:
    draft.remove_item(args["section"], args["index"])


def _declare_none(args: Mapping[str, Any], draft: Draft, sources: Mapping[str, str]) -> None:
    section = args["section"]
    if section == "risk":
        draft.payload["risk"] = None
    elif draft.payload[section]:
        raise ValueError(f"{section} contient déjà {len(draft.payload[section])} élément(s) : "
                         "retirez-les avec remove_item si l'utilisateur s'est corrigé.")
    draft.sources[section] = sources["section"]
    draft.covered.add(section)


def risk_question(draft: Draft) -> str | None:
    """Question de risque suivante, mot pour mot, ou ``None`` si le questionnaire est fini."""
    from web_ui.risk_view import current_question, question_text

    answers = list((draft.payload["risk"] or {}).get("answers") or [])
    cut = current_question(answers)
    return None if cut is None else question_text(cut)


def _risk(args: Mapping[str, Any], draft: Draft, sources: Mapping[str, str]) -> None:
    risk = draft.payload["risk"] or {"answers": [], "manual": None,
                                     "retirement_profile": None}
    if "answer" not in args:
        draft.payload["risk"] = risk
        return
    if risk_question(draft) is None and risk["answers"]:
        raise ValueError("le questionnaire est déjà terminé.")
    if "answer" not in sources:
        raise ValueError("answer : aucune citation. Citez la réponse de l'utilisateur.")
    index = len(risk["answers"])
    risk = {**risk, "answers": [*risk["answers"], args["answer"]]}
    draft.payload["risk"] = risk
    draft.sources[f"risk.answers[{index}]"] = sources["answer"]
    if risk_question(draft) is None:
        draft.covered.add("risk")


SECTION_HANDLERS: dict[str, Callable[[Mapping[str, Any], Draft, Mapping[str, str]], None]] = {
    "set_holding": _holding, "set_available_savings": _savings, "set_project": _project,
    "set_loan": _loan, "set_rental_property": _property, "set_work_change": _work_change,
    "remove_item": _remove, DECLARE_NONE: _declare_none, RISK_TOOL: _risk,
}


def section_missing(draft: Draft) -> list[str]:
    """Rubriques de la portée que la conversation n'a pas encore traitées."""
    missing = [s for s in draft.scope if s not in ("form", "budget")
               and s not in draft.covered and not (s in LISTS and draft.payload[s])]
    rented = any(p.get("gross_yield") for p in draft.payload["properties"])
    if "properties" in draft.scope and rented and "rental_regime" not in draft.covered:
        missing.append("rental_regime")
    return missing
