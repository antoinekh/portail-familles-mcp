# portail-familles-mcp

MCP server and command-line tool for the family portals on `portail-familles.net`, which French towns use for school canteen, after-school care, Wednesday and holiday leisure-center bookings.

An AI agent (or you, from a terminal) can read what is booked, read the canteen menu, see what is still free, and book or cancel slots. Every check is done in code: the agent gets a fixed JSON status and never has to interpret a portal page.

> [!WARNING]
> This is an unofficial tool, not affiliated with the portal vendor or with any town. It replays the web pages of the portal, so a change of the portal can break it. It was built and tested on the La Chapelle-des-Fougeretz portal only.

## Features

| MCP tool | CLI command | What it does |
|---|---|---|
| `get_week_bookings` | `bookings --weeks 0:1` | Presences of this week, next week, etc. |
| `get_bookings` | `bookings --window 2026-11-02:2026-11-15` | Presences between two dates |
| `get_day` | `day 2026-11-06` | Presences and canteen menu of one date |
| `get_menu` | `menu [2026-11-06]` | Canteen menu of one date, or the whole published calendar |
| `get_offer` | `offer --window 2026-11-02:2026-11-06` | Slots of the open periods: free or booked |
| `list_reservations` | `reservations` | Every reservation of the account, without day details |
| `book` | `book --dates 2026-11-06 --items garderie-soir [--commit]` | Book free slots |
| `cancel` | `cancel --dates 2026-12-18 --items repas [--commit]` | Cancel booked slots |
| none | `extract` | Every reservation with its days, saved to a JSON file |

Items: `repas`, `repas-panier`, `garderie-matin`, `garderie-soir`, `journee`, `matin`, `apres-midi`.

## Safety

- `book` and `cancel` are dry runs by default: the portal validates the request and nothing is saved. A change needs `commit=true` (CLI `--commit`).
- At most 10 dates per call, no date in the past, no date more than 180 days ahead.
- `repas-panier` (basket meal, for allergic children) is never booked or cancelled by the tool.
- `PORTAIL_FAMILLES_READ_ONLY=1` rejects every commit.
- After a commit, the tool logs in again and reads every slot back. The result is `confirmed` only when the portal shows the change.
- Every commit is written to a local log, `mutations.jsonl`.

## Configuration

| Variable | Required | Value |
|---|---|---|
| `PORTAIL_FAMILLES_URL` | yes | Your town's portal, for example `https://lachapelledesfougeretz.portail-familles.net` |
| `PORTAIL_FAMILLES_EMAIL` | yes | Login e-mail of the family account |
| `PORTAIL_FAMILLES_PASSWORD` | yes | Password of the family account |
| `PORTAIL_FAMILLES_READ_ONLY` | no | `1` rejects every commit |
| `PORTAIL_FAMILLES_LOG_DIR` | no | Folder of `mutations.jsonl` (default `~/.local/state/portail-familles`) |
| `PORTAIL_FAMILLES_CONFIG` | no | Config file (default `~/.config/portail-familles/config.env`) |

Environment variables win. The config file fills the missing values, with one `KEY=value` per line:

```sh
mkdir -p ~/.config/portail-familles
cat > ~/.config/portail-familles/config.env <<'EOF'
PORTAIL_FAMILLES_URL=https://<town>.portail-familles.net
PORTAIL_FAMILLES_EMAIL=you@example.com
PORTAIL_FAMILLES_PASSWORD=change-me
EOF
chmod 600 ~/.config/portail-familles/config.env
```

The canteen menu is cached for 7 days in `~/.cache/portail-familles/`. The `XDG_CONFIG_HOME`, `XDG_CACHE_HOME` and `XDG_STATE_HOME` variables move these folders.

## Use it from an MCP client

It needs [uv](https://docs.astral.sh/uv/) and Python 3.12 or later.

Claude Code:

```sh
claude mcp add portail-familles -- uvx --from git+https://github.com/antoinekh/portail-familles-mcp portail-familles-mcp
```

Claude Desktop, or any client that reads an `mcpServers` JSON block:

```json
{
  "mcpServers": {
    "portail-familles": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/antoinekh/portail-familles-mcp", "portail-familles-mcp"],
      "env": {
        "PORTAIL_FAMILLES_URL": "https://<town>.portail-familles.net",
        "PORTAIL_FAMILLES_EMAIL": "you@example.com",
        "PORTAIL_FAMILLES_PASSWORD": "change-me"
      }
    }
  }
}
```

Put the credentials either in the `env` block or in the config file, not in both.

## Use it from the command line

```sh
uvx --from git+https://github.com/antoinekh/portail-familles-mcp portail-familles bookings --weeks 0:1
uvx --from git+https://github.com/antoinekh/portail-familles-mcp portail-familles book --dates 2026-11-06 --items garderie-soir
```

Every command prints JSON on stdout. Exit codes: `0` success, `1` error (portal, network, settings), `2` usage error or request rejected or refused, `3` committed but not confirmed by the read-back. Run `portail-familles --help` and `portail-familles <command> --help` for details.

## Other towns

The portal software is the same for every town, but each town names its own periods and services. The item names map the labels of the tested town (`REPAS ENFANT`, `GARDERIE SOIR`, `JOURNEE`, ...). A slot with another label is shown with `item: null` and its portal `label`, and the tools cannot book it. The canteen menu parser reads the PDF layout of the tested town. Pull requests for other towns are welcome.

## Documentation

- [AGENTS.md](AGENTS.md): how an agent uses the tools, the statuses, and the rules.
- [ARCHITECTURE.md](ARCHITECTURE.md): how the portal works on the wire, and the traps already met.

## Development

```sh
uv sync
uv run pytest
uv run ruff check
```

The tests never call the portal: they run on recorded pages in `tests/fixtures/` (names replaced, session tokens removed) and on an in-memory portal.

## License

[MIT](LICENSE)
