"""MCP server (stdio) exposing the portail-familles operations as typed tools."""
from __future__ import annotations

from datetime import date
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from portail_familles import service
from portail_familles.model import Item
from portail_familles.portal import PortalClient

server = MCPServer(
    name="portail-familles",
    instructions=(
        "School, canteen and leisure-center reservations of the child on a portail-familles.net site. "
        "Dates are ISO (YYYY-MM-DD); a week is Monday to Sunday. A slot is booked only when its state is "
        "accepted or pending. book and cancel are dry runs unless commit is true: run the dry run first, "
        "and commit only when the user asked for that change. A result with status 'confirmed' was read "
        "back from the portal; 'unverified' or 'partial' must be reported to the user."
    ),
)

READ = ToolAnnotations(readOnlyHint=True, openWorldHint=True)


@server.tool(annotations=READ)
def get_bookings(start: date, end: date) -> dict[str, Any]:
    """Presences between start and end (both included), grouped by day, with state and deadline."""
    return service.bookings(PortalClient(), start, end)


@server.tool(annotations=READ)
def get_week_bookings(first_week: int = 0, last_week: int | None = None) -> dict[str, Any]:
    """Presences from the Monday of first_week to the Sunday of last_week; 0 is this week, 1 next week, -1 last week."""
    return service.bookings(PortalClient(), *service.week_window(first_week, last_week))


@server.tool(annotations=READ)
def get_day(day: date) -> dict[str, Any]:
    """Presences and canteen menu of one date."""
    return service.day_view(PortalClient(), day)


@server.tool(annotations=READ)
def get_menu(day: date | None = None, refresh: bool = False) -> dict[str, Any]:
    """Canteen menu of one date, or the whole published calendar when day is omitted."""
    return service.menu(PortalClient(), day, refresh=refresh)


@server.tool(annotations=READ)
def get_offer(start: date, end: date) -> dict[str, Any]:
    """Slots of the open periods between start and end: item, free or booked, and whether an agent may book it."""
    return service.offer(PortalClient(), start, end)


@server.tool(annotations=READ)
def list_reservations() -> dict[str, Any]:
    """Every reservation of the account (number, period, span, state), newest first, without day details."""
    return service.reservations(PortalClient())


@server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True))
def book(days: list[date], items: list[Item], commit: bool = False) -> dict[str, Any]:
    """Book items on days. Dry run unless commit is true. Already booked slots are skipped (idempotent).

    Status: dry-run-ok, nothing-to-do, confirmed (read back), rejected (limits, or a slot not offered,
    not free or ambiguous: nothing sent), refused (portal said no, nothing saved), unverified or partial (report to the user).
    """
    return service.book(PortalClient(), days, items, commit=commit).as_json()


@server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=True))
def cancel(days: list[date], items: list[Item], commit: bool = False) -> dict[str, Any]:
    """Cancel booked items on days. Dry run unless commit is true. Slots that are not booked are skipped.

    Same statuses as book. A cancellation can be refused after the deadline shown by get_bookings.
    """
    return service.cancel(PortalClient(), days, items, commit=commit).as_json()


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
