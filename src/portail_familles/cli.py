"""CLI for the portail-familles reservations: every command prints JSON on stdout.

Exit codes: 0 success, 1 error (portal, network, credentials), 2 usage error or request
rejected or refused, 3 committed but not confirmed by the read-back (check by hand).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any

from portail_familles import config, service
from portail_familles.model import Item, portal_today
from portail_familles.portal import PortalClient


def parse_day(text: str) -> date:
    if text == "today":
        return portal_today()
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"not an ISO date (YYYY-MM-DD) or 'today': {text}") from exc


def parse_days(text: str) -> list[date]:
    return [parse_day(part) for part in text.split(",") if part]


def parse_items(text: str) -> list[Item]:
    try:
        return [Item(part) for part in text.split(",") if part]
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"items are: {', '.join(Item)}") from exc


def parse_window(text: str) -> tuple[date, date]:
    first, _, last = text.partition(":")
    return parse_day(first), parse_day(last or first)


def parse_weeks(text: str) -> tuple[date, date]:
    m = re.fullmatch(r"(-?\d+)(?::(-?\d+))?", text)
    if not m:
        raise argparse.ArgumentTypeError("--weeks takes signed week offsets: 0, 1, -1, 0:1")
    return service.week_window(int(m.group(1)), int(m.group(2)) if m.group(2) else None)


def add_window(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--window", type=parse_window, metavar="DATE[:DATE]", help="ISO dates, both included")
    group.add_argument("--weeks", type=parse_weeks, metavar="A[:B]", help="Monday of week A to Sunday of week B, 0 = this week")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="portail-familles",
        description="School, canteen and leisure-center reservations on a portail-familles.net site. Every command prints JSON.",
        epilog=(
            "Exit codes: 0 success, 1 error, 2 usage error or request rejected/refused, 3 committed but "
            f"not confirmed. Settings: {config.URL_ENV}, {config.EMAIL_ENV} and {config.PASSWORD_ENV}, "
            f"from the environment, then from {config.CONFIG_FILE}. "
            f"{config.READ_ONLY_ENV}=1 disables every commit."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    add_window(sub.add_parser("bookings", help="presences in a date window (booked = accepted or pending)"))
    add_window(sub.add_parser("offer", help="slots of the open periods in a window: free or booked"))
    p = sub.add_parser("day", help="presences and canteen menu of one date")
    p.add_argument("date", type=parse_day)
    p = sub.add_parser("menu", help="canteen menu of one date, or the whole calendar without a date")
    p.add_argument("date", type=parse_day, nargs="?")
    p.add_argument("--refresh", action="store_true", help="download the menu again, ignore the 7-day cache")
    sub.add_parser("reservations", help="every reservation of the list, without details")
    sub.add_parser("extract", help="every reservation with its days, also saved as portail-familles-details-<date>.json in the current folder")

    for name, verb in (("book", "book free slots"), ("cancel", "cancel booked slots")):
        p = sub.add_parser(name, help=f"{verb}; dry run unless --commit")
        p.add_argument("--dates", type=parse_days, required=True, metavar="DATE[,DATE...]")
        p.add_argument("--items", type=parse_items, required=True, metavar="ITEM[,ITEM...]", help=f"one or more of: {', '.join(Item)}")
        p.add_argument("--commit", action="store_true", help="save on the portal (default: dry run, nothing saved)")
    return parser


def run(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    client = PortalClient()
    match args.command:
        case "bookings":
            return service.bookings(client, *(args.window or args.weeks)), 0
        case "offer":
            return service.offer(client, *(args.window or args.weeks)), 0
        case "day":
            return service.day_view(client, args.date), 0
        case "menu":
            return service.menu(client, args.date, refresh=args.refresh), 0
        case "reservations":
            return service.reservations(client), 0
        case "extract":
            data = service.extract(client)
            path = Path.cwd() / f"portail-familles-details-{data['extracted']}.json"
            path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            return {"saved": str(path), "total": data["total"]}, 0
        case "book" | "cancel":
            operation = service.book if args.command == "book" else service.cancel
            outcome = operation(client, args.dates, args.items, commit=args.commit)
            return outcome.as_json(), service.EXIT_CODES[outcome.status]
    raise AssertionError(f"unhandled command {args.command}")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result, code = run(args)
    except Exception as exc:  # Every failure must reach the agent as JSON with a non-zero exit code.
        result, code = {"error": str(exc), "type": type(exc).__name__}, 1
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return code


if __name__ == "__main__":
    sys.exit(main())
