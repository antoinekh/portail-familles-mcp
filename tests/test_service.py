import json
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from fakes import FakePortal
from portail_familles import service
from portail_familles.model import Item, State, portal_today
from portail_familles.service import RequestResult, Status

TODAY = date(2026, 10, 26)


@pytest.fixture(autouse=True)
def isolated_log(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "LOG_DIR", tmp_path)
    monkeypatch.setattr(service, "DETAIL_PAUSE", 0)
    monkeypatch.delenv(service.READ_ONLY_ENV, raising=False)
    return tmp_path


def test_book_dry_run_stages_without_commit():
    portal = FakePortal()
    outcome = service.book(portal, [date(2026, 11, 6)], [Item.GARDERIE_SOIR], today=TODAY)
    assert outcome.status is Status.DRY_RUN_OK
    assert portal.staged == [("act-create", ["0;0;nouvelle;20261106;24;/"])]
    assert portal.commits == []
    assert outcome.server_recap == [{"date": "2026-11-06", "label": "GARDERIE SOIR"}]


def test_book_already_booked_sends_nothing():
    portal = FakePortal()
    outcome = service.book(portal, [date(2026, 11, 2)], [Item.REPAS], today=TODAY)
    assert outcome.status is Status.NOTHING_TO_DO
    assert outcome.requests[0].result is RequestResult.ALREADY_BOOKED
    assert outcome.requests[0].reservation == "77907"
    assert portal.staged == []


def test_book_slot_not_offered_rejects_the_whole_request():
    portal = FakePortal()
    outcome = service.book(portal, [date(2026, 11, 6), date(2026, 11, 7)], [Item.GARDERIE_SOIR], today=TODAY)
    assert outcome.status is Status.REJECTED
    assert [r.result for r in outcome.requests] == [RequestResult.TO_BOOK, RequestResult.NOT_OFFERED]
    assert portal.staged == []


@pytest.mark.parametrize(("days", "items", "message"), [
    ([date(2026, 11, 4)], [Item.REPAS_PANIER], "may not book: repas-panier"),
    ([date(2026, 10, 1)], [Item.REPAS], "dates in the past"),
    ([date(2027, 6, 1)], [Item.REPAS], "days ahead"),
    ([date(2026, 11, d) for d in range(2, 14)], [Item.REPAS], "at most 10 dates"),
    ([], [Item.REPAS], "at least one date"),
])
def test_limits_are_enforced_before_any_call(days, items, message):
    portal = FakePortal()
    outcome = service.book(portal, days, items, commit=True, today=TODAY)
    assert outcome.status is Status.REJECTED
    assert message in outcome.message
    assert portal.staged == [] and portal.commits == []


def test_read_only_switch_blocks_commits(monkeypatch):
    monkeypatch.setenv(service.READ_ONLY_ENV, "1")
    portal = FakePortal()
    outcome = service.book(portal, [date(2026, 11, 6)], [Item.GARDERIE_SOIR], commit=True, today=TODAY)
    assert outcome.status is Status.REJECTED
    assert portal.commits == []


def test_book_commit_is_read_back_and_logged(isolated_log):
    portal = FakePortal()
    outcome = service.book(portal, [date(2026, 11, 6)], [Item.GARDERIE_SOIR], commit=True, today=TODAY)
    assert outcome.status is Status.CONFIRMED
    assert outcome.committed_reservations == ["79999"]
    assert outcome.verification == [{"date": date(2026, 11, 6), "item": Item.GARDERIE_SOIR, "booked": True, "expected_booked": True}]
    (entry,) = [json.loads(line) for line in (isolated_log / "mutations.jsonl").read_text().splitlines()]
    assert entry["action"] == "book" and entry["ok"] is True and entry["reservation"] == "79999"


def test_commit_without_read_back_is_unverified():
    portal = FakePortal()
    portal.apply_commits = False
    outcome = service.book(portal, [date(2026, 11, 6)], [Item.GARDERIE_SOIR], commit=True, today=TODAY)
    assert outcome.status is Status.UNVERIFIED
    assert service.EXIT_CODES[outcome.status] == 3


