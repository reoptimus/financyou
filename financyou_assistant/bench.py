"""
Banc des cas d'or : un utilisateur simulé rejoue chaque cas face au modèle
configuré, puis la saisie obtenue est comparée champ par champ à la saisie
attendue. Le banc mesure, il ne corrige rien.

Usage : ``python -m financyou_assistant.bench --runs 3 --json banc.json``, avec
la configuration LLM habituelle (``FINANCYOU_LLM_PROVIDER``, ``FINANCYOU_LLM_MODEL``…).
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import re
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from financyou_assistant.draft import FULL, LISTS, PROFILE_BUDGET, Draft
from financyou_assistant.llm import (
    AssistantTurn,
    LLMClient,
    LLMConfig,
    LLMResponse,
    ToolResults,
    ToolSpec,
    Turn,
    UserText,
    make_client,
)
from financyou_assistant.session import Reply, Session

__all__ = ["CASES_DIR", "Prices", "RunResult", "compare", "load_cases", "main", "run_case",
           "ordered", "scope_of", "summarize"]

logger = logging.getLogger(__name__)

CASES_DIR = Path("tests/golden_cases")
CASE_FORMAT = "financyou-cas-d-or/1"
ALREADY_SAID = "Je vous l'ai déjà dit."
# Noms d'outil qu'un modèle peut donner à un champ demandé, ramenés à ceux de la saisie.
_ALIASES = {"housing": "rent", "housing.rent": "rent", "years_to_retirement": "retirement_year",
            "replacement_rate_pct": "replacement_rate", "retirement_expenses_pct":
            "retirement_expenses_ratio"}
# Noms des arguments d'outil du reste de la saisie, ramenés aux champs de la saisie.
_FIELD_ALIASES = {"collected_pct": "collected_share", "rent_growth_pct": "rent_growth",
                  "purchase_in_years": "purchase_year", "total_cost": "price",
                  "property_value": "market_value", "owner_charges": "annual_charges",
                  "worked_pct": "worked_share", "start_in_years": "start_year",
                  "loan_rate_pct": "loan_rate", "amount": "available_savings"}


@dataclass
class Counter:
    """Enveloppe un client et compte appels et jetons."""

    inner: LLMClient
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def complete(self, system: str, history: Sequence[Turn],
                 tools: Sequence[ToolSpec]) -> LLMResponse:
        response = self.inner.complete(system, history, tools)
        self.calls += 1
        self.input_tokens += response.usage.input_tokens
        self.output_tokens += response.usage.output_tokens
        self.cache_read_tokens += response.usage.cache_read_tokens
        self.cache_write_tokens += response.usage.cache_write_tokens
        return response


@dataclass
class RunResult:
    """Une conversation rejouée : ce qui est juste, faux, manquant, et ce qu'elle a coûté."""

    case_id: str
    status: str
    correct: list[str] = field(default_factory=list)
    wrong: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    asked: list[str] = field(default_factory=list)
    not_asked: list[str] = field(default_factory=list)
    needless_questions: int = 0
    unmatched_fields: list[str] = field(default_factory=list)
    complete: bool = False
    error: str | None = None
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    seconds: float = 0.0
    transcript: list[str] = field(default_factory=list)

    @property
    def exact(self) -> bool:
        """Saisie identique à l'attendu, toutes les questions obligatoires posées."""
        return (not self.wrong and not self.missing and not self.not_asked
                and self.error is None)


@dataclass(frozen=True)
class Prices:
    """
    Tarifs du modèle mesuré, en dollars par million de jetons, donnés par
    l'appelant avec leur source : le banc n'en connaît aucun.
    """

    input: float
    output: float
    cache_read: float
    cache_write: float

    def cost(self, r: RunResult) -> float:
        """Coût d'un passage, en dollars."""
        return (r.input_tokens * self.input + r.output_tokens * self.output
                + r.cache_read_tokens * self.cache_read
                + r.cache_write_tokens * self.cache_write) / 1e6


