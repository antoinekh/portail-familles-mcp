# AGENTS.md - portail-familles (read, book, cancel)

Agent tool for a family portal on `portail-familles.net` (childcare of a French town; built on the La Chapelle-des-Fougeretz portal). It reads and changes the school-day, Wednesday and holiday reservations of the child, and reads the canteen menu. Every check is done in code: an agent calls a tool, reads a fixed JSON status, and does not have to interpret portal pages. Wire details: `ARCHITECTURE.md`.

## Interfaces

Use the MCP server first. Use the CLI when no MCP client is available. Both call the same code (`service.py`).

- **MCP server** (stdio): `portail-familles-mcp` (from a clone: `uv run --directory <this folder> portail-familles-mcp`). Tools: `get_bookings`, `get_week_bookings`, `get_day`, `get_menu`, `get_offer`, `list_reservations`, `book`, `cancel`. The input schema lists the allowed items, so a wrong value fails before any portal call.
- **CLI**: `portail-familles <command>` (from a clone: `uv run portail-familles <command>`). Every command prints JSON on stdout. Run `portail-familles --help` and `portail-familles <command> --help`.

| Question | MCP tool | CLI |
|---|---|---|
| What is booked this week, next week | `get_week_bookings(first_week=0, last_week=1)` | `bookings --weeks 0:1` |
| What is booked between two dates | `get_bookings(start, end)` | `bookings --window 2026-11-02:2026-11-15` |
| Everything about one date (presences and menu) | `get_day(day)` | `day 2026-11-06` |
| Canteen menu | `get_menu(day)` (no day: whole calendar) | `menu 2026-11-06` |
| What can be booked, and what is free | `get_offer(start, end)` | `offer --window 2026-11-02:2026-11-06` |
| All reservations (no day details) | `list_reservations()` | `reservations` |
| Book | `book(days, items, commit=False)` | `book --dates 2026-11-06 --items garderie-soir [--commit]` |
| Cancel | `cancel(days, items, commit=False)` | `cancel --dates 2026-12-18 --items repas [--commit]` |
| Full snapshot to a file | none | `extract` (writes `portail-familles-details-<date>.json` in the current folder) |

## Fixed values

- **Items**: `repas`, `repas-panier`, `garderie-matin`, `garderie-soir`, `journee`, `matin`, `apres-midi`. An item the code does not know has `item: null` and keeps its portal `label`.
- **States**: `accepted`, `pending`, `refused`, `cancelled`, `cancel-pending`, `unknown`. `booked` is true only for `accepted` and `pending`. A cancelled presence stays in the output with `booked: false`; never count it as a booking.
- **Dates**: ISO `YYYY-MM-DD`. A week is Monday to Sunday. "Today" (the past-date limit, `--weeks`, CLI `today`) is the date in France (`Europe/Paris`), whatever the time zone of the machine. `deadline` is the last day to change or cancel a presence, when the portal shows one.
- **Places**: `accueil` is `PERISCOLAIRE` (school days: meal, evening care), `MERCREDIS` (Wednesdays), or `PETITES VACANCES` (holidays). A period label ending in `KIKIS` is the youngest group of the leisure center.

## Book and cancel

`book` and `cancel` are **dry runs by default**: the tool checks the request, sends it to the portal's validation step, and saves nothing. Add `commit=true` (CLI `--commit`) only when the user asked for that change.

What the code does, in order:

1. **Limits**: at most 10 dates per call, no date in the past, no date more than 180 days ahead. `repas-panier` (allergic children only) is never booked or cancelled by an agent. With `PORTAIL_FAMILLES_READ_ONLY=1`, every commit is rejected.
2. **Survey**: it reads the planning of every open period. Each date and item must exist in exactly one period. A slot counts as booked only when its presence is `accepted` or `pending`. For `book`, a booked slot is skipped, and a slot held by a presence that is not booked (`refused`, `cancelled`, `cancel-pending`) is `not-free`. For `cancel`, a slot that is not booked is skipped. A slot in the `unknown` state is `ambiguous`. If any request is `not-offered`, `not-free` or `ambiguous`, the whole call is rejected and nothing is sent.
3. **Staging**: for each period (book) or each owning reservation (cancel), it opens a fresh context, reads the slots again, and sends them to the validation step. The portal accepts any date at this step, so the code requires the portal recap to list exactly the requested dates and items.
4. **Commit** (only with `commit=true`): it saves, writes a line to `~/.local/state/portail-familles/mutations.jsonl` (`PORTAIL_FAMILLES_LOG_DIR` changes the folder), then logs in again and reads every requested slot back. If the commit answer is an error or cannot be read, the read-back still decides: the result is never "nothing saved" once a commit was sent.

`committed_reservations` holds the numbers the portal gave. A cancellation is also a new reservation on the portal (state "Réservation annulée"), so a cancel returns that new number, not the number of the booking it cancels. A school-day (`PERISCOLAIRE`) booking is accepted at once.

Result `status`:

| Status | Meaning | CLI exit code | Agent action |
|---|---|---|---|
| `dry-run-ok` | The portal accepted the request. Nothing was saved. | 0 | Ask the user to confirm, then call again with `commit=true`. |
| `nothing-to-do` | Every slot is already in the wanted state. | 0 | Tell the user. |
| `confirmed` | Saved, and read back from the portal. | 0 | Tell the user, with `committed_reservations`. |
| `rejected` | A limit, or a slot that is not offered, not free or ambiguous. Nothing was sent. | 2 | Read `message` and `requests[].result`. |
| `refused` | The portal or the recap check said no. Nothing was saved. | 2 | Tell the user the `message` (for example a passed deadline). |
| `unverified` | Saved, but the read-back does not match. | 3 | Tell the user to check the portal. Do not retry. |
| `partial` | Some groups were saved, then an error stopped the rest. | 3 | Tell the user what is in `committed_reservations`. Do not retry. |

`requests[].result` gives each date and item: `to-book`, `to-cancel`, `already-booked`, `not-booked`, `not-offered`, `not-free`, `ambiguous`. `requests[].state` gives the state of the presence that holds the slot.

Any other error (settings, network, unknown portal page) is a CLI exit code 1 with `{"error": ..., "type": ...}` on stdout, or an MCP tool error.

## Rules

- One user request, one call. Never retry a commit after `refused`, `unverified` or `partial`.
- A commit needs a clear user request for that change. A dry run needs no confirmation.
- Never touch invoices or documents.

## Setup

- Settings: `PORTAIL_FAMILLES_URL` (the town's portal, e.g. `https://<town>.portail-familles.net`), `PORTAIL_FAMILLES_EMAIL` and `PORTAIL_FAMILLES_PASSWORD`. Environment variables win; `~/.config/portail-familles/config.env` (`KEY=value` lines, `PORTAIL_FAMILLES_CONFIG` changes the path) fills the rest. Never print the credentials.
- Python 3.12 or later with `uv`. Tests: `uv run pytest`; lint: `uv run ruff check`. The tests never call the portal: recorded portal pages are in `tests/fixtures/`.
- Menu cache: `~/.cache/portail-familles/`. A cache younger than 7 days answers without a login, also for a weekend or holiday inside the menu (`menu: null`). A date outside every menu is asked again after 24 hours. `refresh=true` (CLI `--refresh`) downloads the menus again. A menu that cannot be downloaded is an error, never `published: false`.

## Code layout

All modules are in `src/portail_familles/`.

| File | Role |
|---|---|
| `config.py` | Settings (URL, credentials, read-only switch) and the config, cache and log paths |
| `model.py` | Typed data (`Item`, `State`, presences, plannings) and the label mapping |
| `portal.py` | Wire client and page parsers |
| `service.py` | Reads, `book`, `cancel`, limits, checks, mutation log |
| `menu.py` | Canteen menu PDF download and parser |
| `cli.py` | CLI (`portail-familles`) |
| `server.py` | MCP server (`portail-familles-mcp`) |
