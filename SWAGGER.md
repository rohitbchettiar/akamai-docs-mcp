# REST API reference (Swagger / OpenAPI import)

The MCP server can answer REST API questions (endpoints, parameters, request and
response bodies, authentication, pagination) from the Guardicore Centra Swagger
files. They are imported by hand: the weekly sync does **not** touch them.

## What you get

- One searchable page per endpoint (method + path + parameters + request/response fields),
  plus one overview page per version (authentication, refresh tokens, pagination).
- Tool: `search_api` (then `get_page` on a result url for full details).
- Banner: `API v4.0 12/11/26` (API version, then the date of the last import).
  API v4.0 is searched first; API v3.0 is only a fallback and carries a warning:
  `⚠️ API v3.0 12/11/26 (older; not found in API v4.0)`.
- v3.0 and v4.0 differ (for example pagination uses `offset`/`limit` in v3.0 and
  `start_at`/`max_results` in v4.0), so answers never blend them.
- The API version is not the product version (v50-v54).

## Where the files come from

Download the OpenAPI/Swagger JSON for each API version from wherever you normally
get it (for example the API documentation page of your Guardicore Management
server). You need one JSON file per version, e.g. `swagger.json` for v4.0 and
`swagger (1).json` for v3.0. Check the version inside: v4.0 paths start with
`/api/v4.0/...`, v3.0 files use `/api/v3.0` as the server path.

## First-time import

Run these from the project folder (`akamai-docs-mcp`):

```
# 1. Parse only, change nothing. Check the endpoint count looks right.
uv run python import_swagger.py ~/Downloads/swagger.json --dry-run

# 2. Import. The version (4.0) is detected from the paths.
uv run python import_swagger.py ~/Downloads/swagger.json

# 3. Same for the older API. Quote file names that contain spaces or brackets.
uv run python import_swagger.py "$HOME/Downloads/swagger (1).json"
```

Expected output: `API v4.0: 246 operations + overview` / `Imported 247 pages`
(numbers grow as the API grows). If the version cannot be detected, add
`--version 4.0` (or `3.0`).

Then reconnect the MCP server so it is sure to see the new data:
Claude Code: `/mcp` and reconnect. Claude Desktop: quit with Cmd+Q and reopen.

## Updating manually (when the API changes)

Do this whenever a new release note mentions API changes, or about once a quarter:

1. Download the new Swagger JSON for the version that changed (usually v4.0).
2. Dry run: `uv run python import_swagger.py <new file> --dry-run`.
   Check the operation count is the same or higher than before. A big drop means a bad
   or partial download: do not import it.
3. Import: `uv run python import_swagger.py <new file>`.
   - The pages of that version are replaced, and endpoints that no longer exist are
     removed (the output says how many were removed).
   - Importing v4.0 never touches v3.0, and the other way round.
4. Reconnect the MCP server (see above).
5. Check: ask "call index_status". Under `rest_api_reference` the version should show
   today's date and the new page count.
6. Optional spot check: ask about an endpoint you know was added or changed.

To undo a bad import, import the previous file again (keep old downloads, e.g. in
`~/Downloads/swagger-archive/`, named with the date).

## What the importer strips (safety)

The Swagger files can contain a customer tenant URL (`https://customer-....saas.guardicore.com`)
and example JWT tokens in the intro text. The importer never stores the server host
and replaces anything that looks like a JWT with `<example-jwt-token>`.
The file itself is only read as data; nothing in it is executed.

- **Never commit or upload the Swagger files to GitHub.** `.gitignore` already blocks
  `swagger*.json` and `openapi*.json`.
- Do not paste real tokens or tenant URLs into chat.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `Not an OpenAPI/Swagger file` | The download is HTML or an error page. Re-download the raw JSON. |
| `Could not detect the API version` | Add `--version 4.0` (or `3.0`). |
| `No such file` | Quote the path if it has spaces or brackets: `"$HOME/Downloads/swagger (1).json"`. |
| `ModuleNotFoundError: No module named 'db'` | Run it from the project folder without `python -I`. |
| `search_api` says "No API reference imported" | Run the import. |
| Old data still showing in Claude | Reconnect the MCP server (`/mcp`, or quit and reopen Claude Desktop). |
| An endpoint is missing | Search by its path words, e.g. `visibility policy rules`; titles are `METHOD /path - summary`. If it is truly absent, the endpoint is not in that Swagger file. |

## Limits

- Updates are manual; the index has no record of what changed between two imports.
- Only the Swagger content is indexed: no examples beyond what the file contains, and
  nested request/response fields are shown to a depth of 3 (long lists are truncated).
- Not yet wired into the Slack bot.
