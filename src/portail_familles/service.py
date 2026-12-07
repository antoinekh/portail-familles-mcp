"""Agent-facing operations: JSON-ready reads, and book/cancel with every check done in code."""
from __future__ import annotations

import json
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import Any, Protocol

from portail_familles import config
from portail_familles.model import Cell, Child, Item, ListRow, Period, Planning, Presence, Recap, Reservation, State, portal_today, to_json
from portail_familles.portal import PortalError, PortalRefused, cancel_entry, new_entry

WEEKDAYS_FR = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")

# Limits enforced in code, whatever the caller asks.
MAX_DAYS_PER_CALL = 10
MAX_DAYS_AHEAD = 180
# The basket meal is for allergic children only: it is never booked by an agent.
BOOKABLE_ITEMS = frozenset(Item) - {Item.REPAS_PANIER}
READ_ONLY_ENV = config.READ_ONLY_ENV
LOG_DIR = config.LOG_DIR
DETAIL_PAUSE = 0.4


class Portal(Protocol):
    def login(self) -> str: ...
    def account_page(self) -> str: ...
    def list_rows(self) -> list[ListRow]: ...
    def reservation(self, resa_id: str) -> Reservation: ...
    def open_creation(self) -> tuple[str, Child, list[Period]]: ...
    def load_period(self, action: str, period_id: str) -> Planning: ...
    def open_reservation(self, resa_id: str) -> tuple[str, str]: ...
    def planning(self, action: str, period_id: str) -> Planning: ...
    def stage(self, action: str, entries: list[str]) -> Recap: ...
    def commit(self, action: str) -> tuple[bool, str | None]: ...


class Status(StrEnum):
    DRY_RUN_OK = "dry-run-ok"
    NOTHING_TO_DO = "nothing-to-do"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"
    REFUSED = "refused"
    UNVERIFIED = "unverified"
    PARTIAL = "partial"


class RequestResult(StrEnum):
    TO_BOOK = "to-book"
    TO_CANCEL = "to-cancel"
    ALREADY_BOOKED = "already-booked"
    NOT_BOOKED = "not-booked"
    NOT_OFFERED = "not-offered"
    NOT_FREE = "not-free"
    AMBIGUOUS = "ambiguous"


# One of these results stops the whole call before anything is sent.
BLOCKING_RESULTS = frozenset({RequestResult.NOT_OFFERED, RequestResult.NOT_FREE, RequestResult.AMBIGUOUS})

EXIT_CODES = {
    Status.DRY_RUN_OK: 0,
    Status.NOTHING_TO_DO: 0,
    Status.CONFIRMED: 0,
    Status.REJECTED: 2,
    Status.REFUSED: 2,
    Status.UNVERIFIED: 3,
    Status.PARTIAL: 3,
}


@dataclass
class RequestLine:
    day: date
    item: Item
    result: RequestResult
    period_id: str | None = None
    reservation: str | None = None
    state: str | None = None


@dataclass
class Outcome:
    action: str
    commit: bool
    status: Status
    message: str
    requests: list[RequestLine] = field(default_factory=list)
    server_recap: list[dict[str, str]] = field(default_factory=list)
    committed_reservations: list[str] = field(default_factory=list)
    verification: list[dict[str, Any]] = field(default_factory=list)

    def as_json(self) -> dict[str, Any]:
        return to_json(self)


# --------------------------------------------------------------------- reads


def week_window(first: int, last: int | None = None, today: date | None = None) -> tuple[date, date]:
    """Monday of week `first` to Sunday of week `last`, counted from the current week."""
    today = today or portal_today()
    monday = today - timedelta(days=today.weekday())
    last = first if last is None else last
    return monday + timedelta(weeks=first), monday + timedelta(weeks=last, days=6)


def _check_window(start: date, end: date) -> None:
    if end < start:
        raise ValueError(f"window end {end} is before start {start}")


def _overlaps(row: ListRow, start: date, end: date) -> bool:
    # A row without a readable span is kept: one extra detail call is cheaper than a lost booking.
    return row.start is None or row.end is None or not (row.start > end or row.end < start)


def _presences_in(client: Portal, start: date, end: date) -> list[tuple[Reservation, Presence]]:
    client.login()
    found: list[tuple[Reservation, Presence]] = []
    for row in (r for r in client.list_rows() if _overlaps(r, start, end)):
        resa = client.reservation(row.id)
        found.extend((resa, p) for p in resa.presences if start <= p.day <= end)
        time.sleep(DETAIL_PAUSE)
    return found


