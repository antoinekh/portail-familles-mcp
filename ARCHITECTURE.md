# ARCHITECTURE.md - Portail Familles client, internals and wire specifics

Deep reference for AI agents. The easy usage lives in `AGENTS.md`. This document explains how the client (`portal.py`) works on the wire, why each call looks the way it does, the edit and create flows with exact request bodies (implemented by `book` and `cancel` in `service.py`), and the failures already met. The base URL is the town's portal, `PORTAIL_FAMILLES_URL` (`config.base_url()`); every example below comes from `https://lachapelledesfougeretz.portail-familles.net/`.

## The portal platform

- PC SOFT WebDev 11 (AWP). Pages are `text/html; charset=ISO-8859-1`; decode with `.content.decode("iso-8859-1")`, never `.text`. `User-Agent` is a Chrome-like string; nothing checks it beyond being present.
- Stateless sessions, zero cookies. The whole session lives INSIDE the form `ACTION` URL: `/WD110AWP/WD110Awp.exe/CTX_<id>-<n>-<token>/<Page>/SYNC_<sign>`. Every navigation and every AJAX call must target an action URL of that shape.
- Contexts expire after a few idle minutes; expired calls answer HTTP 200 with header `WebDevError: 54 ERR_BAD_CONTEXT_INVALID` and an HTML error body "Le contexte ... est inconnu". Restart the lifecycle with a fresh `GET /`.
- Two page actions matter: the INDEX action (from `GET /`, form is `INDEX`) and the authenticated action (from `GET <index-action>?LK_AFFICHE_PAGE`, titles "Mon compte famille", path contains `Page_Compte_Famille`). A reservation detail page carries a third: `/Fiche_Reservation_CLSH/SYNC_...`.
- Ripgrep-based search tools can fail on these ISO-8859-1 pages ("Invalid ripgrep match output"); convert a page dump with python or `iconv -f ISO-8859-1 -t UTF-8` before you search it.

## AJAX calling convention

Every AJAX call is a POST on the CURRENT page action URL with `Content-Type: application/x-www-form-urlencoded` and body:

```
WD_ACTION_=AJAXEXECUTE&EXECUTEPROC=<proc>&WD_CONTEXTE_[=&PA1=..&PA2=..]
```

- `WD_CONTEXTE_` is transmitted empty (the context is in the URL itself).
- The PA parameter list depends on the JS wrapper kind, exactly as `res/WDAJAX.js` builds it: `AJAXExecuteSynchrone(proc, alias, p1, p2, ...)` starts PA1 at argument index 2 (so `PISA_LOGIN` = `PA1=<email>`, `PA2=<password>`), while `AJAXExecuteAsynchrone(proc, callback, alias, p1, ...)` starts PA1 at index 3 (callback occupies the extra slot). A zero-parameter procedure such as `PISA_ENREGISTRER_RESA` must therefore be sent with NO PA field at all; sending an empty `PA1=` produces WebDev error 1003 ("on attendait 0 paramètres et on en a reçu 1").
- Empty PA values ARE transmitted (`PA1=` counts as a parameter), which is how the first login probes learned the parameter count.
- Answers are `<CODE><TAB><payload>` where the codes match the page's callback `PIN_RES_AJAX` switch: `ERREUR`, `INIT_PLANNING`, `VALIDE_PLANNING`, `RETOUR_CONFIRMATION_RESA`, `REINIT_RESA`, `CHOIX_PERIDOE`, `ACCES_PANIER`, `REINIT_PERIODES`. A missing TAB means a raw WebDev error page (parse it, decode the HTML entities).
- `requests` form encoding (percent-encoding) is equivalent to the page's JS `escape()` for all payloads used here (emails, passwords, presence lists with `;`, `/`).

## Read side (`portal.py`)

### login()
1. `GET /` -> extract the first `ACTION="..."` (the INDEX action).
2. POST on it: `EXECUTEPROC=PISA_LOGIN`, `PA1=<email>`, `PA2=<password>`; the body must start with `OK`.

3. `GET + "?LK_AFFICHE_PAGE"` -> "Mon compte famille"; store its form ACTION as `self.action`. Wrong parameter count answers error 1003; wrong/old context answers ERR_BAD_CONTEXT_INVALID.

