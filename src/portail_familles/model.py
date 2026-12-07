"""Typed model of the portal data: fixed values replace the portal's French labels."""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass, fields, is_dataclass
from datetime import date, datetime
from enum import Enum, StrEnum
from typing import Any
from zoneinfo import ZoneInfo

# The portal books French days: the machine that runs the tool can be in another time zone.
PORTAL_TIMEZONE = ZoneInfo("Europe/Paris")


def portal_today(now: datetime | None = None) -> date:
    return (now or datetime.now(PORTAL_TIMEZONE)).astimezone(PORTAL_TIMEZONE).date()


class Item(StrEnum):
    REPAS = "repas"
    REPAS_PANIER = "repas-panier"
    GARDERIE_MATIN = "garderie-matin"
    GARDERIE_SOIR = "garderie-soir"
    JOURNEE = "journee"
    MATIN = "matin"
    APRES_MIDI = "apres-midi"


class State(StrEnum):
    ACCEPTED = "accepted"
    PENDING = "pending"
    REFUSED = "refused"
    CANCELLED = "cancelled"
    CANCEL_PENDING = "cancel-pending"
    UNKNOWN = "unknown"


# A presence counts as booked only while the child is expected on that day.
BOOKED_STATES = frozenset({State.ACCEPTED, State.PENDING})

_STATE_BY_CLASS = {
    "Acceptee": State.ACCEPTED,
    "EnAttente": State.PENDING,
    "Refusee": State.REFUSED,
    "Annulee": State.CANCELLED,
    "AnnulationEnAttente": State.CANCEL_PENDING,
}

# Longest prefix first: "REPAS PANIER ..." must not match "REPAS".
_ITEM_BY_PREFIX = (
    ("REPAS PANIER", Item.REPAS_PANIER),
    ("REPAS ENFANT", Item.REPAS),
    ("GARDERIE MATIN", Item.GARDERIE_MATIN),
    ("GARDERIE SOIR", Item.GARDERIE_SOIR),
    ("JOURNEE", Item.JOURNEE),
    ("APRES MIDI", Item.APRES_MIDI),
    ("MATIN", Item.MATIN),
)


def normalize_label(label: str) -> str:
    plain = unicodedata.normalize("NFKD", label).encode("ascii", "ignore").decode()
    return " ".join(plain.upper().replace("-", " ").split())


def item_of(label: str) -> Item | None:
    norm = normalize_label(label)
    for prefix, item in _ITEM_BY_PREFIX:
        if norm.startswith(prefix):
            return item
    return None


def state_of(css_classes: str) -> State:
    for css in css_classes.split():
        if css in _STATE_BY_CLASS:
            return _STATE_BY_CLASS[css]
    return State.UNKNOWN


@dataclass(frozen=True)
class Presence:
    day: date
    item: Item | None
    label: str
    state: State
    state_label: str
    deadline: date | None = None

    @property
    def booked(self) -> bool:
        return self.state in BOOKED_STATES


@dataclass(frozen=True)
class Reservation:
    id: str
    numero: str
    created: datetime
    state_label: str
    etablissement: str
    accueil: str
    periode: str
    presences: tuple[Presence, ...]


@dataclass(frozen=True)
class ListRow:
    id: str
    numero: str
    created: datetime
    start: date | None
    end: date | None
    accueil: str
    periode: str
    state_label: str


@dataclass(frozen=True)
class Child:
    action: str
    child_id: str
    member_id: str
    name: str


@dataclass(frozen=True)
class Period:
    id: str
    label: str
    accueil: str


@dataclass(frozen=True)
class Cell:
    """One bookable slot of a planning: a day and a rubrique."""

    day: date
    rub: str
    label: str
    item: Item | None
    portal_id: str
    presence_id: str
    listeact: str
    listeact_origin: str
    state: State | None
    owner_numero: str | None

    @property
    def free(self) -> bool:
        return self.portal_id == "0" and self.presence_id == "0"

    @property
    def booked(self) -> bool:
        # A slot can hold a presence that does not count: refused, cancelled, or a cancel in progress.
        return not self.free and self.state in BOOKED_STATES


@dataclass(frozen=True)
class Planning:
    period_id: str
    cells: tuple[Cell, ...]

    def find(self, day: date, item: Item) -> Cell | None:
        return next((c for c in self.cells if c.day == day and c.item is item), None)


@dataclass(frozen=True)
class Recap:
    valid: bool
    lines: tuple[tuple[date, str], ...]


def to_json(value: Any) -> Any:
    """Plain JSON value: ISO dates, enum values, dataclasses as dicts."""
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat(timespec="minutes")
    if isinstance(value, date):
        return value.isoformat()
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: to_json(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, dict):
        return {str(to_json(k)): to_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [to_json(v) for v in value]
    return value
