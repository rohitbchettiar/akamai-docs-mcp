# Testing and operating akamai-docs-mcp

Reference for setting up, refreshing and testing the local Guardicore
Segmentation docs index and its MCP server.

## What this is

- `login.py` – you sign in to Akamai (SSO + MFA push) in a real browser; cookies are saved to `.session/state.json` (git-ignored).
- `sync.py` – crawls a techdocs project into `data/docs.db` (SQLite FTS). Gated projects are discovered from the sidebar HTML; release notes (`/changelog`) are paginated and walked page by page.
- `server.py` – read-only MCP server (`search_docs`, `get_page`, `index_status`). No network, no credentials.
- Indexed: Guardicore Segmentation v50–v54, CloudApp release notes, home (lifecycle policy). About 1,390 pages.
- The v36–49 docs are PDFs and are NOT indexed.

## Setup (each user, with their own Akamai access)

```
uv sync
uv run playwright install chromium
uv run python login.py     # sign in + approve the push; wait for "Logged in. Session saved..."
./run_all.sh               # all versions (~1 hour)
```

If `login.py` prints "Timed out", the login did not complete; run it again.
If your account lacks access to the docs, no script change will fix it.

## Refreshing the index

| Goal | Command |
|---|---|
| Everything | `./run_all.sh` |
| Latest version only | `uv run python sync.py --project segmentation-v54` |
| Release notes only (all versions, never deletes) | `./run_changelogs.sh` |
| Trial run | `uv run python sync.py --limit 10` |
| Session expired ("Re-run login.py") | `uv run python login.py` then re-run the sync |

Unchanged pages are skipped by their `updatedAt` date. Pruning of pages removed
upstream only happens after a complete, failure-free crawl, and never after a
partial run (`--seed`, `--no-follow`, `--limit`).

## Weekly automatic sync

`weekly_sync.sh` re-syncs every project (v54 down to v50, CloudApp, home) and also
adds a newer `segmentation-vN` automatically if one appears. `install_schedule.sh`
installs it as a macOS LaunchDaemon: **Tuesdays 12:15 (noon), works while logged out.**

Requirements (the laptop is always on and logged out, so these are the only ones):
- Powered on and not asleep at Tuesday 12:15. A closed lid on battery sleeps even if
  "always on"; keep it on power. The job holds off idle sleep once it starts (~1 hour).
- Network access to techdocs.akamai.com (VPN too, if that is what reaches it).
- The saved Akamai login (`.session/`) must still be valid. Login needs a browser and
  an MFA push, so it can never happen unattended. When it expires the run stops
  cleanly, `index_status` shows a warning, and dates in the banners stop advancing.
  Fix: run `uv run python login.py` when you are next at the laptop.
- If FileVault is on, someone must log in once after every reboot (the disk stays
  locked until then, so nothing can run).

Install once: `./install_schedule.sh` (asks for your password via sudo). Remove: `./install_schedule.sh --uninstall`.

Logs: `logs/weekly-YYYY-MM-DD.log`. Last good sync per version: `index_status` -> `last_synced_per_version`.
Before each run `data/docs.db` is copied to `data/docs.db.bak`.

Tests, in order:
1. `./weekly_sync.sh --dry-run`, then `cat logs/weekly-*.log`: lists the 7 projects, changes nothing.
2. Banner: `uv run python -c "import server; print(server.search_docs('linux agent',1)['version_banner'])"` prints `v54 <mm/dd/yy>`.
3. One real project: `./weekly_sync.sh --projects segmentation-home --no-probe` (about a minute), then `tail logs/weekly-*.log`; it should end with "ok=1 failed=none" and the home date in `index_status` becomes today.
4. Full run through the scheduler: `./install_schedule.sh`, then `sudo launchctl kickstart system/com.local.akamai-docs-sync`; follow with `tail -f logs/weekly-$(date +%Y-%m-%d).log` (~1 hour). Afterwards every version in `last_synced_per_version` shows today.
5. Expiry path (optional): rename `.session/state.json` away, run step 3, expect "SESSION EXPIRED" in the log, exit 2 and a `warnings` entry in `index_status`; rename it back.
6. Restart the MCP server (`/mcp` -> reconnect) so Claude Code picks up the new banner format.

## If a sync fails: force a re-run

Find out why first: `tail -30 logs/weekly-*.log` or call `index_status` (look for `warnings`).

| Situation | Fix |
|---|---|
| "SESSION EXPIRED" / `login_required` | `uv run python login.py` (approve the MFA push), then `./weekly_sync.sh` |
| Network blip / one project failed | `./weekly_sync.sh --projects segmentation-v54 --no-probe` (any project slug; or no flags for everything) |
| Run it through the scheduler now | `sudo launchctl kickstart -k system/com.local.akamai-docs-sync` (`-k` restarts it if it is already running) |
| Pages look stale/wrong even though sync "succeeds" | add `--force` to re-store every page: `./weekly_sync.sh --force` |
| Index damaged after a bad run | stop Claude/the MCP server, then `cp data/docs.db.bak data/docs.db; rm -f data/docs.db-wal data/docs.db-shm` |

