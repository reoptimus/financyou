"""
Brouillon de saisie construit par l'assistant, avec la provenance de chaque valeur.

Le brouillon a la forme ``financyou-saisie/1`` : l'application l'applique tel
quel après validation par l'utilisateur. Chaque valeur écrite garde la phrase
de l'utilisateur dont elle vient, affichée sur l'écran de validation.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from investment_calculator.saisie import FORMAT

__all__ = ["Draft"]

_LISTS = ("holdings", "projects", "loans", "properties", "work_changes")


def _empty_payload() -> dict[str, Any]:
    return {"format": FORMAT, "form": None, **{k: [] for k in _LISTS},
            "available_savings": None, "budget": None, "rental_regime": "micro_foncier",
            "risk": None}


@dataclass
class Draft:
    """
    La saisie en cours et, par chemin de champ (« budget.earners[0].taxable_income »),
    la phrase de l'utilisateur qui la justifie.
    """

    payload: dict[str, Any] = field(default_factory=_empty_payload)
    sources: dict[str, str] = field(default_factory=dict)

    def update(self, section: str, values: Mapping[str, Any],
               sources: Mapping[str, str]) -> None:
        """
        Écrit ``values`` dans la rubrique ``section`` (« form », « budget » ou
        « budget.earners[i] ») ; les autres champs de la rubrique sont gardés.
        ``sources`` est indexé par nom de champ, relatif à la rubrique.
        """
        target = self._section(section)
        for name, value in values.items():
            target[name] = copy.deepcopy(value)
        for name, quote in sources.items():
            self.sources[f"{section}.{name}"] = quote

    def inputs(self) -> dict[str, Any]:
        """Copie de la saisie, prête pour :func:`investment_calculator.saisie.input_errors`."""
        return copy.deepcopy(self.payload)

    def _section(self, section: str) -> dict[str, Any]:
        if section in ("form", "budget"):
            if self.payload[section] is None:
                self.payload[section] = {"earners": []} if section == "budget" else {}
            target: dict[str, Any] = self.payload[section]
            return target
        prefix = "budget.earners["
        if section.startswith(prefix) and section.endswith("]"):
            index = int(section[len(prefix):-1])
            earners: list[dict[str, Any]] = self._section("budget")["earners"]
            if index > len(earners):
                raise ValueError(
                    f"Adulte {index + 1} saisi avant l'adulte {len(earners) + 1} : "
                    "renseignez les adultes dans l'ordre."
                )
            if index == len(earners):
                earners.append({})
            target = earners[index]
            return target
        raise ValueError(f"Rubrique {section!r} inconnue : « form », « budget » ou "
                         "« budget.earners[i] ».")
