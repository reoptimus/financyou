"""
Essayer l'assistant de saisie dans un terminal, en attendant sa page Streamlit.

    python examples/assistant_terminal.py

Écrivez comme à un conseiller ; « fin » arrête la conversation. Le brouillon
obtenu est enregistré dans ``brouillon_assistant.json`` : dans l'application,
« Recharger une saisie » le charge pour le vérifier et lancer la projection.

Configuration : la clé dans ANTHROPIC_API_KEY ; le modèle par défaut est
Claude Sonnet 5.5 (FINANCYOU_LLM_MODEL pour en changer).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from financyou_assistant.draft import FULL, Draft
from financyou_assistant.llm import LLMConfig, make_client
from financyou_assistant.session import Session
from financyou_assistant.tools import draft_missing

OUTPUT = Path("brouillon_assistant.json")


def main() -> int:
    config = LLMConfig.from_env()
    session = Session(make_client(config), draft=Draft(scope=FULL))
    print(f"Assistant FinancYou ({config.model}). Décrivez votre situation ; « fin » pour "
          "terminer.\n")
    while True:
        try:
            text = input("Vous : ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if text.lower() in {"fin", "quit", "exit"}:
            break
        if not text:
            continue
        reply = session.send(text)
        print(f"\nAssistant : {reply.text}\n")
        if reply.complete or reply.error:
            break
    inputs = session.draft.inputs()
    OUTPUT.write_text(json.dumps(inputs, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Brouillon enregistré dans {OUTPUT.resolve()}")
    print("Valeurs et phrases d'origine :")
    for path, quote in sorted(session.draft.sources.items()):
        print(f"  {path} : « {quote} »")
    if missing := draft_missing(session.draft):
        print(f"Encore à compléter dans l'application : {', '.join(missing)}")
    if problems := session.problems():
        print("À vérifier : " + " ; ".join(problems))
    return 0


if __name__ == "__main__":
    sys.exit(main())