def load_cases(directory: Path = CASES_DIR) -> list[dict[str, Any]]:
    """
    Les cas d'or du répertoire et de ses sous-répertoires, triés par nom.

    Raises:
        ValueError: répertoire vide ou cas d'un autre format ; le message nomme
            le fichier.
    """
    paths = sorted(directory.rglob("*.json"), key=lambda p: p.name)
    if not paths:
        raise ValueError(f"Aucun cas d'or dans {directory} : indiquez le bon répertoire "
                         "avec --cases.")
    cases = []
    for path in paths:
        case: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        if case.get("format") != CASE_FORMAT:
            raise ValueError(f"{path} n'est pas au format {CASE_FORMAT}.")
        cases.append(case)
    return cases


def _leaves(value: Any, path: str) -> Iterator[tuple[str, Any]]:
    if isinstance(value, Mapping):
        for key, sub in value.items():
            yield from _leaves(sub, f"{path}.{key}")
    elif isinstance(value, list) and value and all(isinstance(v, Mapping) for v in value):
        for i, sub in enumerate(value):
            yield from _leaves(sub, f"{path}[{i}]")
    else:
        yield path, value


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, int | float) and isinstance(b, int | float):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b, strict=True))
    return bool(a == b)


def scope_of(case: Mapping[str, Any]) -> tuple[str, ...]:
    """Portée du cas : profil et budget seuls, ou saisie complète."""
    return PROFILE_BUDGET if set(case["expected"]) <= set(PROFILE_BUDGET) else FULL


def ordered(document: Mapping[str, Any]) -> dict[str, Any]:
    """
    Les listes de la saisie triées par contenu, nom exclu : l'ordre dans lequel
    l'utilisateur cite ses placements ou ses projets ne compte pas.
    """
    def key(item: Any) -> str:
        if not isinstance(item, Mapping):
            return json.dumps(item)
        return json.dumps({k: v for k, v in item.items() if k != "name"}, sort_keys=True)

    return {k: sorted(v, key=key) if k in LISTS and isinstance(v, list) else v
            for k, v in document.items()}


def compare(got: Mapping[str, Any], expected: Mapping[str, Any]
            ) -> tuple[list[str], list[str], list[str]]:
    """
    Champs justes, faux et manquants de ``got`` par rapport à ``expected``, sur
    les rubriques de ``expected``. Un champ en trop compte comme faux : c'est une
    valeur inventée. Les noms donnés aux éléments (« Voiture ») ne sont pas
    comparés : ils n'entrent dans aucun calcul.
    """
    sections = list(expected)
    empty: dict[str, Any] = {k: {} if k in PROFILE_BUDGET else None for k in sections}
    want = {p[1:]: v for p, v in _leaves(ordered({k: expected[k] for k in sections}), "")
            if not p.endswith(".name")}
    have = {p[1:]: v for p, v in _leaves(ordered(
        {k: got.get(k) if got.get(k) is not None else empty[k] for k in sections}), "")
        if not p.endswith(".name")}
    correct: list[str] = []
    wrong: list[str] = []
    missing: list[str] = []
    for path, value in want.items():
        if path not in have:
            # Attendu nul mais rempli, ou attendu rempli mais nul : faux, pas manquant.
            (wrong if _shape_differs(path, have) and not _empty_parent(path, have)
             else missing).append(path)
        elif _same(have[path], value):
            correct.append(path)
        else:
            wrong.append(path)
    wrong += [p for p in have if p not in want and not _shape_differs(p, want)]
    return correct, wrong, missing


def _empty_parent(path: str, have: Mapping[str, Any]) -> bool:
    """Vrai si ``path`` est sous une liste encore vide (aucun adulte saisi) : manquant."""
    return any(v == [] and path.startswith(h + "[") for h, v in have.items())


def _shape_differs(path: str, other: Mapping[str, Any]) -> bool:
    """Vrai si ``other`` détaille ``path`` ou le contient : même champ, autre forme."""
    deeper = any(h.startswith(path + ".") or h.startswith(path + "[") for h in other)
    return deeper or any(path.startswith(h + ".") or path.startswith(h + "[") for h in other)


_TOP_LEVEL = {"rental_regime", "available_savings"}


