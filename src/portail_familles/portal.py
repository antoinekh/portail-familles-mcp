"""Wire client and page parsers for the portail-familles WebDev site (details in ARCHITECTURE.md)."""
from __future__ import annotations

import html
import json
import re
import time
from datetime import date, datetime

import requests

from portail_familles import config
from portail_familles.model import Cell, Child, ListRow, Period, Planning, Presence, Recap, Reservation, item_of, state_of

UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36"
)
HTTP_TIMEOUT = 30.0

ENTRY_SEPARATOR = "##;##"


class PortalError(RuntimeError):
    """The portal answered something the client does not understand."""


class ContextExpired(PortalError):
    """WebDev dropped the session context: start again with a fresh login."""


class PortalRefused(PortalError):
    """The portal answered ERREUR: a business refusal with a message for the user."""


# ------------------------------------------------------------------ parsers


def text_of(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def fr_date(text: str) -> date:
    m = re.search(r"(\d{2})/(\d{2})/(\d{4})", text)
    if not m:
        raise PortalError(f"no dd/mm/yyyy date in {text!r}")
    return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))


def fr_datetime(text: str) -> datetime:
    m = re.search(r"(\d{2})/(\d{2})/(\d{4}) à (\d{2}):(\d{2})", text)
    if not m:
        raise PortalError(f"no 'dd/mm/yyyy à hh:mm' in {text!r}")
    day, month, year, hour, minute = (int(g) for g in m.groups())
    return datetime(year, month, day, hour, minute)


def split_ajax(body: str, expected: str) -> str:
    code, sep, payload = body.partition("\t")
    if not sep:
        raise PortalError(f"raw WebDev page instead of an AJAX answer: {text_of(body)[:300]}")
    if code == "ERREUR":
        raise PortalRefused(text_of(payload) or "ERREUR without message")
    if code != expected:
        raise PortalError(f"expected {expected}, got {code}: {text_of(payload)[:300]}")
    return payload


def form_action(page: str) -> str:
    m = re.search(r'ACTION="([^"]+)"', page)
    if not m:
        raise PortalError(f"no form ACTION in the page: {text_of(page)[:300]}")
    return m.group(1)


def _required(pattern: str, text: str, what: str, flags: int = 0) -> str:
    m = re.search(pattern, text, flags)
    if not m:
        raise PortalError(f"{what} not found: the portal markup changed")
    return html.unescape(m.group(1)).strip()


def parse_list(body: str) -> tuple[list[ListRow], int]:
    """One page of the reservation list, and the number of rows of the whole list."""
    try:
        data = json.loads(body)
        cells, total = data["aaData"], int(data["iTotalDisplayRecords"])
    except (ValueError, KeyError, TypeError) as exc:
        raise PortalError(f"reservation list is not the DataTable JSON: {body[:200]}") from exc
    rows: list[ListRow] = []
    for c in cells:
        place, _, periode = c[3].partition("<br>")
        span = re.search(r"Du\s*(\d{2}/\d{2}/\d{4})\s*au\s*(\d{2}/\d{2}/\d{4})", c[4])
        state = re.search(r"<strong>([^<]+)", c[5])
        rows.append(ListRow(
            id=c[0],
            numero=c[1],
            created=fr_datetime(c[4]),
            start=fr_date(span.group(1)) if span else None,
            end=fr_date(span.group(2)) if span else None,
            accueil=text_of(place.partition(" / ")[2] or place),
            periode=text_of(periode),
            state_label=html.unescape(state.group(1)) if state else text_of(c[5]),
        ))
    return rows, total


