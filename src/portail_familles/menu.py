"""Canteen menu: fetch the portal's menu PDF and parse it into per-date meals.

The portal publishes the restaurant scolaire menus as PDF attachments behind
`Permalien.awp?refpl=...` links listed on the account page ("Menus du 2 novembre
au 31 décembre"). The PDF is a Word export: one page per week, five weekday
columns, rows entrée / plat / garniture / laitage / dessert.

Parsing notes (do not regress these):
- `pdftotext -layout` shifts columns as soon as one cell is empty (Friday 6 Nov
  2026 has no entrée), which silently attributes a dish to the wrong day. Use
  word coordinates (`pdfplumber.extract_words`) and the weekday headers as the
  column anchors instead.
- "VÉGÉTARIEN" and "FÉRIÉ" markers sit in the body band of their column: they are
  flags, not dishes, so they are pulled out before the row clustering.
- A missing row on a page must not shift the roles: the five row bands are learned
  across every page of the PDF, then each page's rows snap to the nearest band.
"""
from __future__ import annotations

import html
import io
import json
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import BinaryIO

from portail_familles.config import CACHE_DIR
from portail_familles.model import portal_today

MONTHS = {
    "janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5,
    "juin": 6, "juillet": 7, "août": 8, "aout": 8, "septembre": 9,
    "octobre": 10, "novembre": 11, "décembre": 12, "decembre": 12,
}
WEEKDAYS = ("Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi")
ROLES = ("entree", "plat", "garniture", "laitage", "dessert")
FLAGS = {"VÉGÉTARIEN": "vegetarien", "VEGETARIEN": "vegetarien",
         "FÉRIÉ": "ferie", "FERIE": "ferie"}
ROW_GAP = 14.0        # pt: vertical gap that starts a new dish row
BAND_TOL = 22.0       # pt: how far a page row may sit from a learned band
CELL_TOL = 70.0       # pt: how far a word may sit from its column centre
CACHE_MAX_AGE = timedelta(days=7)
# A date outside every menu is asked again after this, so a new publication is found.
MISS_MAX_AGE = timedelta(hours=24)
MISSES_FILE = "misses.json"


class NotAWeeklyMenu(RuntimeError):
    """A published PDF without the weekly grid, such as the menu of one special day."""


# ---------------------------------------------------------------- portal side

def menu_links(page: str) -> list[dict[str, str]]:
    """Menu PDF links on the account page, in page order: [{label, url}]."""
    links: list[dict[str, str]] = []
    for m in re.finditer(r"<a\b[^>]*>(.*?)</a>", page, re.S | re.I):
        text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", m.group(1)))).strip()
        href = re.search(r"href='([^']+)'|href=\"([^\"]+)\"", m.group(0))
        url = html.unescape((href.group(1) or href.group(2)) if href else "")
        if not url or "Permalien.awp" not in url:
            continue
        if not re.search(r"(?i)\bmenus?\b", text):
            continue
        links.append({"label": text, "url": url})
    return links


def download(session, url: str) -> bytes:
    resp = session.get(url, allow_redirects=True)
    if resp.status_code != 200 or not resp.content.startswith(b"%PDF"):
        raise RuntimeError(
            f"menu download failed: status {resp.status_code}, "
            f"{resp.headers.get('content-type')}"
        )
    return resp.content


# ------------------------------------------------------------------- parsing

@dataclass
class PageInfo:
    words: list[dict]      # flags removed
    centres: dict[str, float]
    dates: dict[str, date]
    top: float
    bottom: float


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _pick_year(day: int, month: int, ref: date) -> int:
    """Menus carry no year: pick the candidate inside [ref - 60 d, ref + 400 d]."""
    lo, hi = ref - timedelta(days=60), ref + timedelta(days=400)
    for year in (ref.year - 1, ref.year, ref.year + 1):
        try:
            candidate = date(year, month, day)
        except ValueError:
            continue
        if lo <= candidate <= hi:
            return year
    return ref.year


