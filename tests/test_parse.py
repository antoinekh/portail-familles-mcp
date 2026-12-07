import json
from datetime import date, datetime

import pytest

from fakes import fixture, fixture_planning
from portail_familles.model import Item, State, item_of, state_of
from portail_familles.portal import (
    PortalClient,
    PortalError,
    PortalRefused,
    cancel_entry,
    form_action,
    new_entry,
    page_period_id,
    parse_child,
    parse_confirmation,
    parse_detail,
    parse_list,
    parse_periods,
    parse_recap,
    split_ajax,
    wire_list,
)


def test_list_rows_carry_span_place_and_state():
    page, total = parse_list(fixture("list.json"))
    assert total == 4
    rows = {r.id: r for r in page}
    cancelled = rows["79343"]
    assert (cancelled.start, cancelled.end) == (date(2026, 11, 6), date(2026, 11, 6))
    assert cancelled.created == datetime(2026, 10, 24, 8, 51)
    assert cancelled.accueil == "PERISCOLAIRE"
    assert cancelled.state_label == "Réservation annulée"
    assert rows["79169"].accueil == "PETITES VACANCES"
    assert any("d'autres refusées" in r.state_label for r in rows.values())


def test_list_rejects_a_non_json_answer():
    with pytest.raises(PortalError):
        parse_list("<html>error</html>")


def test_detail_maps_items_states_and_deadline():
    resa = parse_detail("79340", fixture("detail-accepted.html"))
    assert resa.numero == "079340"
    assert resa.periode == "GM REPAS et GARDERIE sept à déc 2026"
    assert [(p.day, p.item, p.state, p.deadline) for p in resa.presences] == [
        (date(2026, 12, 18), Item.REPAS, State.ACCEPTED, date(2026, 12, 15)),
        (date(2026, 12, 18), Item.GARDERIE_SOIR, State.ACCEPTED, date(2026, 12, 15)),
    ]
    assert all(p.booked for p in resa.presences)


def test_cancelled_presence_is_not_booked():
    resa = parse_detail("79343", fixture("detail-cancelled.html"))
    (presence,) = resa.presences
    assert presence.state is State.CANCELLED
    assert not presence.booked


def test_detail_page_gives_form_action_and_period():
    page = fixture("detail-accepted.html")
    assert "Fiche_Reservation_CLSH" in form_action(page)
    assert page_period_id(page) == "558"


def test_detail_rejects_another_page():
    with pytest.raises(PortalError):
        parse_detail("1", "<html>Mon compte famille</html>")


def test_child_and_periods():
    child = parse_child(split_ajax(fixture("referents.txt"), "INIT_REFERENT_CLSH"))
    assert (child.action, child.child_id, child.member_id) == ("CREATION_RESA_CLSH", "1234", "0")
    periods = parse_periods(fixture("creation.html"))
    assert [(p.id, p.accueil) for p in periods] == [("562", "MERCREDIS"), ("558", "PERISCOLAIRE")]


def test_planning_cells_free_booked_and_owner():
    planning = fixture_planning("558")
    booked = planning.find(date(2026, 11, 2), Item.REPAS)
    assert booked is not None and not booked.free
    assert (booked.state, booked.owner_numero, booked.portal_id, booked.presence_id) == (State.ACCEPTED, "77907", "1161686", "2306323")
    free = planning.find(date(2026, 11, 6), Item.GARDERIE_SOIR)
    assert free is not None and free.free and free.state is None
    assert planning.find(date(2026, 11, 6), Item.REPAS_PANIER) is not None
    assert planning.find(date(2026, 11, 7), Item.REPAS) is None


def test_planning_labels_keep_apostrophes():
    labels = {c.label for c in fixture_planning("562").cells}
    assert "JOURNEE (ne pas oublier d'inscrire le repas)" in labels
    assert {c.item for c in fixture_planning("562").cells} == {Item.JOURNEE, Item.REPAS, Item.MATIN, Item.APRES_MIDI, Item.REPAS_PANIER}