def _canonical(name: str) -> str:
    name = re.sub(r"^(form|profile|budget)\.", "", name.strip())
    name = _ALIASES.get(name, name)
    head, _, last = name.rpartition(".")
    last = _FIELD_ALIASES.get(last, last)
    # Une rubrique de premier niveau citée sous un élément (« properties[0].rental_regime »).
    name = f"{head}.{last}" if head and last not in _TOP_LEVEL else last
    return re.sub(r"_pct$", "", name)


def _answer_key(name: str, answers: Mapping[str, str]) -> str | None:
    """La clé de ``answers`` visée par ``name``, préfixe et suffixe d'outil ignorés."""
    wanted = _canonical(name)
    return next((key for key in answers if _canonical(key) == wanted), None)


def run_case(case: Mapping[str, Any], client: LLMClient, max_turns: int = 24,
             clock: Callable[[], float] = time.perf_counter) -> RunResult:
    """
    Rejoue un cas : l'utilisateur simulé envoie d'abord tous les messages du
    cas, un par un, même si le modèle pose une question entre-temps. Ensuite, à
    chaque question, il donne les ``answers`` des champs demandés jusque-là
    sans réponse, ou répond qu'il l'a déjà dit.
    """
    counter = Counter(client)
    session = Session(counter, draft=Draft(scope=scope_of(case)))
    answers: Mapping[str, str] = case["answers"]
    queue = list(case["messages"])
    result = RunResult(case["id"], case.get("status", "?"))
    asked: set[str] = set()
    start = clock()
    reply: Reply = session.send(queue.pop(0))
    answered: set[str] = set()
    for _ in range(max_turns):
        if reply.error:
            result.error = reply.text
            break
        # Une question posée en texte libre vaut pour les champs encore manquants.
        fields = reply.asked_fields or (reply.open_fields if "?" in reply.text else ())
        if not fields:
            if not queue:
                break
            reply = session.send(queue.pop(0))
            continue
        keys = []
        for name in fields:
            key = _answer_key(name, answers)
            if key is None:
                result.unmatched_fields.append(name)
            elif key not in keys:
                keys.append(key)
        asked.update(keys)
        due = [k for k in answers if k in asked and k not in answered]
        if queue:
            # L'utilisateur finit d'abord son récit ; il précisera ensuite.
            reply = session.send(queue.pop(0))
        elif due:
            answered.update(due)
            reply = session.send(" ".join(answers[k] for k in due))
        else:
            result.needless_questions += 1
            reply = session.send(ALREADY_SAID)
    else:
        result.error = f"Conversation interrompue après {max_turns} échanges simulés."
    result.seconds = clock() - start
    result.correct, result.wrong, result.missing = compare(session.draft.inputs(),
                                                           case["expected"])
    result.asked = [f for f in case["must_ask"] if f in asked]
    result.not_asked = [f for f in case["must_ask"] if f not in asked]
    result.complete = session.is_complete()
    result.transcript = transcript(session.history)
    result.calls = counter.calls
    result.input_tokens = counter.input_tokens
    result.output_tokens = counter.output_tokens
    result.cache_read_tokens = counter.cache_read_tokens
    result.cache_write_tokens = counter.cache_write_tokens
    return result


def transcript(history: Sequence[Turn]) -> list[str]:
    """La conversation lisible : messages, appels d'outils et refus, sans le raisonnement."""
    lines = []
    for turn in history:
        if isinstance(turn, UserText):
            lines.append(f"U : {turn.text}")
        elif isinstance(turn, AssistantTurn):
            if turn.text:
                lines.append(f"A : {turn.text}")
            lines += [f"  → {c.name} {json.dumps(c.arguments, ensure_ascii=False)}"
                      for c in turn.tool_calls]
        elif isinstance(turn, ToolResults):
            lines += [f"  ← {r.content}" for r in turn.results if r.is_error]
    return lines