def parse_detail(resa_id: str, page: str) -> Reservation:
    start = page.find("<div class='enteteResa")
    end = page.find("<div id='divTabPresences'", start)
    if start == -1 or end == -1:
        raise PortalError(f"detail {resa_id}: response is not a reservation detail page")
    entete = page[start:end]
    table = page[end:page.find("</table>", end)]
    # Mixed-state reservations render no single "Etat de la réservation" line.
    m_state = re.search(r"Etat de la réservation : <strong>([^<]+)", entete)

    presences: list[Presence] = []
    day: date | None = None
    for row in re.findall(r"<tr class='presence[^>]*>(.*?)</tr>", table, re.S):
        date_cell = re.search(r"class='colDate[^>]*>(.*?)</td>", row, re.S)
        if date_cell:
            day = fr_date(date_cell.group(1))
        if day is None:
            raise PortalError(f"detail {resa_id}: presence row before any date")
        state_label = re.search(r"<span class='libEtat'>([^<]+)", row)
        deadline = re.search(r"possible jusqu'au (\d{2}/\d{2}/\d{4})", row)
        for css, label in re.findall(r"<li idpresence='\d+' class='([^']*)'>([^<]+)</li>", row):
            label = html.unescape(label).strip()
            presences.append(Presence(
                day=day,
                item=item_of(label),
                label=label,
                state=state_of(css),
                state_label=state_label.group(1).strip() if state_label else "",
                deadline=fr_date(deadline.group(1)) if deadline else None,
            ))

    return Reservation(
        id=resa_id,
        numero=_required(r"réservation : <strong>(\d+)", entete, "reservation number"),
        created=fr_datetime(_required(r"\( du ([^)]+)\)", entete, "creation date")),
        state_label=html.unescape(m_state.group(1)) if m_state else "états mixtes (non affiché)",
        etablissement=_required(r"detailChoix etablissement.*?<img[^>]*>([^<]+)", entete, "etablissement"),
        accueil=_required(r"detailChoix accueil.*?<img[^>]*>([^<]+)", entete, "accueil"),
        periode=_required(r"detailChoix periode.*?<img[^>]*>([^<]+)", entete, "periode"),
        presences=tuple(presences),
    )


def parse_child(payload: str) -> Child:
    block = payload[payload.find("id='ListeUsagersResaCLSH'"):]
    m = re.search(
        r"<li[^>]*action='([^']+)'[^>]*idenfant='(\d+)'[^>]*idadherent='(\d+)'[^>]*>([^<]+)</li>", block
    )
    if not m:
        raise PortalError("no child listed for a new reservation")
    return Child(action=m.group(1), child_id=m.group(2), member_id=m.group(3), name=html.unescape(m.group(4)).strip())


def parse_periods(page: str) -> list[Period]:
    periods: list[Period] = []
    accueil = ""
    spans = re.finditer(r"<span id='([AP])_[^']*'[^>]*idPeriode='(\d+)'[^>]*>(?:<img[^>]*>)?([^<]+)</span>", page)
    for kind, period_id, label in (m.groups() for m in spans):
        if kind == "A":
            accueil = html.unescape(label).strip()
        else:
            periods.append(Period(id=period_id, label=html.unescape(label).strip(), accueil=accueil))
    return periods


def page_period_id(page: str) -> str:
    return _required(r"var gIdPeriode=(\d+)", page, "gIdPeriode")


def parse_planning(period_id: str, payload: str) -> Planning:
    labels = {
        rub: html.unescape(title).strip()
        for rub, title in re.findall(r"<th class='rubrique[^>]*rub='(\d+)'[^>]*><span\s+title='([^']*)'", payload)
    }
    cells: list[Cell] = []
    for css, body in re.findall(r"<a class='([^']*)'(\s+idportailpresence=.*?)</a>", payload, re.S):
        # The tooltip title holds HTML with its own quoted attributes: read the cell attributes before it.
        head = body.split(' title="', 1)[0]
        attrs = dict(re.findall(r"(\w+)='([^']*)'", head))
        rub = attrs["rub"]
        label = labels.get(rub) or html.unescape(attrs.get("titrecolonne", "")).strip()
        portal_id, presence_id = attrs["idportailpresence"], attrs["idpresence"]
        free = portal_id == "0" and presence_id == "0"
        owner = re.search(r"Réservation n°<strong>(\d+)</strong>", body)
        cells.append(Cell(
            day=datetime.strptime(attrs["date"], "%Y%m%d").date(),
            rub=rub,
            label=label,
            item=item_of(label),
            portal_id=portal_id,
            presence_id=presence_id,
            listeact=attrs.get("listeact", "/"),
            listeact_origin=attrs.get("listeactorigine", "/"),
            state=None if free else state_of(attrs.get("etatorigine", "") + " " + css),
            owner_numero=owner.group(1) if owner else None,
        ))
    if not cells:
        raise PortalError(f"planning of period {period_id} has no cell: the portal markup changed")
    return Planning(period_id=period_id, cells=tuple(cells))