def bookings(client: Portal, start: date, end: date) -> dict[str, Any]:
    """Every presence in the window, grouped by day; `booked` is true only for accepted or pending ones."""
    _check_window(start, end)
    by_day: dict[date, list[dict[str, Any]]] = defaultdict(list)
    for resa, p in _presences_in(client, start, end):
        by_day[p.day].append({
            "item": p.item, "label": p.label, "state": p.state, "booked": p.booked,
            "reservation": resa.numero, "accueil": resa.accueil, "periode": resa.periode, "deadline": p.deadline,
        })
    days = [
        {"date": d, "weekday": WEEKDAYS_FR[d.weekday()], "booked": any(i["booked"] for i in items), "items": items}
        for d, items in sorted(by_day.items())
    ]
    return to_json({
        "start": start, "end": end,
        "booked_days": sum(1 for d in days if d["booked"]),
        "days": days,
    })


def offer(client: Portal, start: date, end: date) -> dict[str, Any]:
    """What the open periods offer in the window, and whether each slot is free or already booked."""
    _check_window(start, end)
    action, child, periods = client.open_creation()
    by_day: dict[date, list[dict[str, Any]]] = defaultdict(list)
    for period in periods:
        for cell in client.load_period(action, period.id).cells:
            if start <= cell.day <= end:
                by_day[cell.day].append({
                    "item": cell.item, "label": cell.label, "free": cell.free, "booked": cell.booked,
                    "state": cell.state, "reservation": cell.owner_numero,
                    "bookable": cell.free and cell.item in BOOKABLE_ITEMS,
                    "period_id": period.id, "periode": period.label, "accueil": period.accueil,
                })
    return to_json({
        "start": start, "end": end, "child": child.name,
        "days": [{"date": d, "weekday": WEEKDAYS_FR[d.weekday()], "slots": s} for d, s in sorted(by_day.items())],
    })


def reservations(client: Portal) -> dict[str, Any]:
    client.login()
    rows = client.list_rows()
    return to_json({"total": len(rows), "reservations": rows})


def extract(client: Portal) -> dict[str, Any]:
    client.login()
    rows = client.list_rows()
    details: list[Reservation] = []
    for row in rows:
        details.append(client.reservation(row.id))
        time.sleep(DETAIL_PAUSE)
    return to_json({"extracted": portal_today(), "total": len(details), "reservations": details})


def menu(client: Portal, day: date | None = None, refresh: bool = False) -> dict[str, Any]:
    """Canteen menu of one day, or the whole published calendar when day is None."""
    # Imported here: pdfplumber is slow to load and only the menu needs it.
    from portail_familles import menu as pdf_menu

    if day is None:
        calendar, meta = pdf_menu.fetch_calendar(client, refresh=refresh)
        return to_json({"source": meta, "days": calendar})
    entry, meta = pdf_menu.get_menu(client, day, refresh=refresh)
    return to_json({
        "date": day, "weekday": WEEKDAYS_FR[day.weekday()], "source": meta.get("label", ""),
        "published": entry is not None, "menu": entry,
    })


def day_view(client: Portal, day: date) -> dict[str, Any]:
    """One date, both sides: the presences of that day and the canteen menu."""
    found = bookings(client, day, day)["days"]
    items = found[0]["items"] if found else []
    view: dict[str, Any] = {
        "date": day.isoformat(), "weekday": WEEKDAYS_FR[day.weekday()],
        "booked": any(i["booked"] for i in items), "items": items,
    }
    try:
        view["menu"] = menu(client, day)
    except RuntimeError as exc:
        view["menu"] = {"error": str(exc)}
    return view


# -------------------------------------------------------------------- writes


