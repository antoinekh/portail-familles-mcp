"""In-memory portal built on the recorded fixtures: no network, and commits only touch this object."""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from portail_familles.model import Child, Item, ListRow, Period, Planning, Presence, Recap, Reservation, State
from portail_familles.portal import PortalError, PortalRefused, parse_child, parse_planning, split_ajax

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def fixture_planning(period_id: str) -> Planning:
    return parse_planning(period_id, split_ajax(fixture(f"planning-{period_id}.txt"), "INIT_PLANNING"))


class FakePortal:
    def __init__(self) -> None:
        self.plannings = {"562": fixture_planning("562"), "558": fixture_planning("558")}
        self.child = parse_child(split_ajax(fixture("referents.txt"), "INIT_REFERENT_CLSH"))
        self.periods = [Period("562", "MERCREDI 2026 sept à déc KIKIS", "MERCREDIS"), Period("558", "GM REPAS et GARDERIE sept à déc 2026", "PERISCOLAIRE")]
        self.booked: dict[tuple[date, Item], State] = {
            (cell.day, cell.item): cell.state for p in self.plannings.values() for cell in p.cells if not cell.free and cell.item
        }
        self.staged: list[tuple[str, list[str]]] = []
        self.commits: list[str] = []
        self.opened_reservations: list[str] = []
        self.apply_commits = True
        self.refuse_stage_after = -1
        self.extra_recap_line: tuple[date, str] | None = None
        self.commit_answer: tuple[bool, str | None] = (True, "79999")
        self.commit_error = False
        self._pending: dict[str, list[str]] = {}
        self.page = "account page"
        self.logged_in_page = ""

    def login(self) -> str:
        self.logged_in_page = self.page
        return self.page

    def account_page(self) -> str:
        return self.logged_in_page or self.login()

    def list_rows(self) -> list[ListRow]:
        return [ListRow("1", "000001", datetime(2026, 1, 1), None, None, "PERISCOLAIRE", "fake", "Réservation acceptée")]

    def reservation(self, resa_id: str) -> Reservation:
        presences = tuple(
            Presence(day, item, item.value.upper(), state, state.value) for (day, item), state in sorted(self.booked.items())
        )
        return Reservation(resa_id, "000001", datetime(2026, 1, 1), "", "", "PERISCOLAIRE", "fake", presences)

    def open_creation(self) -> tuple[str, Child, list[Period]]:
        return "act-create", self.child, self.periods

    def load_period(self, action: str, period_id: str) -> Planning:
        return self.plannings[period_id]

    def open_reservation(self, resa_id: str) -> tuple[str, str]:
        self.opened_reservations.append(resa_id)
        return f"act-{resa_id}", "558"

    def planning(self, action: str, period_id: str) -> Planning:
        return self.plannings[period_id]

    def stage(self, action: str, entries: list[str]) -> Recap:
        if len(self.staged) == self.refuse_stage_after:
            raise PortalRefused("Modification impossible après la date limite")
        self.staged.append((action, entries))
        self._pending[action] = entries
        lines = []
        for entry in entries:
            _ids1, _ids2, _etat, day, rub, _act = entry.split(";")
            label = next(c.label for p in self.plannings.values() for c in p.cells if c.rub == rub)
            lines.append((datetime.strptime(day, "%Y%m%d").date(), label))
        if self.extra_recap_line:
            lines.append(self.extra_recap_line)
        return Recap(valid=True, lines=tuple(lines))

    def commit(self, action: str) -> tuple[bool, str | None]:
        self.commits.append(action)
        if self.commit_error:
            raise PortalError("raw WebDev page instead of an AJAX answer")
        if self.apply_commits:
            for entry in self._pending.pop(action, []):
                _ids1, _ids2, etat, day, rub, _act = entry.split(";")
                item = next(c.item for p in self.plannings.values() for c in p.cells if c.rub == rub)
                key = (datetime.strptime(day, "%Y%m%d").date(), item)
                self.booked[key] = State.ACCEPTED if etat == "nouvelle" else State.CANCELLED
        return self.commit_answer