def parse_recap(payload: str) -> Recap:
    lines: list[tuple[date, str]] = []
    for date_cell, rubriques in re.findall(
        r"<td class='colDate[^>]*>([^<]*)</td><td class='colDetailRubriques[^>]*>(.*?)</td>", payload, re.S
    ):
        for label in re.findall(r"<span class='librubrique'>([^<]+)</span>", rubriques):
            lines.append((fr_date(date_cell), html.unescape(label).strip()))
    return Recap(valid=re.search(r"gReservationValidePourEnreg\s*=\s*1\b", payload) is not None, lines=tuple(lines))


def parse_confirmation(payload: str) -> tuple[bool, str | None]:
    ok = "bien été prise en compte" in payload
    numero = re.search(r"réservation\s*:\s*<strong>0*(\d+)", payload)
    return ok, numero.group(1) if numero else None


# ------------------------------------------------------------- wire entries


def new_entry(cell: Cell) -> str:
    return f"0;0;nouvelle;{cell.day:%Y%m%d};{cell.rub};{cell.listeact or '/'}"


def cancel_entry(cell: Cell) -> str:
    return f"{cell.portal_id};{cell.presence_id};AnnulationEnAttente;{cell.day:%Y%m%d};{cell.rub};{cell.listeact_origin or '/'}"


def wire_list(entries: list[str]) -> str:
    return "".join(f"{entry}{ENTRY_SEPARATOR}" for entry in entries)


# ------------------------------------------------------------------- client


class TimeoutSession(requests.Session):
    # requests has no default timeout, so a stalled portal would block the tool forever.
    def request(self, *args, **kwargs) -> requests.Response:
        kwargs.setdefault("timeout", HTTP_TIMEOUT)
        return super().request(*args, **kwargs)