Skipped runs never need cleanup: the lock frees itself, and the next run picks up where the data stands.

## REST API reference (Swagger import)

`import_swagger.py` loads a Centra Swagger/OpenAPI file: one searchable page per endpoint
plus an overview page, served by `search_api` (banner `API v4.0 <mm/dd/yy>`; v3.0 only as
a ⚠️ fallback). Customer tenant hostnames and example JWTs in the file are stripped.

```
uv run python import_swagger.py ~/Downloads/swagger.json --dry-run   # parse only
uv run python import_swagger.py ~/Downloads/swagger.json             # v4.0 (auto-detected)
uv run python import_swagger.py "~/Downloads/swagger (1).json"       # v3.0
```
Re-importing replaces that version's pages. Reconnect the MCP server afterwards (`/mcp`, or
quit/reopen Claude Desktop). Test: ask "which endpoint lists labels and what parameters does it take?"
(expect `API v4.0 <date>`, `GET /api/v4.0/labels`), then "in API v3.0, how is pagination done?".
Full instructions and the manual update routine: SWAGGER.md. Never commit the swagger files (they can contain a customer tenant URL); the importer is not part of the weekly sync.

## Test 1: terminal check (no Claude)

```
cd /path/to/akamai-docs-mcp
export PATH="$HOME/.local/bin:$PATH"
uv run python -c "import server; print(server.index_status())"
uv run python -c "import server; r=server.search_docs('linux agent installation',3); print(r['version_banner']); [print(x['title'],x['url']) for x in r['results']]"
```

Expect ~1,390 pages across v50–v54, CloudApp and home; latest = v54; banner
`v54 <mm/dd/yy>` (version, then the date it was last synced).

## Test 2: connect in Claude Code

```
cd /path/to/akamai-docs-mcp
claude
```

On first run Claude Code asks whether to trust the project's MCP server
(from `.mcp.json`). Choose **"Use this MCP server"** (the first option).
"Use this and all future MCP servers in this project" also trusts any server
added to `.mcp.json` later (e.g. by `git pull`), so it is the riskier choice.
"Continue without MCP servers" skips the server and the test will not work.

Then run `/mcp`: `akamai-docs` should be connected with 3 tools. If it fails,
make sure `uv` is on the PATH of the shell you launched `claude` from
(`~/.local/bin`) and check the error text.

## Test 3: questions and expected behavior

| Ask | Expected |
|---|---|
| "Call index_status." | Pages per version; latest = v54. |
| "How do I install the Guardicore agent on Linux?" | States **v54 <date>** on the first line, cites `segmentation-v54` URLs, no mixing of versions. |
| "What's in the latest release notes?" | v54.x release notes, version stated. |
| "In v52, how do I install the Linux agent?" | Searches only v52, says it is not the latest. |
| A feature that only existed in v50–v52 | Highlighted warning that it is not in v54 and came from an older version. |
| "How do I configure the Guardicore flux capacitor?" | "No match in any indexed version"; nothing invented. |

Pass criteria:
- Every answer names a version, including in the cited URLs.
- Older-version answers carry a clear warning.
- v50–v53 content is never presented as applying to v54.
- Cited URLs open when you are logged in to Akamai.

Report back: answers with no version, searches that miss something you know is
documented (give the question and the page URL), or garbled/truncated content.

## Version behavior

- `search_docs` searches the latest indexed version first and only falls back to older versions when it has NO results. Every result carries `version` and `version_banner`.
- Pass `version` (e.g. `"53"`) to search one version only.
- Limitation: a loosely related v54 hit prevents fallback. If a v54 answer looks incomplete, ask for a specific older version.
- Only `segmentation-*` projects are searchable.

## Known gaps

- No independent page list exists for gated projects, so completeness cannot be proven; for v54 the sidebar matched the index exactly, older versions were not re-compared.
- Per-version crawl failures (all 404): v54 22, v53 22, v52 16, v51 10, v50 9, plus 1 release-notes page in v51. Some are old slugs that redirect to renamed pages (the crawler does not follow redirects yet); some are dead links.
- Sections other than `docs` and `changelog` (`reference`, `recipes`) were not seen.
- 5 public `api-definitions` test pages remain in the DB but are not searchable.

## Security notes

- `.session/` (cookies), `data/` (scraped content) and `docs-private/` are git-ignored. Never commit them, and never paste cookies/tokens into chat or logs.
- Gated docs are not to be redistributed; each user builds their own index with their own login.
- Confirm Akamai's terms allow automated access.
- Doc text is untrusted input (prompt injection); the server is read-only by design.