def test_recaps_of_book_and_cancel():
    book = parse_recap(split_ajax(fixture("stage-book.txt"), "VALIDE_PLANNING"))
    assert book.valid and book.lines == ((date(2026, 11, 6), "GARDERIE SOIR"),)
    cancel = parse_recap(split_ajax(fixture("stage-cancel.txt"), "VALIDE_PLANNING"))
    assert cancel.valid and cancel.lines == ((date(2026, 12, 18), "REPAS ENFANT"),)


@pytest.mark.parametrize(("name", "numero"), [("commit-book.txt", "79357"), ("commit-cancel.txt", "79358")])
def test_confirmation_of_real_commits(name, numero):
    # Recorded on 2026-10-26: one booking, then its cancellation (a new reservation).
    assert parse_confirmation(split_ajax(fixture(name), "RETOUR_CONFIRMATION_RESA")) == (True, numero)


def test_unknown_confirmation_is_not_ok():
    assert parse_confirmation("<div>autre chose</div>") == (False, None)


def test_split_ajax_errors():
    with pytest.raises(PortalRefused, match="date limite"):
        split_ajax("ERREUR\t<b>date limite dépassée</b>", "VALIDE_PLANNING")
    with pytest.raises(PortalError, match="raw WebDev page"):
        split_ajax("<html>Le contexte est inconnu</html>", "VALIDE_PLANNING")
    with pytest.raises(PortalError, match="expected VALIDE_PLANNING"):
        split_ajax("INIT_PLANNING\t...", "VALIDE_PLANNING")


def test_wire_entries_match_the_committed_example():
    planning = fixture_planning("558")
    repas = planning.find(date(2026, 12, 18), Item.REPAS)
    soir = planning.find(date(2026, 12, 18), Item.GARDERIE_SOIR)
    assert repas is not None and soir is not None
    free_repas = repas.__class__(**{**repas.__dict__, "portal_id": "0", "presence_id": "0"})
    free_soir = soir.__class__(**{**soir.__dict__, "portal_id": "0", "presence_id": "0"})
    # Real wire list of the edit committed on 2026-10-23 (ARCHITECTURE.md).
    assert wire_list([new_entry(free_repas), new_entry(free_soir)]) == "0;0;nouvelle;20261218;36;/##;##0;0;nouvelle;20261218;24;/##;##"
    booked = planning.find(date(2026, 11, 2), Item.REPAS)
    assert booked is not None
    assert cancel_entry(booked) == "1161686;2306323;AnnulationEnAttente;20261102;36;/"


@pytest.mark.parametrize(("label", "item"), [
    ("REPAS ENFANT", Item.REPAS),
    ("REPAS PANIER ENFANT uniquement pour les enfants allergiques", Item.REPAS_PANIER),
    ("GARDERIE SOIR", Item.GARDERIE_SOIR),
    ("Garderie matin", Item.GARDERIE_MATIN),
    ("JOURNEE (ne pas oublier d'inscrire le repas)", Item.JOURNEE),
    ("APRES MIDI", Item.APRES_MIDI),
    ("Après-midi", Item.APRES_MIDI),
    ("MATIN", Item.MATIN),
    ("GOUTER (NE PAS UTILISER)", None),
])
def test_item_of(label, item):
    assert item_of(label) is item


def test_state_of():
    assert state_of("presence Annulee ui-priority-secondary") is State.CANCELLED
    assert state_of("Acceptee") is State.ACCEPTED
    assert state_of("presence AnnulationEnAttente") is State.CANCEL_PENDING
    assert state_of("presence") is State.UNKNOWN


def test_list_rows_reads_every_page(monkeypatch):
    monkeypatch.setenv("PORTAIL_FAMILLES_URL", "https://portal.test")
    rows = json.loads(fixture("list.json"))["aaData"]
    starts: list[int] = []

    def page(proc: str, params: dict[str, str], action: str | None = None) -> str:
        start, length = int(params["iDisplayStart"]), int(params["iDisplayLength"])
        starts.append(start)
        return json.dumps({"iTotalRecords": len(rows), "iTotalDisplayRecords": len(rows), "aaData": rows[start:start + length]})

    client = PortalClient()
    monkeypatch.setattr(client, "ajax", page)
    assert [r.id for r in client.list_rows(3)] == ["79343", "79340", "79169", "77907"]
    assert starts == [0, 3]