def summarize(results: Sequence[RunResult], prices: Prices | None = None) -> dict[str, Any]:
    """
    Agrégats du banc ; un banc vide est une erreur, pas un score de zéro. Sans
    tarifs, aucun coût n'est donné.
    """
    if not results:
        raise ValueError("Aucun résultat à agréger : le banc n'a rejoué aucun cas.")
    fields = sum(len(r.correct) + len(r.wrong) + len(r.missing) for r in results)
    must = sum(len(r.asked) + len(r.not_asked) for r in results)
    return {
        "runs": len(results),
        "exact_runs": sum(r.exact for r in results),
        "field_accuracy": sum(len(r.correct) for r in results) / fields,
        "wrong_fields": sum(len(r.wrong) for r in results),
        "missing_fields": sum(len(r.missing) for r in results),
        "must_ask_rate": (sum(len(r.asked) for r in results) / must) if must else None,
        "needless_questions": sum(r.needless_questions for r in results),
        "errors": sum(r.error is not None for r in results),
        "calls": sum(r.calls for r in results),
        "input_tokens": sum(r.input_tokens for r in results),
        "output_tokens": sum(r.output_tokens for r in results),
        "cache_read_tokens": sum(r.cache_read_tokens for r in results),
        "cache_write_tokens": sum(r.cache_write_tokens for r in results),
        "seconds": sum(r.seconds for r in results),
        "cost_usd": sum(prices.cost(r) for r in results) if prices else None,
        "cost_usd_per_conversation": (sum(prices.cost(r) for r in results) / len(results)
                                      if prices else None),
    }


def _table(results: Sequence[RunResult]) -> str:
    lines = [f"{'cas':<40} {'exact':>5} {'justes':>7} {'faux':>5} {'manq.':>5} "
             f"{'quest.':>7} {'appels':>6} {'s':>6}"]
    for r in results:
        total = len(r.correct) + len(r.wrong) + len(r.missing)
        must = len(r.asked) + len(r.not_asked)
        lines.append(f"{r.case_id:<40} {'oui' if r.exact else 'non':>5} "
                     f"{len(r.correct):>3}/{total:<3} {len(r.wrong):>5} {len(r.missing):>5} "
                     f"{len(r.asked):>3}/{must:<3} {r.calls:>6} {r.seconds:>6.1f}")
        for label, paths in (("faux", r.wrong), ("manquants", r.missing),
                             ("non demandés", r.not_asked)):
            if paths:
                lines.append(f"    {label} : {', '.join(paths)}")
        if r.error:
            lines.append(f"    erreur : {r.error}")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """Point d'entrée en ligne de commande ; rend 0 si tous les passages sont exacts."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("--cases", type=Path, default=CASES_DIR)
    parser.add_argument("--runs", type=int, default=1, help="Passages par cas.")
    parser.add_argument("--json", type=Path, help="Fichier où écrire le détail.")
    parser.add_argument("--prix", type=float, nargs=4,
                        metavar=("ENTREE", "SORTIE", "CACHE_LU", "CACHE_ECRIT"),
                        help="Tarifs du modèle en $ par million de jetons, pour le coût.")
    parser.add_argument("--verbose", action="store_true",
                        help="Affiche chaque conversation qui n'est pas exacte.")
    args = parser.parse_args(argv)
    config = LLMConfig.from_env()
    client = make_client(config)
    results = [run_case(case, client) for case in load_cases(args.cases)
               for _ in range(args.runs)]
    prices = Prices(*args.prix) if args.prix else None
    summary = summarize(results, prices)
    cache = "consignes et historique" if config.cache_history else "consignes seules"
    sys.stdout.write(f"{config.provider} / {config.model} / cache : {cache}\n"
                     f"{_table(results)}\n"
                     f"{json.dumps(summary, ensure_ascii=False, indent=2)}\n")
    if args.verbose:
        for r in results:
            if not r.exact:
                sys.stdout.write(f"\n--- {r.case_id}\n" + "\n".join(r.transcript) + "\n")
                if r.unmatched_fields:
                    sys.stdout.write(f"champs non reconnus : {r.unmatched_fields}\n")
    if args.json:
        args.json.write_text(json.dumps(
            {"provider": config.provider, "model": config.model,
             "cache_history": config.cache_history, "summary": summary,
             "runs": [asdict(r) | {"exact": r.exact} for r in results]},
            ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if summary["exact_runs"] == summary["runs"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
