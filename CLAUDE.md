# Akamai docs MCP

Questions about Akamai products (Guardicore Segmentation etc.): use the
`akamai-docs` MCP tools first (`search_docs`, then `get_page`), and cite the
page URL.

## Versioning rules (Guardicore Segmentation)

- Docs are versioned (v50–v54, plus CloudApp release notes). Always use the
  LATEST version. `search_docs` already searches latest first and only falls
  back to older versions when nothing matches.
- FORMAT: the first line of every answer is ONLY the tool's `version_banner`,
  verbatim and short, e.g. `v54 12/11/26` (version, then the date it was last synced). No sentence around it. Start the
  actual answer on the next line.
- If the answer came from an older version the banner carries a ⚠️ (e.g.
  `⚠️ v53 12/10/26 (older; not found in v54)`). Keep it exactly; do not
  expand it into a long sentence.
- If the answer uses pages from more than one version, give one banner line per
  version and say which part comes from which.
- If a user asks about a specific version, pass `version`. If versions differ
  on the same topic, say so instead of blending them.
- Cite the page URL for every claim.

## Operations

If the index is empty or stale, tell the user to run `./run_all.sh` (all
versions) or `uv run python sync.py --project segmentation-v54`; re-run
`uv run python login.py` if the session expired. `index_status` shows pages
per version, each version's last sync date, and any failed sync (e.g. expired login).
A weekly sync of all versions runs automatically (`weekly_sync.sh`, installed with
`./install_schedule.sh`); if `index_status` shows a `warnings` entry, tell the user.

Never read, print or ask for `.session/`, `.env` or `.edgerc`. The user logs
in and approves MFA manually; do not automate credentials.