Credentials come from `config.credentials()` (`PORTAIL_FAMILLES_EMAIL`, `PORTAIL_FAMILLES_PASSWORD`): environment variables win over the config file, and a missing value raises `ConfigError`. Never print their values.

### list_rows(page_size=100)
POST on the account action: `EXECUTEPROC=PG_GESTION_DATA_TABLE`, plus `NomTable=ResasCLSH`, `Action=FiltrageListe`, and the DataTable paging contract (`sEcho`, `iColumns=7`, `iDisplayStart`, `iDisplayLength`, `iSortingCols=1`, `iSortCol_0=1`, `sSortDir_0=desc`, empty search fields). A minimal field set is accepted by the server. The answer is plain JSON: `iTotalRecords`, `iTotalDisplayRecords`, `aaData` = rows of 7 cells `[id, n°, referent, "ETAB / ACCUEIL<br>PERIODE", "created hh:mm<br><small>du..au..</small>", etat span html, bouton html]`. The default sort is the reservation N° descending. The server honours the paging (verified 2026-12-07: rows 0-4 and 5-9 equal the first ten rows of one 200-row page; a 3-row page answers 3 rows and `iTotalRecords=33`), so `list_rows` asks for the next page from `iDisplayStart=<rows read>` until it holds `iTotalDisplayRecords` rows: one page used to cut the list silently, and each booking or cancellation adds a reservation. Other tables follow the same contract (`TableFactureEtReglement` for invoices; the restau and petite-enfance modules are not mapped yet).

### reservation(resa_id)
Form POST on the account action with `WD_BUTTON_CLICK_=LK_ACTION_ENFANT_ADHERENT`, `SA_ACTION=MODIFICATION_RESA_CLSH`, `SA_ID_RESA_CLSH_SELECTIONNEE=<id>` and the empty link fields (`PageLienMenu`, `FichierLienMenu`, `EtatLienMenu`, `SA_ID_*`). This is exactly the "loupe" button navigation; it changes the server page context to that reservation and answers the full detail page "Réservation n° XXXXXX - MARTIN Lou". Parsing markers, all learned the hard way:

- Header block: find `id='divContenuDetailResa'>` and stop before `</div><div id='divTabPresences'`. Inside: `Référent : <strong>...`, `réservation : <strong><n°>`, `( du <dd/mm/yyyy à hh:mm> )`, and the values `SERVICE ...`, `PETITES VACANCES`/`PERISCOLAIRE`... sit AFTER an `<img>` tag inside `detailChoix` items, so the captures must match `...<img[^>]*>([^<]+)`.
- `Etat de la réservation : <strong>...` is MISSING on mixed-state reservations (accepted + annulled presences coexist); absence must yield `états mixtes (non affiché)`, not a crash.
- Day table: find `divTabPresences`, then per `<tr class='presence...'>`: a `colDate` cell carries the `rowspan` date ("ven.  18/12/2026"), and each request is `<li idpresence='<n>' class='presence <State>'>REPAS ENFANT</li>`. The `<State>` class is the machine value (`Acceptee`, `EnAttente`, `Refusee`, `Annulee`, `AnnulationEnAttente`) that `model.state_of` maps; `<span class='libEtat'>` is only the French label, and a `presenceModifiable` tooltip gives "Modification ou annulation possible jusqu'au <dd/mm/yyyy>" (the `deadline`). The parser carries the last seen date across rows because the date cell spans several rows.
- `between()`-style helpers must return everything after `start` when the `end` marker is absent, otherwise the block silently collapses to an empty string (that bug produced the first "Référent not found").

### extract (`service.extract`)
Fetches the full 7-column list, then one detail per reservation with a 0.4 s pacing (an expired context buys one re-login per detail). The CLI `extract` saves the result as `portail-familles-details-<date>.json`. 29 reservations on 2026-10-26.

