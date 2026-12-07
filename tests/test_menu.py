from datetime import date

import pytest

from fakes import FIXTURES
from portail_familles import menu as pdf_menu

PDF = FIXTURES / "menu-2026-11-02_2026-12-31.pdf"
ACCOUNT_PAGE = "<a href='https://portal.test/Permalien.awp?refpl=1'>Menus du 2 novembre au 31 décembre</a>"


class MenuPortal:
    session = None

    def login(self) -> str:
        return ACCOUNT_PAGE


@pytest.fixture
def downloads(monkeypatch) -> list[str]:
    calls: list[str] = []

    def fake_download(session, url: str) -> bytes:
        calls.append(url)
        return PDF.read_bytes()

    monkeypatch.setattr(pdf_menu, "download", fake_download)
    return calls


@pytest.fixture(scope="module")
def parsed() -> dict[str, dict]:
    return pdf_menu.parse_pdf(PDF, date.today())


@pytest.fixture
def published_days(parsed) -> list[date]:
    # The PDF has no year: the parser picks it from today, so the tests read the dates back.
    return [date.fromisoformat(d) for d in parsed]


def test_two_loads_at_the_same_time_do_not_share_a_file(monkeypatch, downloads, published_days):
    real_parse = pdf_menu.parse_pdf
    nested: list[bool] = []

    def parse_while_another_load_runs(source, ref):
        if not nested:
            nested.append(True)
            pdf_menu.get_menu(MenuPortal(), published_days[0], refresh=True)
        return real_parse(source, ref)

    monkeypatch.setattr(pdf_menu, "parse_pdf", parse_while_another_load_runs)
    entry, _ = pdf_menu.get_menu(MenuPortal(), published_days[0], refresh=True)
    assert entry is not None and entry["plat"]