def _inspect_page(words: list[dict], ref: date) -> PageInfo | None:
    heads = [w for w in words if w["text"] in WEEKDAYS]
    if len(heads) < 2:  # the last page of a menu can hold only the first days of a week
        return None
    heads.sort(key=lambda w: w["x0"])
    centres = {w["text"]: (w["x0"] + w["x1"]) / 2 for w in heads}

    # Date tokens ("2 novembre", "1er décembre") sit on the text row under the labels.
    # Do NOT pair adjacent words from a global sort: "1er" has a different baseline
    # than its month word (superscript), so its sort key separates the pair.
    month_words = [w for w in words if w["text"].lower() in MONTHS]
    date_words: list[dict] = []
    dates: dict[str, date] = {}
    for w in words:
        m = re.fullmatch(r"(\d{1,2})(?:er)?", w["text"])
        if not m:
            continue
        near = [x for x in month_words
                if abs(x["top"] - w["top"]) < 6 and -2 <= x["x0"] - w["x1"] < 25]
        if not near:
            continue
        nxt = min(near, key=lambda x: x["x0"] - w["x1"])
        day, month = int(m.group(1)), MONTHS[nxt["text"].lower()]
        d = date(_pick_year(day, month, ref), month, day)
        centre = (w["x0"] + nxt["x1"]) / 2
        col = min(centres, key=lambda k: abs(centres[k] - centre))
        if abs(centres[col] - centre) > CELL_TOL:  # date outside the weekday grid
            continue
        dates[col] = d
        date_words.extend((w, nxt))
    if not dates:
        return None

    top = max(w["bottom"] for w in date_words) + 3
    legend = [w["top"] for w in words if w["text"].startswith("Légende")]
    bottom = min(legend) if legend else max(w["bottom"] for w in words)
    return PageInfo([w for w in words if w["text"] not in FLAGS], centres, dates, top, bottom)


def _group_rows(words: list[dict], top: float, bottom: float) -> list[list[dict]]:
    """Cluster body words into dish rows."""
    body = sorted((w for w in words if top < w["top"] < bottom), key=lambda w: (w["top"], w["x0"]))
    groups: list[list[dict]] = []
    for w in body:
        if groups and w["top"] - min(x["top"] for x in groups[-1]) < ROW_GAP:
            groups[-1].append(w)
        else:
            groups.append([w])
    return groups


def _learn_bands(pages: list[PageInfo]) -> list[float]:
    """The template's five row y-positions, learned from every page."""
    tops = sorted(min(w["top"] for w in g) for p in pages for g in _group_rows(p.words, p.top, p.bottom))
    bands: list[float] = []
    for t in tops:
        if not bands or t - bands[-1] > 10:
            bands.append(t)
        else:  # average into the band to absorb the odd 1-2 pt drift
            bands[-1] = (bands[-1] + t) / 2
    if len(bands) > 5:  # keep the five densest bands
        freq = {round(b): sum(1 for t in tops if abs(t - b) <= 10) for b in bands}
        bands = sorted(sorted(bands, key=lambda b: -freq[round(b)])[:5])
    while len(bands) < 5:
        bands.append((bands[-1] if bands else 90.0) + 57.0)
    return bands


def _cell(group: list[dict], centre: float) -> str:
    lines: dict[int, list[dict]] = {}
    for w in group:
        if abs((w["x0"] + w["x1"]) / 2 - centre) <= CELL_TOL:
            lines.setdefault(round(w["top"] / 6), []).append(w)
    return _norm(" ".join(
        " ".join(x["text"] for x in sorted(lines[k], key=lambda w: w["x0"])) for k in sorted(lines)
    ))


def parse_pdf(source: Path | BinaryIO, ref: date) -> dict[str, dict]:
    """{ISO date: {entree, plat, garniture, laitage, dessert, vegetarien, ferie}}."""
    import pdfplumber

    infos: list[PageInfo] = []
    flags_per_page: list[dict[str, set[str]]] = []
    with pdfplumber.open(source) as pdf:
        for page in pdf.pages:
            words = page.extract_words(use_text_flow=False)
            info = _inspect_page(words, ref)
            if info is None:
                continue
            infos.append(info)
            flags: dict[str, set[str]] = {c: set() for c in info.centres}
            for w in words:
                key = FLAGS.get(w["text"])
                if not key:
                    continue
                centre = (w["x0"] + w["x1"]) / 2
                col = min(info.centres, key=lambda k: abs(info.centres[k] - centre))
                if abs(info.centres[col] - centre) <= CELL_TOL:
                    flags[col].add(key)
            flags_per_page.append(flags)

    bands = _learn_bands(infos)
    menu: dict[str, dict] = {}
    for info, flags in zip(infos, flags_per_page, strict=True):
        by_band: dict[int, list[dict]] = {}
        for g in _group_rows(info.words, info.top, info.bottom):
            top = min(w["top"] for w in g)
            idx = min(range(5), key=lambda i: abs(bands[i] - top))
            if abs(bands[idx] - top) <= BAND_TOL:
                by_band.setdefault(idx, []).extend(g)
        for col, centre in info.centres.items():
            d = info.dates.get(col)
            if not d:
                continue
            entry = {role: "" for role in ROLES}
            for idx, g in by_band.items():
                text = _cell(g, centre)
                if text:
                    entry[ROLES[idx]] = text
            entry["vegetarien"] = "vegetarien" in flags[col]
            entry["ferie"] = "ferie" in flags[col]
            menu[d.isoformat()] = entry
    return dict(sorted(menu.items()))


# --------------------------------------------------------------------- cache

