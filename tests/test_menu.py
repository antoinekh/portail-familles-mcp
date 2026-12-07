from datetime import date, timedelta

import pytest

from fakes import FIXTURES, FakePortal
from portail_familles import menu as pdf_menu
from portail_familles import service

PDF = FIXTURES / "menu-2026-11-02_2026-12-31.pdf"
SPECIAL_DAY_PDF = FIXTURES / "menu-special-day.pdf"
ACCOUNT_PAGE = "<a href='https://portal.test/Permalien.awp?refpl=1'>Menus du 2 novembre au 31 décembre</a>"
SPECIAL_DAY_LINK = "<a href='https://portal.test/Permalien.awp?refpl=2'>Menus vendredi 18 décembre</a>"


class MenuPortal:
    session = None

    def __init__(self, page: str = ACCOUNT_PAGE) -> None:
        self.page = page

    def login(self) -> str:
        return self.page

    def account_page(self) -> str:
        return self.page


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


@pytest.fixture
def fast_parse(monkeypatch, parsed) -> None:
    # The cache tests only count downloads: parsing the real PDF again would add 3 s per load.
    monkeypatch.setattr(pdf_menu, "parse_pdf", lambda source, ref: dict(parsed))


def test_a_failed_download_is_an_error_not_a_day_without_menu(monkeypatch, published_days):
    def broken_download(session, url: str) -> bytes:
        raise RuntimeError("menu download failed: status 503")

    monkeypatch.setattr(pdf_menu, "download", broken_download)
    with pytest.raises(RuntimeError, match="status 503"):
        pdf_menu.get_menu(MenuPortal(), published_days[0])


def test_a_day_without_meal_inside_the_menu_is_answered_from_the_cache(downloads, fast_parse, published_days):
    saturday = next(d for d in (published_days[0] + timedelta(days=n) for n in range(7)) if d.weekday() == 5)
    assert pdf_menu.get_menu(MenuPortal(), saturday)[0] is None
    assert pdf_menu.get_menu(MenuPortal(), saturday)[0] is None
    assert len(downloads) == 1


def test_a_date_after_every_menu_is_downloaded_once_a_day(downloads, fast_parse, published_days):
    later = published_days[-1] + timedelta(days=3)
    assert pdf_menu.get_menu(MenuPortal(), later)[0] is None
    assert pdf_menu.get_menu(MenuPortal(), later)[0] is None
    assert len(downloads) == 1
    # A menu published since then must still be found on request.
    assert pdf_menu.get_menu(MenuPortal(), later, refresh=True)[0] is None
    assert len(downloads) == 2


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


def test_a_published_pdf_without_the_weekly_grid_does_not_hide_the_answer(monkeypatch, published_days):
    pdf_by_url = {"https://portal.test/Permalien.awp?refpl=1": PDF, "https://portal.test/Permalien.awp?refpl=2": SPECIAL_DAY_PDF}
    monkeypatch.setattr(pdf_menu, "download", lambda session, url: pdf_by_url[url].read_bytes())
    portal = MenuPortal(ACCOUNT_PAGE + SPECIAL_DAY_LINK)
    assert pdf_menu.get_menu(portal, published_days[-1] + timedelta(days=3))[0] is None
    assert pdf_menu.get_menu(portal, published_days[1], refresh=True)[0]["plat"]


class CountingPortal(FakePortal):
    session = None

    def __init__(self) -> None:
        super().__init__()
        self.page = ACCOUNT_PAGE
        self.logins = 0

    def login(self) -> str:
        self.logins += 1
        return super().login()


def test_get_day_logs_in_once_for_the_bookings_and_the_menu(monkeypatch, downloads, fast_parse, published_days):
    monkeypatch.setattr(service, "DETAIL_PAUSE", 0)
    portal = CountingPortal()
    view = service.day_view(portal, published_days[1])
    assert view["menu"]["published"] is True
    assert portal.logins == 1
