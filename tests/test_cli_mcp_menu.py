import asyncio
import json
from datetime import date
from pathlib import Path

import pytest

from fakes import FIXTURES, FakePortal
from portail_familles import cli, service
from portail_familles import menu as pdf_menu
from portail_familles.model import Item
from portail_familles.portal import PortalError


@pytest.fixture(autouse=True)
def no_side_effects(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "LOG_DIR", tmp_path)
    monkeypatch.setattr(service, "DETAIL_PAUSE", 0)
    monkeypatch.delenv(service.READ_ONLY_ENV, raising=False)


class BrokenPortal(FakePortal):
    def login(self) -> str:
        raise PortalError("login failed: wrong password")


def test_cli_error_is_json_with_exit_code_1(monkeypatch, capsys):
    monkeypatch.setattr(cli, "PortalClient", BrokenPortal)
    assert cli.main(["reservations"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out == {"error": "login failed: wrong password", "type": "PortalError"}


def test_cli_rejected_request_exits_2(monkeypatch, capsys):
    monkeypatch.setattr(cli, "PortalClient", FakePortal)
    assert cli.main(["book", "--dates", "2020-01-01", "--items", "repas"]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "rejected"


def test_cli_rejects_unknown_items_before_any_call(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["book", "--dates", "2026-11-06", "--items", "piscine"])
    assert exc.value.code == 2


def test_cli_weeks_argument():
    args = cli.build_parser().parse_args(["bookings", "--weeks", "0:1"])
    start, end = args.weeks
    assert start.weekday() == 0 and (end - start).days == 13


def test_mcp_tools_and_item_schema():
    from portail_familles import server as mcp_server

    tools = {t.name: t for t in asyncio.run(mcp_server.server.list_tools())}
    assert set(tools) == {"get_bookings", "get_week_bookings", "get_day", "get_menu", "get_offer", "list_reservations", "book", "cancel"}
    schema = json.dumps(tools["book"].input_schema)
    assert all(item.value in schema for item in Item)
    assert tools["get_bookings"].annotations.read_only_hint is True
    assert tools["cancel"].annotations.destructive_hint is True


def test_menu_parser_on_the_published_pdf():
    pdf = FIXTURES / "menu-2026-11-02_2026-12-31.pdf"
    menu = pdf_menu.parse_pdf(Path(pdf), date(2026, 10, 26))
    assert len(menu) == 44
    # Friday 6 Nov has no entrée: a column shift would move a dish to the wrong day.
    assert menu["2026-11-06"]["entree"] == "" and menu["2026-11-06"]["plat"] == "Poisson"
    assert menu["2026-11-11"]["ferie"] is True
    # "1er" sits on a lower baseline than its month word.
    assert menu["2026-12-01"]["plat"] == "Bœuf Bourguignon sans vin"