class PortalClient:
    def __init__(self) -> None:
        self.base = config.base_url()
        self.session = TimeoutSession()
        self.session.headers["User-Agent"] = UA
        self.action = ""
        self._account_page = ""

    def _decode(self, resp: requests.Response) -> str:
        if "ERR_BAD_CONTEXT_INVALID" in resp.headers.get("WebDevError", ""):
            raise ContextExpired("WebDev context expired")
        return resp.content.decode("iso-8859-1")

    def _get(self, url: str) -> str:
        return self._decode(self.session.get(url))

    def _post(self, action: str, data: dict[str, str]) -> str:
        return self._decode(self.session.post(self.base + action, data=data))

    def ajax(self, proc: str, params: dict[str, str] | None = None, action: str | None = None) -> str:
        data = {"WD_ACTION_": "AJAXEXECUTE", "EXECUTEPROC": proc, "WD_CONTEXTE_": "", **(params or {})}
        return self._post(action or self.action, data)

    def login(self) -> str:
        # Fresh page: the login context lives in the form action URL, not a cookie.
        index_action = form_action(self._get(self.base + "/"))
        # Login is a WebDev AJAX call: AJAXExecuteSynchrone sends PA1=email and PA2=password.
        email, password = config.credentials()
        body = self._post(index_action, {
            "WD_ACTION_": "AJAXEXECUTE", "EXECUTEPROC": "PISA_LOGIN", "WD_CONTEXTE_": "",
            "PA1": email, "PA2": password,
        })
        if not body.startswith("OK"):
            raise PortalError(f"login failed: {text_of(body)[:200]}")
        page = self._get(self.base + index_action + "?LK_AFFICHE_PAGE")
        self.action = form_action(page)
        self._account_page = page
        return page

    def account_page(self) -> str:
        """Account page of the last login: its menu permalinks need no session, so one login serves the whole call."""
        return self._account_page or self.login()

    def list_rows(self, page_size: int = 100) -> list[ListRow]:
        """Every reservation of the account, newest first, read page by page."""
        rows: list[ListRow] = []
        while True:
            # Same JSON contract as the page's DataTable (fnServerDataPerso).
            page, total = parse_list(self.ajax("PG_GESTION_DATA_TABLE", {
                "NomTable": "ResasCLSH", "Action": "FiltrageListe", "sEcho": "1", "iColumns": "7",
                "iDisplayStart": str(len(rows)), "iDisplayLength": str(page_size), "iSortingCols": "1",
                "iSortCol_0": "1", "sSortDir_0": "desc", "sSearch": "", "bRegex": "false",
            }))
            rows.extend(page)
            if not page or len(rows) >= total:
                return rows

    def _navigate(self, fields: dict[str, str]) -> str:
        # The account page's "loupe" and "Nouvelle réservation" buttons send this form.
        data = {
            "WD_BUTTON_CLICK_": "LK_ACTION_ENFANT_ADHERENT", "WD_ACTION_": "", "SA_ACTION": "",
            "SA_ID_ENFANT_SELECTIONNE": "0", "SA_ID_ADHERENT_SELECTIONNE": "0",
            "SA_ID_INSCRIPTION_SELECTIONNE": "0", "SA_ID_RESA_CLSH_SELECTIONNEE": "",
            "SA_ID_REGIE_SELECTIONNEE": "", "SA_PARAM_FACTURE_GET_FACTURE": "",
            "PageLienMenu": "", "FichierLienMenu": "", "EtatLienMenu": "", **fields,
        }
        return self._post(self.action, data)

    def _reservation_page(self, resa_id: str) -> str:
        return self._navigate({"SA_ACTION": "MODIFICATION_RESA_CLSH", "SA_ID_RESA_CLSH_SELECTIONNEE": resa_id})

    def reservation(self, resa_id: str) -> Reservation:
        # Reads only: an expired context buys one fresh login and a retry.
        try:
            return parse_detail(resa_id, self._reservation_page(resa_id))
        except ContextExpired:
            self.login()
            time.sleep(1.0)
            return parse_detail(resa_id, self._reservation_page(resa_id))

    def open_creation(self) -> tuple[str, Child, list[Period]]:
        """Fresh 'Nouvelle réservation' page: its form action, the child, the open periods."""
        self.login()
        child = parse_child(split_ajax(self.ajax("PISA_GET_REFERENTS_CLSH"), "INIT_REFERENT_CLSH"))
        page = self._navigate({
            "SA_ACTION": child.action,
            "SA_ID_ENFANT_SELECTIONNE": child.child_id,
            "SA_ID_ADHERENT_SELECTIONNE": child.member_id,
        })
        return form_action(page), child, parse_periods(page)

    def load_period(self, action: str, period_id: str) -> Planning:
        split_ajax(self.ajax("PIS_CHOIX_PERIODE", {"PA1": period_id}, action), "CHOIX_PERIDOE")
        return self.planning(action, period_id)

    def open_reservation(self, resa_id: str) -> tuple[str, str]:
        """Fresh modification page of one reservation: its form action and its period id."""
        self.login()
        page = self._reservation_page(resa_id)
        return form_action(page), page_period_id(page)

    def planning(self, action: str, period_id: str) -> Planning:
        return parse_planning(period_id, split_ajax(self.ajax("PIS_GET_PLANNING", {"PA1": period_id}, action), "INIT_PLANNING"))

    def stage(self, action: str, entries: list[str]) -> Recap:
        return parse_recap(split_ajax(self.ajax("PIS_VALIDE_PLANNING", {"PA1": wire_list(entries)}, action), "VALIDE_PLANNING"))

    def commit(self, action: str) -> tuple[bool, str | None]:
        # Zero-parameter procedure: any PA field makes WebDev answer error 1003.
        return parse_confirmation(split_ajax(self.ajax("PISA_ENREGISTRER_RESA", action=action), "RETOUR_CONFIRMATION_RESA"))
