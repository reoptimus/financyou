"""
Brouillon de saisie construit par l'assistant, avec la provenance de chaque valeur.

Le brouillon a la forme ``financyou-saisie/1`` : l'application l'applique tel
quel après validation par l'utilisateur. Chaque valeur écrite garde la phrase
de l'utilisateur dont elle vient, affichée sur l'écran de validation.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from investment_calculator.saisie import FORMAT

__all__ = ["FULL", "LISTS", "PROFILE_BUDGET", "Draft"]

LISTS = ("holdings", "projects", "loans", "properties", "work_changes")
# Rubriques que la conversation doit couvrir : le profil et le budget seuls
# (étape 3), ou toute la saisie.
PROFILE_BUDGET = ("form", "budget")
FULL = ("form", "budget", "holdings", "available_savings", "projects", "loans",
        "properties", "work_changes", "risk")


def _empty_payload() -> dict[str, Any]:
    return {"format": FORMAT, "form": None, **{k: [] for k in LISTS},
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
    scope: tuple[str, ...] = PROFILE_BUDGET
    # Rubriques traitées : un élément saisi, ou l'utilisateur a dit n'en avoir aucun.
    covered: set[str] = field(default_factory=set)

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

    def set_item(self, section: str, index: int, item: Mapping[str, Any],
                 sources: Mapping[str, str]) -> None:
        """
        Remplace l'élément ``index`` de la liste ``section``, ou l'ajoute en fin
        de liste ; ses anciennes citations sont effacées.

        Raises:
            ValueError: liste inconnue, ou indice au-delà de la fin de la liste.
        """
        items = self._list(section)
        if index > len(items):
            raise ValueError(f"{section}[{index}] saisi avant {section}[{len(items)}] : "
                             "numérotez les éléments à partir de 0, dans l'ordre.")
        if index == len(items):
            items.append({})
        items[index] = copy.deepcopy(dict(item))
        prefix = f"{section}[{index}]"
        self.sources = {k: v for k, v in self.sources.items()
                        if not (k == prefix or k.startswith(prefix + "."))}
        for name, quote in sources.items():
            self.sources[f"{prefix}.{name}"] = quote
        self.covered.add(section)

    def remove_item(self, section: str, index: int) -> None:
        """
        Retire l'élément ``index`` de ``section`` ; les citations des éléments
        suivants sont renumérotées.

        Raises:
            ValueError: liste inconnue ou élément absent.
        """
        items = self._list(section)
        if not 0 <= index < len(items):
            raise ValueError(f"{section}[{index}] n'existe pas : la liste compte "
                             f"{len(items)} élément(s).")
        del items[index]
        renumbered = {}
        for key, quote in self.sources.items():
            match = re.match(rf"{section}\[(\d+)\](.*)$", key)
            if not match:
                renumbered[key] = quote
            elif int(match.group(1)) != index:
                i = int(match.group(1))
                renumbered[f"{section}[{i - (i > index)}]{match.group(2)}"] = quote
        self.sources = renumbered

    def copy(self) -> Draft:
        """Copie indépendante, pour essayer un appel avant de le garder."""
        return Draft(copy.deepcopy(self.payload), dict(self.sources), self.scope,
                     set(self.covered))

    def inputs(self) -> dict[str, Any]:
        """Copie de la saisie, prête pour :func:`investment_calculator.saisie.input_errors`."""
        return copy.deepcopy(self.payload)

    def _list(self, section: str) -> list[dict[str, Any]]:
        if section not in LISTS:
            raise ValueError(f"Liste {section!r} inconnue : {', '.join(LISTS)}.")
        items: list[dict[str, Any]] = self.payload[section]
        return items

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
