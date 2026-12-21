"""
Outils du modèle pour remplir le profil et le budget.

Le modèle recopie ce que dit l'utilisateur, avec ses unités (« 2 600 € par
mois », « 1,8 % ») ; le code convertit (annualise, passe en fraction). Le
modèle ne fait donc aucun calcul. Chaque valeur cite la phrase dont elle vient.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from financyou_assistant.draft import FULL, PROFILE_BUDGET, Draft
from financyou_assistant.llm import ToolSpec
from financyou_assistant.sections import (
    QUOTE_EXEMPT,
    RISK_TOOL,
    SECTION_HANDLERS,
    SECTION_TOOLS,
    risk_question,
    section_missing,
)
from financyou_assistant.validation import form_errors, incomplete, missing_quotes

__all__ = ["ASK_USER", "TOOLS", "ToolOutcome", "draft_missing", "missing_fields", "run_tool",
           "tools_for"]

ASK_USER = "ask_user"

_MONEY = {
    "type": "object", "additionalProperties": False, "required": ["amount", "per"],
    "properties": {"amount": {"type": "number", "minimum": 0},
                   "per": {"enum": ["month", "year"],
                           "description": "month si l'utilisateur parle par mois."}},
    "description": "Montant tel que dit par l'utilisateur, en euros, avec sa période.",
}
_PCT = {"type": "number", "description": "En points de pourcentage, tel que dit : 1,8 % → 1.8."}
_SOURCES = {
    "type": "object", "additionalProperties": {"type": "string"},
    "description": "Pour chaque champ renseigné, la phrase exacte de l'utilisateur qui le "
                   "justifie, recopiée mot pour mot.",
}


def _schema(properties: dict[str, Any], required: Sequence[str] = ()) -> dict[str, Any]:
    return {"type": "object", "additionalProperties": False,
            "required": ["sources", *required],
            "properties": {**properties, "sources": _SOURCES}}


TOOLS = [
    ToolSpec("set_profile", "Profil de l'utilisateur : son âge, l'âge de départ à la retraite, "
             "l'imposition en couple, et les contraintes facultatives de répartition.",
             _schema({
                 "age": {"type": "integer", "minimum": 18, "maximum": 100,
                         "description": "Âge de l'utilisateur lui-même, pas du conjoint."},
                 "retirement_age": {"type": "integer", "minimum": 18, "maximum": 100},
                 "couple": {"type": "boolean",
                            "description": "Imposition commune (mariés ou pacsés)."},
                 "projection_end_age": {"type": "integer", "minimum": 19, "maximum": 110,
                                        "description": "Seulement si l'utilisateur veut projeter "
                                                       "au-delà de la retraite."},
                 "max_equity_pct": {**_PCT, "minimum": 0, "maximum": 100},
                 "min_bond_pct": {**_PCT, "minimum": 0, "maximum": 100},
             })),
    ToolSpec("set_earner", "Revenus d'un adulte du foyer. index 0 : l'utilisateur ; 1 : son "
             "conjoint. Le revenu est le net IMPOSABLE : un net à payer ne convient pas.",
             _schema({
                 "index": {"type": "integer", "minimum": 0, "maximum": 1},
                 "taxable_income": _MONEY,
                 "annual_growth_pct": {**_PCT, "minimum": -20, "maximum": 20,
                                       "description": "Hausse annuelle au-delà de l'inflation, "
                                                      "en points."},
                 "years_to_retirement": {"type": ["integer", "null"], "minimum": 0,
                                         "maximum": 60,
                                         "description": "Dans combien d'années cet adulte part "
                                                        "à la retraite. Seulement avec "
                                                        "replacement_rate_pct, quand "
                                                        "l'utilisateur parle de sa pension ; "
                                                        "null pour effacer."},
                 "replacement_rate_pct": {**_PCT, "minimum": 0, "maximum": 150,
                                          "description": "Pension en % du dernier revenu."},
             }, required=["index"])),
    ToolSpec("set_budget", "Logement, enfants et dépenses du foyer.", _schema({
        "housing": {
            "type": "object", "additionalProperties": False, "required": ["status"],
            "properties": {
                "status": {"enum": ["tenant", "owner"]},
                "rent": {**_MONEY, "description": "Loyer charges comprises (locataire)."},
                "home_value": {"type": "number", "minimum": 0,
                               "description": "Valeur estimée du bien (propriétaire), en euros."},
                "loan": {"type": ["object", "null"], "additionalProperties": False,
                         "required": ["payment", "rate_pct", "years_left"],
                         "description": "Crédit restant sur la résidence ; null s'il est payé.",
                         "properties": {"payment": _MONEY,
                                        "rate_pct": {**_PCT, "minimum": 0, "maximum": 30},
                                        "years_left": {"type": "integer", "minimum": 0,
                                                       "maximum": 50}}},
            },
        },
        "children_ages": {"type": "array", "items": {"type": "integer", "minimum": 0,
                                                     "maximum": 40}},
        "children_end_age": {"type": "integer", "minimum": 1, "maximum": 40,
                             "description": "Âge auquel les enfants cesseront d'être à charge."},
        "future_children_in_years": {"type": "array", "items": {"type": "integer", "minimum": 1,
                                                                "maximum": 40},
                                     "description": "Arrivée de chaque enfant à venir (ans)."},
        "childcare_cost": _MONEY,
        "current_expenses": {**_MONEY, "description": "Dépenses courantes HORS loyer, crédits "
                                                      "et impôts."},
        "expenses_follow_income": {"type": "boolean"},
        "retirement_expenses_pct": {**_PCT, "minimum": 0, "maximum": 200,
                                    "description": "Dépenses à la retraite en % des dépenses "
                                                   "actuelles (80 pour « 20 % de moins »)."},
    })),
    ToolSpec(ASK_USER, "Poser une question à l'utilisateur quand une valeur manque ou est "
             "ambiguë. Ne jamais deviner une valeur.", {
                 "type": "object", "additionalProperties": False,
                 "required": ["question", "fields"],
                 "properties": {"question": {"type": "string", "minLength": 1},
                                "fields": {"type": "array", "items": {"type": "string"},
                                           "description": "Chemins des champs visés, ex. "
                                                          "budget.earners[0].taxable_income."}},
             }),
]




def tools_for(scope: Sequence[str]) -> list[ToolSpec]:
    """Outils offerts au modèle : ceux du profil et du budget, et ceux du reste si la
    portée le demande."""
    return TOOLS if tuple(scope) == PROFILE_BUDGET else [*TOOLS, *SECTION_TOOLS]


@dataclass(frozen=True)
class ToolOutcome:
    """
    Réponse renvoyée au modèle ; ``question`` est posée à l'utilisateur, et
    ``fields`` nomme ce qu'elle demande quand c'est le programme qui la pose.
    """

    content: str
    is_error: bool = False
    question: str | None = None
    fields: tuple[str, ...] = ()


def _annual(money: Mapping[str, Any]) -> float:
    return float(money["amount"]) * (12 if money["per"] == "month" else 1)


def _fraction(pct: float | None) -> float | None:
    return None if pct is None else round(float(pct) / 100, 10)


def _profile(args: Mapping[str, Any], draft: Draft) -> dict[str, Any]:
    values: dict[str, Any] = {} if draft.payload["form"] else {
        "death_age": None, "death_age_random": False, "max_equity": None, "min_bond": None}
    for key in ("age", "retirement_age", "couple"):
        if key in args:
            values[key] = args[key]
    if "projection_end_age" in args:
        values["death_age"] = args["projection_end_age"]
    for key, name in (("max_equity_pct", "max_equity"), ("min_bond_pct", "min_bond")):
        if key in args:
            values[name] = _fraction(args[key])
    return values


def _earner(args: Mapping[str, Any], draft: Draft) -> dict[str, Any]:
    earners = (draft.payload["budget"] or {}).get("earners", [])
    values: dict[str, Any] = {} if args["index"] < len(earners) else {
        "retirement_year": None, "replacement_rate": None}
    if "taxable_income" in args:
        values["taxable_income"] = _annual(args["taxable_income"])
    if "annual_growth_pct" in args:
        values["annual_growth"] = _fraction(args["annual_growth_pct"])
    if "years_to_retirement" in args:
        values["retirement_year"] = args["years_to_retirement"]
    if "replacement_rate_pct" in args:
        values["replacement_rate"] = _fraction(args["replacement_rate_pct"])
    return values


def _budget(args: Mapping[str, Any], draft: Draft) -> dict[str, Any]:
    from web_ui.pipeline import dependent_years_from_ages, future_children

    current = draft.payload["budget"] or {}
    values: dict[str, Any] = {} if "children_ages" in current else {
        "rent": 0.0, "home": None, "dependent_years": [], "children_ages": [],
        "children_end_age": None, "future_children": [], "childcare_cost": None,
        "retirement_expenses_ratio": None}
    if "housing" in args:
        housing = args["housing"]
        if housing["status"] == "tenant":
            if "rent" not in housing:
                raise ValueError("locataire sans loyer : demandez le loyer, charges comprises.")
            values["rent"] = _annual(housing["rent"])
            values["home"] = {"owner": False, "value": None, "loan": None}
        else:
            if "home_value" not in housing:
                raise ValueError("propriétaire sans valeur du bien : demandez son estimation.")
            loan = housing.get("loan")
            values["rent"] = 0.0
            values["home"] = {"owner": True, "value": housing.get("home_value"), "loan": None if
                              not loan else {"annual_payment": _annual(loan["payment"]),
                                             "rate": _fraction(loan["rate_pct"]),
                                             "years_left": loan["years_left"]}}
    for key in ("children_ages", "children_end_age", "expenses_follow_income"):
        if key in args:
            values[key] = args[key]
    for key in ("childcare_cost", "current_expenses"):
        if key in args:
            values[key] = _annual(args[key])
    if "retirement_expenses_pct" in args:
        values["retirement_expenses_ratio"] = _fraction(args["retirement_expenses_pct"])
    merged = {**current, **values}
    arrivals = args.get("future_children_in_years",
                        [c["arrival_year"] for c in merged.get("future_children", [])])
    values["dependent_years"] = dependent_years_from_ages(merged["children_ages"],
                                                          merged["children_end_age"])
    values["future_children"] = future_children(arrivals, merged["children_end_age"])
    return values


_HANDLERS: dict[str, tuple[Callable[[Mapping[str, Any], Draft], dict[str, Any]],
                           Callable[[Mapping[str, Any]], str]]] = {
    "set_profile": (_profile, lambda a: "form"),
    "set_earner": (_earner, lambda a: f"budget.earners[{a['index']}]"),
    "set_budget": (_budget, lambda a: "budget"),
}


def run_tool(name: str, args: Mapping[str, Any], draft: Draft,
             user_messages: Sequence[str]) -> ToolOutcome:
    """
    Exécute un appel d'outil sur ``draft``. Un appel refusé ne modifie rien :
    le modèle reçoit la raison et doit corriger ou demander.
    """
    import jsonschema

    offered = tools_for(draft.scope)
    spec = next((t for t in offered if t.name == name), None)
    if spec is None:
        return ToolOutcome(f"Outil {name!r} inconnu : {', '.join(t.name for t in offered)}.",
                           True)
    errors = [f"{'/'.join(map(str, e.absolute_path)) or name} : {e.message}" for e in
              jsonschema.Draft202012Validator(spec.input_schema).iter_errors(dict(args))]
    if errors:
        return ToolOutcome("Arguments refusés :\n" + "\n".join(errors), True)
    if name == ASK_USER:
        return ToolOutcome("Question posée à l'utilisateur.", question=str(args["question"]))
    args = _sources_aliased(name, args)
    exempt = {"sources", "index"} if name in _HANDLERS else QUOTE_EXEMPT
    fields = [] if name == "remove_item" else [k for k in args if k not in exempt]
    given: Mapping[str, str] = args.get("sources", {})
    # Une citation par sous-champ (« housing.rent ») vaut pour le champ (« housing »).
    cited = {k: [q for key, q in given.items() if key == k or key.startswith(k + ".")]
             for k in fields}
    sources = {k: " … ".join(quotes) for k, quotes in cited.items() if quotes}
    # Effacer une valeur (null) ne demande pas de citation.
    unsourced = [k for k in fields if k not in sources and args[k] is not None]
    problems = [f"{k} : aucune citation. Citez la phrase de l'utilisateur, ou demandez-lui "
                "la valeur." for k in unsourced]
    problems += missing_quotes({key: q for key, q in given.items()
                                if any(key == k or key.startswith(k + ".") for k in fields)},
                               user_messages)
    if problems:
        return ToolOutcome("Valeurs refusées :\n" + "\n".join(problems), True)
    trial = draft.copy()
    quoted = {k: sources[k] for k in fields if k in sources}
    try:
        if name in _HANDLERS:
            convert, section = _HANDLERS[name]
            trial.update(section(args), convert(args, trial), quoted)
        else:
            SECTION_HANDLERS[name](args, trial, quoted)
    except ValueError as error:
        return ToolOutcome(f"Valeurs refusées : {error}", True)
    shape = [e for e in form_errors(trial.inputs()) if not incomplete(e)]
    if shape:
        return ToolOutcome("Valeurs refusées :\n" + "\n".join(shape), True)
    draft.payload, draft.sources, draft.covered = trial.payload, trial.sources, trial.covered
    if name == RISK_TOOL and (question := risk_question(draft)) is not None:
        rank = len(draft.payload["risk"]["answers"])
        return ToolOutcome("Question de risque posée à l'utilisateur, mot pour mot.",
                           question=question, fields=(f"risk.answers[{rank}]",))
    remaining = draft_missing(draft)
    done = " Saisie complète." if tuple(draft.scope) == FULL else " Profil et budget complets."
    return ToolOutcome("Enregistré." + (f" Encore à obtenir : {', '.join(remaining)}."
                                        if remaining else done))


def _sources_aliased(name: str, args: Mapping[str, Any]) -> Mapping[str, Any]:
    """
    Les citations sous les clés qu'un modèle choisit naturellement, ramenées à
    celles qu'attend l'outil : la rubrique elle-même pour « rien » (« loans »
    au lieu de « section »), la réponse d'un projet sans le préfixe
    « answers. ». Rien d'autre n'est déplacé.
    """
    sources = dict(args.get("sources") or {})
    if name == "declare_none" and "section" not in sources and args.get("section") in sources:
        sources["section"] = sources.pop(args["section"])
    elif name == "set_project":
        for key in list(sources):
            if key in (args.get("answers") or {}):
                sources[f"answers.{key}"] = sources.pop(key)
    else:
        return args
    return {**args, "sources": sources}


def draft_missing(draft: Draft) -> list[str]:
    """Ce qui manque encore au brouillon, dans sa portée."""
    return missing_fields(draft.inputs()) + section_missing(draft)


def missing_fields(inputs: Mapping[str, Any]) -> list[str]:
    """Champs du profil et du budget que l'application exige et qui manquent encore."""
    form = inputs.get("form") or {}
    budget = inputs.get("budget") or {}
    missing = [f"form.{k}" for k in ("age", "retirement_age", "couple") if k not in form]
    adults = 2 if form.get("couple") else 1
    earners = budget.get("earners") or []
    for i in range(adults):
        earner = earners[i] if i < len(earners) else {}
        missing += [f"budget.earners[{i}].{k}" for k in ("taxable_income", "annual_growth")
                    if k not in earner]
    if budget.get("home") is None:
        missing.append("budget.housing")
    missing += [f"budget.{k}" for k in ("current_expenses", "expenses_follow_income")
                if k not in budget]
    return missing
