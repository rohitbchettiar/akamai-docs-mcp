"""Read-only MCP server over the local Akamai docs index.

No network access and no credentials: it only queries data/docs.db.

Versioning: Guardicore Segmentation docs live in one techdocs project per
version (segmentation-v54, -v53, ...). Searches go to the latest indexed
version first and fall back to older versions only when nothing matches.
Every result carries its version so answers can state where they came from.
"""
import re

from mcp.server.mcpserver import MCPServer

import db

mcp = MCPServer(
    "akamai-docs",
    instructions=(
        "Guardicore Segmentation docs are versioned. Put the tool's version_banner "
        "verbatim on the first line of every answer (e.g. 'v54 12/11/26': version, then the date "
        "the docs were last synced), then start the answer on the next line. Keep the ⚠️ banner "
        "when an older version was used."
    ),
)

SEG = re.compile(r"^https://techdocs\.akamai\.com/(segmentation[\w-]*)/")
NUMERIC = re.compile(r"^segmentation-v(\d+)$")
OTHER_LABELS = {
    "segmentation-cloudapp": "CloudApp (cloud release notes)",
    "segmentation-home": "Guardicore Segmentation home (version support / lifecycle)",
}


def _project(url: str) -> str | None:
    m = re.match(r"^https://techdocs\.akamai\.com/([\w-]+)/", url)
    return m.group(1) if m else None


def _label(project: str | None) -> str:
    if not project:
        return "unknown"
    m = NUMERIC.match(project)
    if m:
        return f"Guardicore Segmentation v{m.group(1)}"
    return OTHER_LABELS.get(project, project)


def _short(project: str | None) -> str:
    """Short version label for banners: 'v54' (non-numeric projects keep their descriptive label)."""
    m = NUMERIC.match(project or "")
    return f"v{m.group(1)}" if m else _label(project)


def _stamp(conn, project: str | None) -> str:
    """'v54 12/11/26': short version plus the date that version was last synced (mm/dd/yy)."""
    d = db.last_sync_date(conn, project) if project else None
    return f"{_short(project)} {d}" if d else _short(project)


def _indexed_projects(conn) -> list[str]:
    """Indexed segmentation-* projects: numeric versions newest first, then others."""
    rows = conn.execute("SELECT DISTINCT url FROM pages WHERE url LIKE 'https://techdocs.akamai.com/segmentation%'")
    projs = {p for r in rows if (p := _project(r["url"]))}
    numeric = sorted((p for p in projs if NUMERIC.match(p)), key=lambda p: -int(NUMERIC.match(p).group(1)))
    return numeric + sorted(p for p in projs if not NUMERIC.match(p))


def _latest(conn) -> str | None:
    projs = [p for p in _indexed_projects(conn) if NUMERIC.match(p)]
    return projs[0] if projs else None


def _fts_query(q: str) -> str:
    terms = re.findall(r"\w+", q)
    return " ".join(f'"{t}"' for t in terms)


def _search_project(conn, fq: str, project: str, limit: int) -> list[dict]:
    rows = conn.execute(
        "SELECT url, title, snippet(pages_fts, 2, '[', ']', ' … ', 24) AS snippet "
        "FROM pages_fts WHERE pages_fts MATCH ? AND url LIKE ? "
        "ORDER BY bm25(pages_fts, 0, 5, 1) LIMIT ?",
        (fq, f"https://techdocs.akamai.com/{project}/%", limit),
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["version"] = _short(project)
        out.append(d)
    return out


@mcp.tool()
def search_docs(query: str, limit: int = 5, version: str | None = None) -> dict:
    """Search the indexed Akamai docs (Guardicore Segmentation, all versions).

    Searches the LATEST version first and only falls back to older versions if
    nothing matches. Optionally pass version (e.g. "53") to search only that one.
    ALWAYS show `version_banner` (version + last-sync date) on its own first line of the answer, verbatim, then start the
    answer on the next line (no extra sentence around it). Cite each result's url.
    """
    fq = _fts_query(query)
    if not fq:
        return {"results": [], "version_banner": "Empty query."}
    limit = max(1, min(limit, 20))
    conn = db.connect()
    projects = _indexed_projects(conn)
    latest = _latest(conn)

    if version:
        v = version.lower().lstrip("v")
        wanted = f"segmentation-v{v}" if v.isdigit() else v
        if wanted not in projects:
            return {"results": [], "version_banner": f"Version {version} is not indexed. Indexed: "
                    + ", ".join(_label(p) for p in projects)}
        projects = [wanted]

    searched = []
    for p in projects:
        searched.append(_label(p))
        results = _search_project(conn, fq, p, limit)
        if results:
            if p == latest:
                banner = _stamp(conn, p)
            elif latest and not version:
                banner = f"⚠️ {_stamp(conn, p)} (older; not found in {_short(latest)})"
            else:
                banner = f"{_stamp(conn, p)} (older)" if NUMERIC.match(p) else _stamp(conn, p)
            return {"results": results, "version_banner": banner, "searched_versions": searched}
    return {
        "results": [],
        "version_banner": "No match in any indexed version: " + ", ".join(searched),
        "searched_versions": searched,
    }


@mcp.tool()
def get_page(url: str, max_chars: int = 20000) -> dict:
    """Return the full markdown of an indexed page (url must come from search_docs).
    The result includes its version; state it in your answer."""
    conn = db.connect()
    row = conn.execute(
        "SELECT url, title, lastmod, body FROM pages WHERE url = ?", (url,)
    ).fetchone()
    if not row:
        return {"error": "Page not in index. Use search_docs to find valid urls."}
    d = dict(row)
    p = _project(d["url"])
    latest = _latest(conn)
    d["version"] = _short(p)
    d["is_latest_version"] = (p == latest) if latest and NUMERIC.match(p or "") else None
    d["version_banner"] = (
        _stamp(conn, p) if p == latest
        else f"⚠️ {_stamp(conn, p)} (older)" if NUMERIC.match(p or "") and latest
        else _stamp(conn, p)
    )
    d["truncated"] = len(d["body"]) > max_chars
    d["body"] = d["body"][:max_chars]
    return d


@mcp.tool()
def index_status() -> dict:
    """Pages indexed per version, which version is the latest, when each version was last
    synced (mm/dd/yy), and any problem with the most recent sync attempt (e.g. expired login)."""
    conn = db.connect()
    r = conn.execute("SELECT COUNT(*) n, MAX(fetched_at) last FROM pages").fetchone()
    per = {}
    for p in _indexed_projects(conn):
        per[_label(p)] = conn.execute(
            "SELECT COUNT(*) FROM pages WHERE url LIKE ?", (f"https://techdocs.akamai.com/{p}/%",)
        ).fetchone()[0]
    latest = _latest(conn)
    synced, warnings = {}, []
    for p in _indexed_projects(conn):
        synced[_label(p)] = db.last_sync_date(conn, p)
        run = db.last_run(conn, p)
        if run and run["status"] in ("login_required", "error"):
            warnings.append(f"{_short(p)}: last sync attempt {db.fmt_date(run['finished_at'])} failed "
                            f"({run['status']}: {run['message'] or 'no detail'})")
    out = {"pages": r["n"], "last_fetched": r["last"], "latest_version": _label(latest) if latest else None,
           "pages_per_version": per, "last_synced_per_version": synced}
    if warnings:
        out["warnings"] = warnings
        if any("login_required" in w for w in warnings):
            out["action"] = "Akamai session expired: the user must run `uv run python login.py`, then ./weekly_sync.sh"
    return out


if __name__ == "__main__":
    mcp.run()