### bookings(start, end) (`service.bookings`)
Fast path for date-span questions (CLI `bookings --window/--weeks`, MCP `get_bookings`/`get_week_bookings`): one `list_rows` call, then each row's span from the `Du <dd/mm/yyyy> au <dd/mm/yyyy>` small tag of col 4 filters the list; rows whose span does not touch the window are dropped and kept otherwise (a row without a readable span is KEPT: one wasted detail call is cheaper than a lost booking). Survivors get `reservation` and only the in-window presences are returned, grouped by day; `booked` is true only for `accepted` and `pending` presences. The list span is the period's span, not per-day truth: a reservation may overlap the window yet hold no live presence on those dates (annulled days), so the per-day result comes from the details only. `--weeks` is pure date sugar on top (Monday..Sunday offsets from the current week, resolved to ISO `start`/`end` in the output, no extra calls).

## The edit flow (write/modify side), exact replay of the browser

`service.cancel` replays this flow (and `service.book` the create flow below); do not replay it by hand. It is a 5-call sequence in ONE session, posting to the action URLs of the page the browser would be on. Physical effect on the account: creation/cancellation of real presence requests.

1. **Detail navigation** (the client's `reservation` POST, above) so the server context binds to the reservation being modified. Capture the response page's own form ACTION (`/Fiche_Reservation_CLSH/...`); every following call of this flow goes there, NOT to the account action.
2. **Read the page variables**: `var gIdPeriode=<n>` (the period id, e.g. 558 for "GM REPAS et GARDERIE sept à déc 2026") and `var gModePage=unescape("Modification")`.
3. **Load the planning** as the "Modifier" button does: POST on the fiche action, `EXECUTEPROC=PIS_GET_PLANNING`, `PA1=<gIdPeriode>`; expect `INIT_PLANNING<TAB><planning html>` (~111 kB). That HTML is the whole model of what can be edited:
   - `gModeSaisieColonnePeriode = 'Rubriques'` for périscolaire periods; `gTabRubriquesJS` maps `rub_id -> {libelle, perimatin, matin, midi, apresmidi, perisoir}`. Rubrique ids are period-specific; period 558 had 36=REPAS ENFANT (midi), 24=GARDERIE SOIR (perisoir), 16=GARDERIE MATIN (perimatin), 81=REPAS PANIER, 74=PRESENCE ACTIVITE, 77=GOUTER (NE PAS UTILISER), 79/80=tardive/non inscrit.
   - Table rows: `tr mois='.. ' semaine='..' class='... ligneMasquee ...' date=<yyyymmdd> jour=<weekday> coderegroupement='' placesmidi='1' ...`; the `.celSaisie` cells hold one anchor per bookable rubrique with `plage='/midi/'` etc.
   - Cell state: `idportailpresence='0'`+`idpresence='0'` = FREE (no live booking), anchors with classes `presence Acceptee tooltip ui-state-active presenceDejaEnreg` and real ids = an EXISTING presence (with `etatorigine`, `libetatorigine`, and a title tooltip "Demande déjà existante"). Cancelled-with-replacement days come back FREE even though history rows keep the annulation note.
   - Some rows carry a time limit ("Modification ou annulation possible jusqu'au <date>"); late-facing edits can refuse.
4. **Stage the planning**: POST `EXECUTEPROC=PIS_VALIDE_PLANNING`, `PA1=<presence list>` on the fiche action. Answer `VALIDE_PLANNING<TAB><recap html>` containing `gReservationValidePourEnreg = 1` plus a human recap ("ven. 18/12/2026 - REPAS ENFANT - GARDERIE SOIR"). Any other code (especially `ERREUR` with a message) means stop and report; nothing was committed.
5. **Commit**: POST `EXECUTEPROC=PISA_ENREGISTRER_RESA` with NO `PA1` (zero-parameter procedure, see the calling convention above). Answer `RETOUR_CONFIRMATION_RESA<TAB><detail html>`; that detail block contains the RESULT of the edit and the phrase "Votre demande de réservation a bien été prise en compte." Save the payload, it contains the new reservation number.

### The presence wire list

Entries joined by `##;##`, with a trailing `##;##`; one entry = `idportailpresence;idpresence;etat;date;rub;listeact`:

- New booking: `0;0;nouvelle;20261218;36;/` (ids 0, etat `nouvelle`, date `yyyymmdd`, rub from `gTabRubriquesJS`, `listeact='/ '` when the rubrique has no sub-activities; sub-activities would be `/12/35/`).
- Cancel an existing presence: send its real ids with `etat=AnnulationEnAttente` and `listeact=listeactorigine` (both from the planning anchors).
- Modify an existing presence: real ids, `etat=Modifiee`, same `listeactorigine` rule.
- Unchanged existing presences are NOT sent at all; the client JS (`PINJS_GET_PRESENCES` in the detail page) only collects new, modified or cancel-pending ones.
- Real example that produced a committed edit on 2026-10-23: `0;0;nouvelle;20261218;36;/##;##0;0;nouvelle;20261218;24;/##;##`.

### Verify after commit (mandatory)

Fresh session (new `login()`): re-list; the reservation count grows by one (the replacement), the new highest N° is the result (e.g. 079340), and its detail must show the requested day with the expected labels and `acceptée` (périscolaire auto-accepts immediately) or `en attente`. Then report to the user. Note for history: reservation 079335 (same day, created/annulled by the user manually from the browser the same morning) coexists with 079340; annulated reservations are history, not errors.

## Create a new reservation (write side)

Same physics as the edit flow, but the server context binds a NEW reservation instead of an existing one: nothing gets annulled, the commit creates a standalone reservation. Steps 1 to 5 were probed live on 2026-10-23 WITHOUT committing; step 6 reuses the two calls proven by the committed edit above. Only run step 6 when the user asks for a booking.

1. **Child ids**: on the account action, AJAX `EXECUTEPROC=PISA_GET_REFERENTS_CLSH` with NO PA field (zero-parameter procedure, same rule as `PISA_ENREGISTRER_RESA`). Answer `INIT_REFERENT_CLSH<TAB><html>`: a `<style>` block, then `<ul class='ListeUsagersCLSH' id='ListeUsagersInscriptionCLSH' style='display:none;'>Aucun usager à inscrire</ul>` (inscription placeholder, skip it) and `<ul class='ListeUsagersCLSH' id='ListeUsagersResaCLSH' style='display:none;'><li class='enfant' action='CREATION_RESA_CLSH' idenfant='1234' idadherent='0' >MARTIN Lou</li></ul>`. Parse that second ul; take `action`, `idenfant`, `idadherent` verbatim (`idadherent=0` is the normal value for this family).
2. **Navigation**: form POST on the account action, same field shape as the detail navigation but with `SA_ACTION=CREATION_RESA_CLSH` (the li's `action`), `SA_ID_ENFANT_SELECTIONNE=<idenfant>`, `SA_ID_ADHERENT_SELECTIONNE=<idadherent>`, all other `SA_ID_*` and link fields empty. This is what the "Nouvelle réservation" dialog sends once the usager is picked. The child id is REQUIRED: with `SA_ID_ENFANT_SELECTIONNE=0` the server just re-renders "Mon compte famille". The answer is the fiche page "Création d'une réservation pour <enfant>": `var gModePage=unescape("Creation")`, `var gIdPeriode=0`, `var gEtape=0`, plus its own form ACTION (`/Fiche_Reservation_CLSH/...`) that every following call must target.
3. **Period tree**: the fiche page pre-renders `<ul id='accueilTreeview' class=' treeview'>` with one span per node: `<span id='P_<period>_<n>' class='periode ...' idEtablissement='4' idAccueil='11' idPeriode='558' ><img class='icon16'>GM REPAS et GARDERIE sept à déc 2026</span>` (the label is the text after the icon img). `E_<id>` spans carry the etablissement label, `A_<id>` the accueil label. Only periods open for booking are listed; on 2026-10-23 the tree was SERVICE ENFANCE JEUNESSE -> MERCREDIS -> 562 "MERCREDI 2026 sept à déc KIKIS" and PERISCOLAIRE -> 558 "GM REPAS et GARDERIE sept à déc 2026".
4. **Choose**: AJAX on the fiche action, `EXECUTEPROC=PIS_CHOIX_PERIODE`, `PA1=<idPeriode>`. Answer `CHOIX_PERIDOE<TAB><summary>` (etab / accueil / period / "du .. au .." / opening days). The browser's "Continuer" button adds nothing on the wire.
5. **Planning**: AJAX on the fiche action, `EXECUTEPROC=PIS_GET_PLANNING`, `PA1=<idPeriode>`. Answer `INIT_PLANNING<TAB><planning html>`, the same model as the edit flow (same `gTabRubriquesJS` for a given period, same cell anchors). Rows cover the remaining open days of the period (verified 02/11/2026 -> 18/12/2026 for period 558 on 2026-10-23). One difference from the modification planning: it shows the child's LIVE presences across ALL their reservations, whatever reservation owns them, with the origin in the tooltip ("Réservation n° XXXX"). Example: 18/12/2026 carried anchors owned by the fresh n° 079340 while the 77907 planning showed that day as free (77907's own 18/12 rows were annulled). Bookable cells remain the ones with `idportailpresence='0'` and `idpresence='0'`.
6. **Validate + commit**: exactly edit-flow steps 4 and 5: `PIS_VALIDE_PLANNING` with the presence list built from the free cells (new entries are `0;0;nouvelle;<yyyymmdd>;<rub>;/`), then `PISA_ENREGISTRER_RESA` with NO PA field. Expect `VALIDE_PLANNING` then `RETOUR_CONFIRMATION_RESA`. The result is a standalone reservation, verified with the mandatory re-list and detail from a fresh session (the new highest N°).

## Verified facts (2026-10-26)

- `PIS_VALIDE_PLANNING` saves nothing: after a staging without `PISA_ENREGISTRER_RESA`, the reservation count and the staged cell were unchanged. This is what the `book`/`cancel` dry run relies on.
- The validation step accepts a date that is not in the period (a Saturday staged in period 558 answered `VALIDE_PLANNING` with `gReservationValidePourEnreg = 1`). The code therefore checks every slot against the planning itself, and requires the recap lines (`<td class='colDate'>` + `<span class='librubrique'>`) to equal the requested dates and labels.
- A cancellation recap has the same table, with `<li class='presence AnnulationEnAttente'>` and a `libAnnulation` note.
- The creation planning and the modification planning of a reservation return the same cells: both show every live presence of the child, whatever reservation owns it, and the tooltip names the owner (`Réservation n°<strong>77907</strong>`). The owner number without leading zeros is the reservation id.
- Planning cell attributes before the double-quoted `title` hold everything needed: `idportailpresence`, `idpresence`, `listeact`, `listeactorigine`, `date`, `rub`, `etatorigine`. The header `<th class='rubrique' rub='..' lib='..'>` breaks on apostrophes in `lib`; read the label from the `<span title='..'>` inside it (`&apos;` escaped).
- On 2026-10-26 the open periods were 562 "MERCREDI 2026 sept à déc KIKIS" (`JOURNEE` 23, `REPAS ENFANT` 36, `MATIN` 55, `APRES MIDI` 19, `REPAS PANIER` 81) and 558 "GM REPAS et GARDERIE sept à déc 2026" (`REPAS ENFANT` 36, `REPAS PANIER` 81, `GARDERIE SOIR` 24). Rubrique ids are per period: the code maps items by label, never by id.
- A real booking then its cancellation ran through `service` on 2026-10-26 (GARDERIE SOIR on 06/11/2026, both `confirmed` by the read-back). The commit answer is `RETOUR_CONFIRMATION_RESA<TAB>` + a detail block: `N° de la réservation : <strong>079357</strong>`, the presence as `<li class='presence Acceptee'>`, and "... prise en compte. Merci." (fixtures `commit-book.txt`, `commit-cancel.txt`).
- A périscolaire booking is `acceptée` at once. A cancellation is also a NEW reservation (079358, state "Réservation annulée", presence `Annulee`), and the cancelled presence of the booking reservation turns `annulée`: each action adds one reservation to the list (29 -> 31).
- After a commit request has left, the code never reports "nothing saved": an error or an answer it does not understand goes to the read-back, which decides between `confirmed` and `unverified`.

## Failure inventory (already met, do not rediscover)

- `WebDevError: 54 ERR_BAD_CONTEXT_INVALID`: stale context; relogin. Happens after minutes of idle or after reusing another page's action.
- WebDev error 1003 "on attendait N paramètres": wrong PA count; re-derive from the JS convention (synchrone vs asynchrone, zero-param).
- Missing TAB in an AJAX answer: the payload is a WebDev error page; decode, read, stop.
- ISO-8859-1: convert page dumps with python or iconv before a ripgrep search.
- Mixed-state detail pages have no global "Etat de la réservation" line.
- `detailChoix` values sit after `<img>`; `between()` without an end marker must return the tail, not empty.
- Do not run two extract sessions concurrently against the same context by mistake: contexts are per session/login here, so parallel runs are possible but pointless; keep one session per flow.

## Canteen menu (mapped, `menu.py`)

The menus are **not** behind the restauration module: the account page carries plain permalinks in a MENUS block, each labelled with the range it covers:

```
<a href='https://.../PORTAIL_FAMILLES_WEB/FR/Permalien.awp?DOMAINE=LA_CHAPELLE_DES_FOUGERETZ&refpl=<id>'>
  Menus du 2 novembre au 31 décembre</a>
```

- `GET` on the permalink answers the PDF itself (`application/pdf`, no login needed: an anonymous `requests.get` works). So the links come from the account page of the tool call's last login (`PortalClient.account_page()`): `get_day` reads the bookings and the menu with one login. The write path keeps its extra logins on purpose: a fresh context for each staged group, and a fresh session for the read-back. The label is the only place the covered range is written; the PDF carries no year at all.
- Old publications can stay listed for a while, newest last (on 2026-10-23: "menus mardi 1er septembre au vendredi 30 octobre" then "menus du 2 novembre au 31 décembre"; on 2026-12-07 only "Menus du 2 novembre au 31 décembre" then "Menus vendredi 18 décembre"). A date is resolved by trying the links newest first and keeping the first menu whose date range covers it.
- Layout: one page per week, five weekday columns, rows entrée / plat / garniture / laitage / dessert. `VÉGÉTARIEN` and `FÉRIÉ` are markers inside a column, not dishes.
- Parsing must use word coordinates (`pdfplumber.extract_words`), never `pdftotext -layout`: a single empty cell (Friday 6 Nov 2026 has no entrée) shifts every following column of the text dump and silently attributes a dish to the wrong day.
- Column anchors are the `Lundi..Vendredi` header centres; rows are grouped by vertical gap (14 pt) and snapped to five bands learned across every page of the document, so a page with a missing row does not shift the roles.
- Traps met: `1er` has a lower baseline than its month word (superscript), so pairing adjacent words from a global sort drops 1 December; pair by proximity instead (same row ±6 pt, month word within 25 pt to the right). The last page can hold only four weekdays, and its `FÉRIÉ` marker (1 January, outside the menu) then sits beyond the last header: any date or flag more than 70 pt from a column centre must be dropped.
- Cache: `~/.cache/portail-familles/menu_cantine_<first>_<last>.json` (days + source + `fetched`) next to the PDF. Fresh (< 7 days) cache answers without a login for every date between its first and last day: a weekend or a holiday inside that range has no meal. A date outside every menu goes in `misses.json` and is asked again after 24 hours, so a new publication is still found. Files are written to a temporary name then renamed, and the PDF is parsed from memory: the MCP SDK runs tool calls in threads, and a shared temporary file once gave a school day without a menu.
- A publication can be a one-day document without the weekly grid (2026-12-07: "Menus vendredi 18 décembre", the end-of-year meal chosen by the children; the grid only says "Repas de fin d'année"). It parses to nothing (`NotAWeeklyMenu`) and is skipped. A download failure is different: the date may be in that PDF, so `get_menu` raises instead of answering "no menu".

## Not mapped yet

- Restauration and petite-enfance booking modules (`BLOC_P_05_RESTAURATION`, `boutonNouvelleResasREST`, `PISA_GET_ENFANTS_ADHERENTS`...), invoices (`TableFactureEtReglement`, PDF via `telechargerFacturePDF`), GED documents/signatures. Same `PG_GESTION_DATA_TABLE` contract when needed.
- Tests (`uv run pytest`) run on recorded pages in `tests/fixtures/` (names replaced, session tokens removed) and on an in-memory portal (`tests/fakes.py`); they never call the portal.