def test_recap_mismatch_is_refused_before_commit():
    portal = FakePortal()
    portal.extra_recap_line = (date(2026, 11, 7), "GARDERIE SOIR")
    outcome = service.book(portal, [date(2026, 11, 6)], [Item.GARDERIE_SOIR], commit=True, today=TODAY)
    assert outcome.status is Status.REFUSED
    assert "does not match" in outcome.message
    assert portal.commits == []


def test_portal_refusal_is_reported():
    portal = FakePortal()
    portal.refuse_stage_after = 0
    outcome = service.book(portal, [date(2026, 11, 6)], [Item.GARDERIE_SOIR], commit=True, today=TODAY)
    assert outcome.status is Status.REFUSED
    assert "date limite" in outcome.message


def test_failure_after_a_commit_is_partial(isolated_log):
    portal = FakePortal()
    planning = portal.plannings["558"]
    portal.plannings["558"] = replace(planning, cells=tuple(
        replace(c, portal_id="0", presence_id="0", state=None, owner_numero=None)
        if (c.day, c.item) == (date(2026, 11, 6), Item.REPAS) else c
        for c in planning.cells
    ))
    portal.refuse_stage_after = 1
    # Wednesday 11-04 is in period 562 and Friday 11-06 in period 558: two groups, two commits.
    outcome = service.book(portal, [date(2026, 11, 4), date(2026, 11, 6)], [Item.REPAS], commit=True, today=TODAY)
    assert outcome.status is Status.PARTIAL
    assert outcome.committed_reservations == ["79999"]
    assert [v["date"] for v in outcome.verification] == [date(2026, 11, 4)]
    assert len((isolated_log / "mutations.jsonl").read_text().splitlines()) == 1


def test_unreadable_commit_answer_is_decided_by_the_read_back():
    portal = FakePortal()
    portal.commit_answer = (False, None)
    outcome = service.book(portal, [date(2026, 11, 6)], [Item.GARDERIE_SOIR], commit=True, today=TODAY)
    assert outcome.status is Status.CONFIRMED
    assert "not understood" in outcome.message


def test_commit_error_is_never_reported_as_nothing_saved():
    portal = FakePortal()
    portal.commit_error = True
    portal.apply_commits = False
    outcome = service.book(portal, [date(2026, 11, 6)], [Item.GARDERIE_SOIR], commit=True, today=TODAY)
    assert outcome.status is Status.UNVERIFIED
    assert "nothing was saved" not in outcome.message


def test_mixed_request_books_only_free_slots():
    portal = FakePortal()
    outcome = service.book(portal, [date(2026, 11, 4), date(2026, 11, 6)], [Item.REPAS], today=TODAY)
    assert outcome.status is Status.DRY_RUN_OK
    assert [r.result for r in outcome.requests] == [RequestResult.TO_BOOK, RequestResult.ALREADY_BOOKED]
    assert portal.staged == [("act-create", ["0;0;nouvelle;20261104;36;/"])]


def test_cancel_goes_through_the_owning_reservation():
    portal = FakePortal()
    outcome = service.cancel(portal, [date(2026, 11, 2)], [Item.REPAS], today=TODAY)
    assert outcome.status is Status.DRY_RUN_OK
    assert portal.opened_reservations == ["77907"]
    assert portal.staged == [("act-77907", ["1161686;2306323;AnnulationEnAttente;20261102;36;/"])]


def test_cancel_commit_is_read_back():
    portal = FakePortal()
    outcome = service.cancel(portal, [date(2026, 11, 2)], [Item.REPAS], commit=True, today=TODAY)
    assert outcome.status is Status.CONFIRMED
    assert portal.booked[(date(2026, 11, 2), Item.REPAS)] is State.CANCELLED


def test_cancel_of_a_free_slot_does_nothing():
    portal = FakePortal()
    outcome = service.cancel(portal, [date(2026, 11, 6)], [Item.GARDERIE_SOIR], today=TODAY)
    assert outcome.status is Status.NOTHING_TO_DO
    assert portal.staged == []


