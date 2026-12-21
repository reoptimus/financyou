"""
Vue partagée d'une projection, pour l'associer à celle d'un proche.

Chaque membre d'une famille garde sa saisie et sa projection. Il peut en
partager un résumé calculé, la « vue », avec un parent, un enfant ou un
conjoint : ce que chaque enfant recevrait au décès, scénario par scénario, et
les scénarios où le capital est épuisé. La saisie ne circule jamais.

Une vue ne vaut que pour les scénarios qui l'ont produite. Le générateur tire
les chocs de chaque scénario sur toute la durée demandée : deux projections ne
partagent leurs scénarios que générées sur la même durée, avec la même graine
et les mêmes hypothèses (:func:`scenario_generator.truncate_scenarios`). La vue
porte donc ces repères, et :meth:`FamilyView.check_compatible` refuse de
l'associer à une projection produite autrement.

Les montants sont en euros d'aujourd'hui (ADR 0005) ; les années se comptent à
partir de la date de création de la vue.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

__all__ = ["FORMAT", "FamilyView", "KNOWN_GAPS", "prudent_inflow"]

FORMAT = "financyou-vue/1"

KNOWN_GAPS = (
    "Donations du vivant non modélisées : seule la transmission au décès figure "
    "dans la vue.",
    "Reste à charge d'un parent partagé à parts égales entre les enfants : en droit, "
    "la part de chacun (obligation alimentaire) est fixée par un juge selon ses "
    "ressources. Il est montré au proche, pas retiré de sa projection.",
)


@dataclass(frozen=True)
class FamilyView:
    """
    Résumé partagé d'une projection, scénario par scénario.

    Attributes:
        created_on: date de création ; les années se comptent à partir d'elle.
        author_age: âge de l'auteur à la création.
        end_age: âge de fin de sa projection.
        children: nombre d'enfants héritiers.
        scenario_years: durée sur laquelle les scénarios ont été générés.
        random_seed: graine du générateur.
        market_assumptions_id: hypothèses de marché des scénarios.
        yield_curve_id: courbe des taux de départ (``None`` en mode simple).
        tax_regime_id: régime fiscal de la projection.
        scenario_ids: identifiants des scénarios, dans l'ordre des tableaux.
        transmission_years: année où les enfants reçoivent, par scénario ;
            -1 si le décès survient après la fin de la projection.
        net_per_child: net reçu par chaque enfant après droits, par scénario,
            en euros d'aujourd'hui ; 0 là où ``transmission_years`` vaut -1.
        exhausted: scénarios où les placements sont épuisés au décès.
        known_gaps: lacunes de la projection d'origine et de la vue.
        couple: l'auteur vit en couple ; l'âge de décès est alors celui du
            dernier survivant.
        shortfall: reste à charge du foyer de l'auteur par scénario, en euros
            d'aujourd'hui (total du couple, à partager entre les enfants) : ce
            que ni ses placements ni son immobilier ne couvrent au décès.
    """

    created_on: date
    author_age: int
    end_age: int
    children: int
    scenario_years: int
    random_seed: int
    market_assumptions_id: str
    yield_curve_id: str | None
    tax_regime_id: str
    scenario_ids: tuple[str, ...]
    transmission_years: np.ndarray = field(repr=False)
    net_per_child: np.ndarray = field(repr=False)
    exhausted: np.ndarray = field(repr=False)
    known_gaps: tuple[str, ...] = ()
    couple: bool = False
    shortfall: np.ndarray | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        size = len(self.scenario_ids)
        if self.shortfall is None:
            object.__setattr__(self, "shortfall", np.zeros(size))
        for name in ("transmission_years", "net_per_child", "exhausted", "shortfall"):
            values = np.asarray(getattr(self, name))
            if values.shape != (size,):
                raise ValueError(
                    f"Vue partagée : {name} a la forme {values.shape} pour {size} "
                    "scénarios. Recréez la vue depuis la projection."
                )
        years = np.asarray(self.transmission_years)
        if ((years < -1) | (years > self.scenario_years)).any():
            raise ValueError(
                f"Vue partagée : années de transmission hors de -1 à {self.scenario_years}. "
                "Recréez la vue depuis la projection."
            )

    @property
    def received(self) -> np.ndarray:
        """Scénarios où les enfants reçoivent pendant la projection de l'auteur."""
        return np.asarray(self.transmission_years) >= 0

    def check_compatible(self, *, scenario_years: int, num_scenarios: int,
                         random_seed: int, market_assumptions_id: str,
                         yield_curve_id: str | None, tax_regime_id: str,
                         today: date) -> None:
        """
        Vérifier qu'une projection partage les scénarios de la vue.

        Raises:
            ValueError: un repère diffère ; le message dit lequel et comment
                relancer.
        """
        expected = {
            "durée des scénarios": (self.scenario_years, scenario_years),
            "nombre de scénarios": (len(self.scenario_ids), num_scenarios),
            "graine": (self.random_seed, random_seed),
            "hypothèses de marché": (self.market_assumptions_id, market_assumptions_id),
            "courbe des taux": (self.yield_curve_id, yield_curve_id),
            "régime fiscal": (self.tax_regime_id, tax_regime_id),
        }
        different = {k: v for k, v in expected.items() if v[0] != v[1]}
        if different:
            detail = ", ".join(f"{k} {a!r} contre {b!r}" for k, (a, b) in different.items())
            raise ValueError(
                f"Vue partagée produite sous d'autres scénarios ({detail}). Relancez la "
                "projection sur la durée commune de la vue, ou demandez une nouvelle vue."
            )
        if today.year != self.created_on.year:
            raise ValueError(
                f"Vue partagée créée en {self.created_on.year} : ses années ne se comptent "
                f"plus depuis aujourd'hui ({today.year}). Demandez une nouvelle vue."
            )

    def aligned(self, scenario_ids: Sequence[str]) -> FamilyView:
        """La même vue, dans l'ordre des scénarios d'une autre projection."""
        position = {sid: k for k, sid in enumerate(self.scenario_ids)}
        missing = [sid for sid in scenario_ids if sid not in position]
        if missing:
            raise ValueError(
                f"Vue partagée : {len(missing)} scénario(s) absent(s) de la vue "
                f"(premier : {missing[0]}). Les deux projections doivent partager leurs "
                "scénarios : relancez-les sur la durée commune."
            )
        order = np.array([position[sid] for sid in scenario_ids], dtype=int)
        return FamilyView(
            created_on=self.created_on, author_age=self.author_age, end_age=self.end_age,
            children=self.children, scenario_years=self.scenario_years,
            random_seed=self.random_seed, market_assumptions_id=self.market_assumptions_id,
            yield_curve_id=self.yield_curve_id, tax_regime_id=self.tax_regime_id,
            scenario_ids=tuple(scenario_ids),
            transmission_years=np.asarray(self.transmission_years)[order],
            net_per_child=np.asarray(self.net_per_child)[order],
            exhausted=np.asarray(self.exhausted)[order],
            known_gaps=self.known_gaps, couple=self.couple,
            shortfall=np.asarray(self.shortfall)[order],
        )

    def to_json(self) -> str:
        """La vue en JSON, avec son format."""
        payload = {
            "format": FORMAT,
            "created_on": self.created_on.isoformat(),
            "author_age": self.author_age,
            "end_age": self.end_age,
            "children": self.children,
            "scenario_years": self.scenario_years,
            "random_seed": self.random_seed,
            "market_assumptions_id": self.market_assumptions_id,
            "yield_curve_id": self.yield_curve_id,
            "tax_regime_id": self.tax_regime_id,
            "scenario_ids": list(self.scenario_ids),
            "transmission_years": [int(v) for v in self.transmission_years],
            "net_per_child": [round(float(v), 2) for v in self.net_per_child],
            "exhausted": [bool(v) for v in self.exhausted],
            "known_gaps": list(self.known_gaps),
            "couple": self.couple,
            "shortfall": [round(float(v), 2) for v in np.asarray(self.shortfall)],
        }
        return json.dumps(payload, ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str | bytes) -> FamilyView:
        """
        Vue relue depuis :meth:`to_json`.

        Raises:
            ValueError: texte illisible, d'un autre format, ou incomplet.
        """
        try:
            payload = json.loads(text)
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise ValueError(
                f"Vue partagée illisible ({error}) : demandez à votre proche une "
                "nouvelle vue."
            ) from error
        if not isinstance(payload, Mapping) or payload.get("format") != FORMAT:
            found = payload.get("format") if isinstance(payload, Mapping) else None
            raise ValueError(
                f"Format de vue {found!r} au lieu de {FORMAT!r} : cette vue ne vient pas "
                "de cette version de FinancYou ; demandez-en une nouvelle."
            )
        try:
            return cls(
                created_on=date.fromisoformat(str(payload["created_on"])),
                author_age=int(payload["author_age"]),
                end_age=int(payload["end_age"]),
                children=int(payload["children"]),
                scenario_years=int(payload["scenario_years"]),
                random_seed=int(payload["random_seed"]),
                market_assumptions_id=str(payload["market_assumptions_id"]),
                yield_curve_id=(None if payload["yield_curve_id"] is None
                                else str(payload["yield_curve_id"])),
                tax_regime_id=str(payload["tax_regime_id"]),
                scenario_ids=tuple(str(s) for s in payload["scenario_ids"]),
                transmission_years=np.asarray(payload["transmission_years"], dtype=int),
                net_per_child=np.asarray(payload["net_per_child"], dtype=float),
                exhausted=np.asarray(payload["exhausted"], dtype=bool),
                known_gaps=tuple(str(g) for g in payload.get("known_gaps", ())),
                couple=bool(payload.get("couple", False)),
                shortfall=np.asarray(payload["shortfall"], dtype=float),
            )
        except KeyError as error:
            raise ValueError(
                f"Vue partagée incomplète : la rubrique {error} manque. Demandez une "
                "nouvelle vue."
            ) from error

    @classmethod
    def from_transmission(cls, *, transmission: Any, scenario_ids: Sequence[str],
                          transmission_year: int | None = None,
                          death_years: np.ndarray | None = None,
                          outlived: np.ndarray | None = None,
                          metadata: Mapping[str, Any], **identity: Any) -> FamilyView:
        """
        Vue tirée d'une transmission calculée (ADR 0007).

        Args:
            transmission: :class:`~investment_calculator.modules.transmission.Transmission`.
            scenario_ids: scénarios de la projection, dans l'ordre du plan.
            transmission_year: année du décès, la même dans tous les scénarios
                (âge saisi) ; ou bien ``death_years`` et ``outlived`` quand
                l'âge est tiré (``transmission`` ne porte alors que les
                scénarios ``~outlived``).
            metadata: ``metadata`` des scénarios générés (hypothèses, graine,
                durée générée).
            identity: ``created_on``, ``author_age``, ``end_age``, ``couple``,
                ``scenario_years`` (durée générée, commune aux projections
                associées), ``tax_regime_id``.
        """
        size = len(scenario_ids)
        net = np.zeros(size)
        years = np.full(size, -1, dtype=int)
        exhausted = np.zeros(size, dtype=bool)
        shortfall = np.zeros(size)
        if transmission_year is not None:
            inside = np.ones(size, dtype=bool)
            years[:] = int(transmission_year)
        elif death_years is not None and outlived is not None:
            inside = ~np.asarray(outlived, dtype=bool)
            years[inside] = np.asarray(death_years, dtype=int)[inside]
        else:
            raise ValueError(
                "Vue partagée sans date de transmission : donnez l'année du décès, ou "
                "les années tirées et les scénarios où le décès suit la projection."
            )
        if transmission is not None:
            net[inside] = np.asarray(transmission.net_per_child, dtype=float)
            if transmission.exhausted is not None:
                exhausted[inside] = np.asarray(transmission.exhausted, dtype=bool)
            if transmission.shortfall is not None:
                shortfall[inside] = np.asarray(transmission.shortfall, dtype=float)
        calibration = metadata.get("calibration_info") or {}
        return cls(
            random_seed=int(metadata["random_seed"]),
            market_assumptions_id=str(calibration.get("market_assumptions_id")),
            yield_curve_id=calibration.get("yield_curve_id"),
            children=0 if transmission is None else int(transmission.children),
            scenario_ids=tuple(scenario_ids),
            transmission_years=years, net_per_child=net, exhausted=exhausted,
            shortfall=shortfall,
            known_gaps=(*(() if transmission is None else transmission.known_gaps),
                        *KNOWN_GAPS),
            **identity,
        )


def prudent_inflow(view: FamilyView, share: float) -> tuple[int, float]:
    """
    Héritage compté de façon prudente : un seul montant et une seule date.

    La date est l'année médiane de transmission parmi les scénarios où elle a
    lieu ; le montant est celui reçu au moins dans ``share`` des scénarios (un
    scénario sans transmission compte pour 0).

    Raises:
        ValueError: ``share`` hors de ]0, 1[, ou aucune transmission dans la vue.
    """
    if not 0 < share < 1:
        raise ValueError(
            f"Part de scénarios {share} : donnez une part strictement entre 0 et 1, "
            "0,9 pour 9 scénarios sur 10."
        )
    received = view.received
    if not received.any():
        raise ValueError(
            "La vue ne prévoit aucune transmission pendant la projection de son auteur : "
            "rien à compter."
        )
    year = int(np.median(np.asarray(view.transmission_years)[received]))
    amount = float(np.quantile(np.asarray(view.net_per_child), 1.0 - share))
    logger.info("Héritage prudent : %.0f € d'aujourd'hui à l'année %d", amount, year)
    return year, max(amount, 0.0)
