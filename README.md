# portail-familles-mcp

MCP server et CLI pour les portails familles hébergés sur `portail-familles.net`, que les communes utilisent pour réserver la cantine, la garderie périscolaire, les mercredis et les vacances au centre de loisirs.

Un agent IA (ou vous, depuis un terminal) peut lire les réservations, lire le menu de la cantine, voir les places libres, puis réserver ou annuler. Toutes les vérifications sont faites dans le code : l'agent reçoit un statut JSON fixe et n'a jamais à interpréter une page du portail.

> [!WARNING]
> Cet outil n'est pas officiel. Il n'a aucun lien avec l'éditeur du portail ni avec une commune. Il rejoue les pages web du portail : une modification du portail peut le casser. Il a été écrit et testé sur le portail de La Chapelle-des-Fougeretz uniquement.

## Fonctions

| MCP tool | Commande CLI | Rôle |
|---|---|---|
| `get_week_bookings` | `bookings --weeks 0:1` | Présences de cette semaine, de la semaine suivante, etc. |
| `get_bookings` | `bookings --window 2026-11-02:2026-11-15` | Présences entre deux dates |
| `get_day` | `day 2026-11-06` | Présences et menu de la cantine pour une date |
| `get_menu` | `menu [2026-11-06]` | Menu de la cantine pour une date, ou tout le calendrier publié |
| `get_offer` | `offer --window 2026-11-02:2026-11-06` | Créneaux des périodes ouvertes : libres ou réservés |
| `list_reservations` | `reservations` | Toutes les réservations du compte, sans le détail des jours |
| `book` | `book --dates 2026-11-06 --items garderie-soir [--commit]` | Réserver des créneaux libres |
| `cancel` | `cancel --dates 2026-12-18 --items repas [--commit]` | Annuler des créneaux réservés |
| aucun | `extract` | Toutes les réservations avec leurs jours, enregistrées dans un fichier JSON |

Items : `repas`, `repas-panier`, `garderie-matin`, `garderie-soir`, `journee`, `matin`, `apres-midi`.

## Sécurité

- `book` et `cancel` sont des dry runs par défaut : le portail valide la demande et rien n'est enregistré. Une modification demande `commit=true` (CLI `--commit`).
- 10 dates au plus par appel, aucune date passée, aucune date à plus de 180 jours.
- L'outil ne réserve et n'annule jamais `repas-panier` (panier repas, pour les enfants allergiques).
- `PORTAIL_FAMILLES_READ_ONLY=1` refuse tout commit.
- Après un commit, l'outil se reconnecte et relit chaque créneau (read-back). Le résultat n'est `confirmed` que si le portail affiche la modification.
- Chaque commit est écrit dans un log local, `mutations.jsonl`.

## Configuration

| Variable | Obligatoire | Valeur |
|---|---|---|
| `PORTAIL_FAMILLES_URL` | oui | Le portail de votre commune, par exemple `https://lachapelledesfougeretz.portail-familles.net` |
| `PORTAIL_FAMILLES_EMAIL` | oui | E-mail de connexion du compte famille |
| `PORTAIL_FAMILLES_PASSWORD` | oui | Mot de passe du compte famille |
| `PORTAIL_FAMILLES_READ_ONLY` | non | `1` refuse tout commit |
| `PORTAIL_FAMILLES_LOG_DIR` | non | Dossier de `mutations.jsonl` (par défaut `~/.local/state/portail-familles`) |
| `PORTAIL_FAMILLES_CONFIG` | non | Fichier de configuration (par défaut `~/.config/portail-familles/config.env`) |

Les variables d'environnement sont prioritaires. Le fichier de configuration complète les valeurs manquantes, avec une ligne `CLE=valeur` par réglage :

```sh
mkdir -p ~/.config/portail-familles
cat > ~/.config/portail-familles/config.env <<'EOF'
PORTAIL_FAMILLES_URL=https://<commune>.portail-familles.net
PORTAIL_FAMILLES_EMAIL=vous@example.com
PORTAIL_FAMILLES_PASSWORD=a-changer
EOF
chmod 600 ~/.config/portail-familles/config.env
```

Le menu de la cantine est gardé en cache 7 jours dans `~/.cache/portail-familles/`. Une date hors de tout menu publié est redemandée au portail après 24 heures. Les variables `XDG_CONFIG_HOME`, `XDG_CACHE_HOME` et `XDG_STATE_HOME` déplacent ces dossiers.

## Utilisation depuis un MCP client

Il faut [uv](https://docs.astral.sh/uv/) et Python 3.12 ou plus récent.

Claude Code :

```sh
claude mcp add portail-familles -- uvx --from git+https://github.com/antoinekh/portail-familles-mcp portail-familles-mcp
```

Claude Desktop, ou tout client qui lit un bloc JSON `mcpServers` :

```json
{
  "mcpServers": {
    "portail-familles": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/antoinekh/portail-familles-mcp", "portail-familles-mcp"],
      "env": {
        "PORTAIL_FAMILLES_URL": "https://<commune>.portail-familles.net",
        "PORTAIL_FAMILLES_EMAIL": "vous@example.com",
        "PORTAIL_FAMILLES_PASSWORD": "a-changer"
      }
    }
  }
}
```

Mettez les identifiants soit dans le bloc `env`, soit dans le fichier de configuration, pas dans les deux.

## Utilisation en ligne de commande

```sh
uvx --from git+https://github.com/antoinekh/portail-familles-mcp portail-familles bookings --weeks 0:1
uvx --from git+https://github.com/antoinekh/portail-familles-mcp portail-familles book --dates 2026-11-06 --items garderie-soir
```

Chaque commande écrit du JSON sur stdout. Exit codes : `0` succès, `1` erreur (portail, réseau, configuration), `2` erreur d'usage ou demande rejetée ou refusée, `3` commit envoyé mais non confirmé par le read-back. Lancez `portail-familles --help` et `portail-familles <commande> --help` pour le détail.

## Autres communes

Le logiciel du portail est le même pour toutes les communes, mais chaque commune nomme ses propres périodes et prestations. Les items correspondent aux libellés de la commune testée (`REPAS ENFANT`, `GARDERIE SOIR`, `JOURNEE`, ...). Un créneau avec un autre libellé apparaît avec `item: null` et son `label` du portail, et les tools ne peuvent pas le réserver. Le parser du menu de la cantine lit la mise en page PDF de la commune testée. Les pull requests pour d'autres communes sont les bienvenues.

## Documentation

- [AGENTS.md](AGENTS.md) : comment un agent utilise les tools, les statuts et les règles (en anglais).
- [ARCHITECTURE.md](ARCHITECTURE.md) : le fonctionnement du portail au niveau HTTP, et les pièges déjà rencontrés (en anglais).

## Développement

```sh
uv sync
uv run pytest
uv run ruff check
```

Les tests n'appellent jamais le portail : ils tournent sur des pages enregistrées dans `tests/fixtures/` (noms remplacés, tokens de session retirés) et sur un portail simulé en mémoire.

## Licence

[MIT](LICENSE)