def test_bookings_count_only_live_presences():
    portal = FakePortal()
    portal.booked = {
        (date(2026, 11, 6), Item.REPAS): State.CANCELLED,
        (date(2026, 11, 9), Item.REPAS): State.ACCEPTED,
    }
    result = service.bookings(portal, date(2026, 11, 2), date(2026, 11, 15))
    assert result["booked_days"] == 1
    assert [(d["date"], d["booked"]) for d in result["days"]] == [("2026-11-06", False), ("2026-11-09", True)]


def test_week_window_is_monday_to_sunday():
    assert service.week_window(0, today=TODAY) == (date(2026, 10, 26), date(2026, 11, 1))
    assert service.week_window(1, 2, today=date(2026, 10, 29)) == (date(2026, 11, 2), date(2026, 11, 15))


def set_slot_state(portal: FakePortal, day: date, item: Item, state: State) -> None:
    """Give an existing presence of the recorded planning another state, as the portal would show it."""
    planning = portal.plannings["558"]
    portal.plannings["558"] = replace(planning, cells=tuple(
        replace(c, state=state) if (c.day, c.item) == (day, item) else c for c in planning.cells
    ))


@pytest.mark.parametrize("state", [State.CANCEL_PENDING, State.REFUSED, State.CANCELLED])
def test_cancel_skips_a_presence_that_is_not_booked(state):
    portal = FakePortal()
    set_slot_state(portal, date(2026, 11, 2), Item.REPAS, state)
    outcome = service.cancel(portal, [date(2026, 11, 2)], [Item.REPAS], today=TODAY)
    assert outcome.status is Status.NOTHING_TO_DO
    assert outcome.requests[0].result is RequestResult.NOT_BOOKED
    assert outcome.requests[0].state == state
    assert portal.staged == []


def test_cancel_of_a_pending_presence_goes_through():
    portal = FakePortal()
    set_slot_state(portal, date(2026, 11, 2), Item.REPAS, State.PENDING)
    outcome = service.cancel(portal, [date(2026, 11, 2)], [Item.REPAS], today=TODAY)
    assert outcome.status is Status.DRY_RUN_OK
    assert outcome.requests[0].result is RequestResult.TO_CANCEL


@pytest.mark.parametrize("state", [State.CANCEL_PENDING, State.REFUSED, State.CANCELLED])
def test_book_of_a_slot_held_by_a_presence_that_is_not_booked_is_rejected(state):
    portal = FakePortal()
    set_slot_state(portal, date(2026, 11, 2), Item.REPAS, state)
    outcome = service.book(portal, [date(2026, 11, 2)], [Item.REPAS], today=TODAY)
    assert outcome.status is Status.REJECTED
    assert outcome.requests[0].result is RequestResult.NOT_FREE
    assert portal.staged == []


@pytest.mark.parametrize("action", [service.book, service.cancel])
def test_a_slot_in_an_unknown_state_is_never_guessed(action):
    portal = FakePortal()
    set_slot_state(portal, date(2026, 11, 2), Item.REPAS, State.UNKNOWN)
    outcome = action(portal, [date(2026, 11, 2)], [Item.REPAS], today=TODAY)
    assert outcome.status is Status.REJECTED
    assert outcome.requests[0].result is RequestResult.AMBIGUOUS
    assert portal.staged == []


@pytest.mark.parametrize(("now", "french_day"), [
    (datetime(2026, 12, 6, 23, 30, tzinfo=UTC), date(2026, 12, 7)),
    (datetime(2026, 7, 1, 22, 30, tzinfo=UTC), date(2026, 7, 2)),
    (datetime(2026, 7, 1, 21, 30, tzinfo=UTC), date(2026, 7, 1)),
])
def test_today_is_the_french_date_whatever_the_machine_time_zone(now, french_day):
    assert portal_today(now) == french_day


def test_this_week_and_the_past_follow_the_french_date(monkeypatch):
    monkeypatch.setattr(service, "portal_today", lambda: date(2026, 12, 7))
    assert service.week_window(0) == (date(2026, 12, 7), date(2026, 12, 13))
    outcome = service.book(FakePortal(), [date(2026, 12, 6)], [Item.REPAS])
    assert outcome.status is Status.REJECTED and "dates in the past: 2026-12-06" in outcome.message
