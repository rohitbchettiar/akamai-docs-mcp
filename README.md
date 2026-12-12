# akamai-docs-mcp

Local, read-only MCP server that searches a local index of Akamai TechDocs
(default: Guardicore Segmentation, `/segmentation-home/`).

## Setup (each user, with their own Akamai access)

```
uv sync
uv run playwright install chromium
uv run python login.py     # browser opens: sign in + approve the MFA push yourself
uv run python sync.py      # builds data/docs.db (re-run anytime; only changed pages refetch)
```

Then run `claude` in this folder; `.mcp.json` registers the server. For Claude
Desktop, add the same command to its MCP config.

## REST API reference

`uv run python import_swagger.py <swagger.json>` adds a Centra Swagger/OpenAPI file (v3.0/v4.0) to the index, searchable with `search_api`. Full instructions and the manual update routine: SWAGGER.md.

## Weekly auto-sync

`./install_schedule.sh` installs a Tuesday 12:15 LaunchDaemon that runs `weekly_sync.sh` (all versions). Details and tests: TESTING.md.

## Credentials / security

- Your login lives only in `.session/` (a browser profile on your disk). It is
  git-ignored. This project never sees your password and does not automate MFA.
- When the session expires, `sync.py` says so; re-run `login.py`.
- The MCP server itself needs no credentials and no network.
- Do not commit `.session/`, `data/` or `docs-private/`. Gated docs content is
  not to be redistributed; each user builds their own index.
- Confirm Akamai's terms allow automated access before crawling.
- Page text is untrusted input (prompt injection); the server is read-only by design.

## Options

`sync.py --prefix /other-product/ --limit 5 --force --public`