def _log(entry: dict[str, Any]) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with (LOG_DIR / "mutations.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(to_json({"at": datetime.now(), **entry}), ensure_ascii=False) + "\n")


def _check_request(action: str, days: list[date], items: list[Item], commit: bool, today: date) -> str | None:
    if not days or not items:
        return "at least one date and one item are required"
    if len(set(days)) > MAX_DAYS_PER_CALL:
        return f"at most {MAX_DAYS_PER_CALL} dates per call"
    if past := [d for d in days if d < today]:
        return f"dates in the past: {', '.join(map(str, sorted(past)))}"
    if far := [d for d in days if d > today + timedelta(days=MAX_DAYS_AHEAD)]:
        return f"dates more than {MAX_DAYS_AHEAD} days ahead: {', '.join(map(str, sorted(far)))}"
    if refused := sorted(set(items) - BOOKABLE_ITEMS):
        return f"items an agent may not {action}: {', '.join(refused)}"
    if commit and config.read_only():
        return f"{READ_ONLY_ENV}=1: commits are disabled"
    return None


def _match(plannings: dict[str, Planning], day: date, item: Item) -> list[tuple[str, Cell]]:
    return [(pid, cell) for pid, planning in plannings.items() if (cell := planning.find(day, item))]


def _recap_json(recap: Recap) -> list[dict[str, str]]:
    return [{"date": d.isoformat(), "label": label} for d, label in recap.lines]


def _verify(client: Portal, wanted: list[RequestLine], booked: bool) -> tuple[bool, list[dict[str, Any]]]:
    """Fresh login, then read each requested day back from the reservation details."""
    start, end = min(r.day for r in wanted), max(r.day for r in wanted)
    seen = _presences_in(client, start, end)
    checks: list[dict[str, Any]] = []
    for line in wanted:
        live = [p for _, p in seen if p.day == line.day and p.item is line.item and p.booked]
        checks.append({"date": line.day, "item": line.item, "booked": bool(live), "expected_booked": booked})
    return all(c["booked"] == booked for c in checks), checks


def _survey(client: Portal) -> dict[str, Planning]:
    action, _child, periods = client.open_creation()
    return {p.id: client.load_period(action, p.id) for p in periods}


def book(client: Portal, days: list[date], items: list[Item], commit: bool = False, today: date | None = None) -> Outcome:
    """Book free slots. Dry run unless commit is true; already booked slots are left alone."""
    days, items = sorted(set(days)), list(dict.fromkeys(items))
    if problem := _check_request("book", days, items, commit, today or portal_today()):
        return Outcome("book", commit, Status.REJECTED, problem)

    plannings = _survey(client)
    lines: list[RequestLine] = []
    groups: dict[str, list[RequestLine]] = defaultdict(list)
    for day in days:
        for item in items:
            matches = _match(plannings, day, item)
            if not matches:
                lines.append(RequestLine(day, item, RequestResult.NOT_OFFERED))
            elif len(matches) > 1:
                lines.append(RequestLine(day, item, RequestResult.AMBIGUOUS))
            elif (cell := matches[0][1]).free:
                line = RequestLine(day, item, RequestResult.TO_BOOK, matches[0][0])
                lines.append(line)
                groups[matches[0][0]].append(line)
            elif cell.booked:
                lines.append(RequestLine(day, item, RequestResult.ALREADY_BOOKED, matches[0][0], cell.owner_numero, cell.state))
            elif cell.state is State.UNKNOWN:
                lines.append(RequestLine(day, item, RequestResult.AMBIGUOUS, matches[0][0], cell.owner_numero, cell.state))
            else:
                lines.append(RequestLine(day, item, RequestResult.NOT_FREE, matches[0][0], cell.owner_numero, cell.state))

    outcome = Outcome("book", commit, Status.REJECTED, "", lines)
    if blocked := [line for line in lines if line.result in BLOCKING_RESULTS]:
        outcome.message = f"{len(blocked)} request(s) cannot be booked; nothing was sent"
        return outcome
    if not groups:
        outcome.status, outcome.message = Status.NOTHING_TO_DO, "every requested slot is already booked"
        return outcome
    return _send(client, outcome, groups, commit, booked=True)


def cancel(client: Portal, days: list[date], items: list[Item], commit: bool = False, today: date | None = None) -> Outcome:
    """Cancel booked slots. Dry run unless commit is true; slots that are not booked are left alone."""
    days, items = sorted(set(days)), list(dict.fromkeys(items))
    if problem := _check_request("cancel", days, items, commit, today or portal_today()):
        return Outcome("cancel", commit, Status.REJECTED, problem)

    plannings = _survey(client)
    lines: list[RequestLine] = []
    owners: dict[str, list[RequestLine]] = defaultdict(list)
    for day in days:
        for item in items:
            matches = _match(plannings, day, item)
            if not matches:
                lines.append(RequestLine(day, item, RequestResult.NOT_OFFERED))
            elif len(matches) > 1:
                lines.append(RequestLine(day, item, RequestResult.AMBIGUOUS))
            elif (cell := matches[0][1]).state is State.UNKNOWN:
                lines.append(RequestLine(day, item, RequestResult.AMBIGUOUS, matches[0][0], cell.owner_numero, cell.state))
            elif not cell.booked:
                lines.append(RequestLine(day, item, RequestResult.NOT_BOOKED, matches[0][0], cell.owner_numero, cell.state))
            elif cell.owner_numero is None:
                lines.append(RequestLine(day, item, RequestResult.AMBIGUOUS, matches[0][0], None, cell.state))
            else:
                line = RequestLine(day, item, RequestResult.TO_CANCEL, matches[0][0], cell.owner_numero, cell.state)
                lines.append(line)
                owners[str(int(cell.owner_numero))].append(line)

    outcome = Outcome("cancel", commit, Status.REJECTED, "", lines)
    if blocked := [line for line in lines if line.result in BLOCKING_RESULTS]:
        outcome.message = f"{len(blocked)} request(s) cannot be cancelled; nothing was sent"
        return outcome
    if not owners:
        outcome.status, outcome.message = Status.NOTHING_TO_DO, "no requested slot is booked"
        return outcome
    return _send(client, outcome, owners, commit, booked=False)


def _fresh_cells(client: Portal, key: str, lines: list[RequestLine], booked: bool) -> tuple[str, list[Cell]]:
    """New context for one group, and its cells read again: a slot may have changed since the survey."""
    if booked:
        action, _child, _periods = client.open_creation()
        planning = client.load_period(action, key)
    else:
        # A cancellation goes through the reservation that owns the presence, with its real ids.
        action, period_id = client.open_reservation(key)
        planning = client.planning(action, period_id)
    cells = [planning.find(line.day, line.item) for line in lines]
    if any(c is None or not (c.free if booked else c.booked) for c in cells):
        state = "free" if booked else "booked"
        raise PortalRefused(f"a requested slot is no longer {state} in group {key}")
    return action, [c for c in cells if c is not None]


def _send(client: Portal, outcome: Outcome, groups: dict[str, list[RequestLine]], commit: bool, booked: bool) -> Outcome:
    """Stage each group in a fresh context, check the server recap, then commit when asked."""
    sent: list[RequestLine] = []
    error: str | None = None
    for key, lines in groups.items():
        try:
            action, cells = _fresh_cells(client, key, lines, booked)
            recap = client.stage(action, [(new_entry if booked else cancel_entry)(c) for c in cells])
            # The server accepts any date, even one outside the period: the recap must match exactly.
            if not recap.valid or set(recap.lines) != {(c.day, c.label) for c in cells}:
                raise PortalRefused(f"server recap {_recap_json(recap)} does not match the request")
        except PortalError as exc:
            error = f"{type(exc).__name__}: {exc}"
            break
        outcome.server_recap.extend(_recap_json(recap))
        if not commit:
            continue
        sent.extend(lines)
        # Once the commit request has left, only the read-back can tell what the portal saved.
        try:
            ok, numero = client.commit(action)
        except PortalError as exc:
            ok, numero, error = False, None, f"{type(exc).__name__}: {exc}"
        _log({"action": outcome.action, "group": key, "cells": cells, "ok": ok, "reservation": numero, "error": error})
        if numero:
            outcome.committed_reservations.append(numero)
        if not ok:
            error = error or "the portal answer to the commit was not understood"
            break

    if not sent:
        if error:
            outcome.status, outcome.message = Status.REFUSED, f"{error}; nothing was saved"
        else:
            outcome.status, outcome.message = Status.DRY_RUN_OK, "the server accepted the request; nothing was saved (commit=false)"
        return outcome

    verified, outcome.verification = _verify(client, sent, booked)
    wanted = [line for line in outcome.requests if line.result in {RequestResult.TO_BOOK, RequestResult.TO_CANCEL}]
    if len(sent) < len(wanted):
        outcome.status = Status.PARTIAL
    else:
        outcome.status = Status.CONFIRMED if verified else Status.UNVERIFIED
    read_back = "read back from the portal and confirmed" if verified else "the read-back does not match"
    outcome.message = f"{error}; {read_back}" if error else read_back
    return outcome