def _write_atomic(path: Path, data: bytes) -> None:
    # A tool call in another thread must never read a half-written file.
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as fh:
        fh.write(data)
    os.replace(fh.name, path)


def _is_fresh(fetched: str, max_age: timedelta) -> bool:
    try:
        return datetime.now() - datetime.fromisoformat(fetched) <= max_age
    except (TypeError, ValueError):
        return False


def save(menu: dict[str, dict], pdf_bytes: bytes, source: dict[str, str], ref: date) -> Path:
    """Write the parsed JSON next to the PDF, named by the covered range."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    days = sorted(menu)
    stem = f"menu_cantine_{days[0]}_{days[-1]}"
    _write_atomic(CACHE_DIR / f"{stem}.pdf", pdf_bytes)
    json_path = CACHE_DIR / f"{stem}.json"
    _write_atomic(json_path, json.dumps({
        "source": source,
        "fetched": datetime.now().isoformat(timespec="seconds"),
        "parsed_for": ref.isoformat(),
        "days": menu,
    }, ensure_ascii=False, indent=1).encode("utf-8"))
    return json_path


def _fresh_caches() -> list[dict]:
    """Every cached menu younger than CACHE_MAX_AGE, newest first."""
    found: list[dict] = []
    for path in CACHE_DIR.glob("menu_cantine_*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if data.get("days") and _is_fresh(data.get("fetched", ""), CACHE_MAX_AGE):
            found.append(data)
    return sorted(found, key=lambda data: data["fetched"], reverse=True)


def _cache_meta(cached: dict) -> dict:
    return {**(cached.get("source") or {}), "fetched": cached.get("fetched"), "cache": True}


def _covers(menu: dict[str, dict], key: str) -> bool:
    # A menu answers for every date of its range: a weekend or a holiday inside it has no meal.
    return min(menu) <= key <= max(menu)


def _misses() -> dict[str, str]:
    try:
        return json.loads((CACHE_DIR / MISSES_FILE).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _record_miss(key: str) -> None:
    misses = {day: at for day, at in _misses().items() if _is_fresh(at, MISS_MAX_AGE)}
    misses[key] = datetime.now().isoformat(timespec="seconds")
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    _write_atomic(CACHE_DIR / MISSES_FILE, json.dumps(misses, indent=1).encode("utf-8"))


# ------------------------------------------------------------------ public API

def _links(client) -> list[dict[str, str]]:
    links = menu_links(client.account_page())
    if not links:
        raise RuntimeError("no menu link found on the account page")
    return links


def _load_link(client, link: dict[str, str]) -> tuple[dict[str, dict], dict]:
    """Download + parse + cache one published menu."""
    pdf = download(client.session, link["url"])
    today = portal_today()
    menu = parse_pdf(io.BytesIO(pdf), today)
    if not menu:
        raise NotAWeeklyMenu(f"menu '{link['label']}' parsed to nothing")
    save(menu, pdf, link, today)
    return menu, {**link, "fetched": datetime.now().isoformat(timespec="seconds"), "cache": False}


def fetch_calendar(client, refresh: bool = False) -> tuple[dict[str, dict], dict]:
    """Whole published calendar as {ISO date: meal}, plus its meta (cache or portal)."""
    if not refresh and (cached := _fresh_caches()):
        return cached[0]["days"], _cache_meta(cached[0])

    last_error: Exception | None = None
    for link in reversed(_links(client)):  # the newest publication is listed last
        try:
            return _load_link(client, link)
        except RuntimeError as exc:
            last_error = exc
    raise RuntimeError(f"could not read any published menu ({last_error})")


def get_menu(client, on_date: date, refresh: bool = False) -> tuple[dict | None, dict]:
    """One day's meal (None when that day has none), from a fresh cache when possible, else from the portal.

    Every published menu is tried (newest first) so a date covered by the previous
    publication still resolves: the portal can keep the old links listed.
    """
    key = on_date.isoformat()
    if not refresh:
        for cached in _fresh_caches():
            if _covers(cached["days"], key):
                return cached["days"].get(key), _cache_meta(cached)
        if _is_fresh(_misses().get(key, ""), MISS_MAX_AGE):
            return None, {"label": "", "cache": True}

    errors: list[str] = []
    for link in reversed(_links(client)):
        try:
            menu, meta = _load_link(client, link)
        except NotAWeeklyMenu:
            continue
        except RuntimeError as exc:
            errors.append(f"{link['label']}: {exc}")
            continue
        if _covers(menu, key):
            return menu.get(key), meta
    if errors:
        # A menu that could not be downloaded may hold this date: "no menu" would be a guess.
        raise RuntimeError(f"no downloaded menu covers {key}; failed: {'; '.join(errors)}")
    _record_miss(key)
    return None, {"label": "", "cache": False}
