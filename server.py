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
        "when an older version was used. For REST API questions (endpoints, parameters, request/response "
        "bodies) use search_api; its banner looks like 'API v4.0 12/11/26'. API v3.0 and v4.0 differ "
        "(e.g. pagination), so never blend them."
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


API_RE = re.compile(r"^swagger://guardicore-api-v([\d.]+)/")


def _api_versions(conn) -> list[str]:
    """Imported REST API versions, newest first (e.g. ['4.0', '3.0'])."""
    rows = conn.execute("SELECT url FROM pages WHERE url LIKE 'swagger://guardicore-api-v%'")
    vers = {m.group(1) for r in rows if (m := API_RE.match(r["url"]))}
    return sorted(vers, key=lambda v: tuple(int(x) for x in v.split(".")), reverse=True)


def _api_stamp(conn, ver: str) -> str:
    d = db.last_sync_date(conn, f"api-v{ver}")
    return f"API v{ver} {d}" if d else f"API v{ver}"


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
    conn = db.connect_readonly()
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
def search_api(query: str, limit: int = 5, version: str | None = None) -> dict:
    """Search the Guardicore Centra REST API reference (imported from the Swagger/OpenAPI files).

    One result per endpoint (method + path) plus an overview page (authentication, pagination).
    Searches the LATEST API version (v4.0) first and falls back to v3.0 only if nothing matches.
    Optionally pass version (e.g. "3.0") to search only that one. Show `version_banner`
    (e.g. 'API v4.0 12/11/26') verbatim on its own first line, then the answer. Use get_page with a
    result's url for the full parameter/request/response details. v3.0 and v4.0 differ: don't blend.
    """
    fq = _fts_query(query)
    if not fq:
        return {"results": [], "version_banner": "Empty query."}
    limit = max(1, min(limit, 20))
    conn = db.connect_readonly()
    versions = _api_versions(conn)
    if not versions:
        return {"results": [], "version_banner": "No API reference imported. Run: uv run python import_swagger.py <file>"}
    latest = versions[0]
    if version:
        v = version.lower().lstrip("v")
        match = [x for x in versions if x == v or x.startswith(v + ".")]
        if not match:
            return {"results": [], "version_banner": f"API version {version} is not imported. Imported: "
                    + ", ".join(f"v{x}" for x in versions)}
        versions = match[:1]
    searched = []
    for v in versions:
        searched.append(f"API v{v}")
        sel = ("SELECT url, title, snippet(pages_fts, 2, '[', ']', ' … ', 24) AS snippet FROM pages_fts "
               "WHERE pages_fts MATCH ? AND url LIKE ? ")
        like = f"swagger://guardicore-api-v{v}/%"
        # Endpoints whose title (method + path + summary) has every term come first, shortest
        # (= most specific) path first; then plain full-text matches fill the rest.
        rows = sorted(conn.execute(sel + "LIMIT 60", (f"title : ({fq})", like)).fetchall(), key=lambda r: len(r["url"]))[:limit]
        if len(rows) < limit:
            have = {r["url"] for r in rows}
            more = conn.execute(sel + "ORDER BY bm25(pages_fts, 0, 5, 1) LIMIT ?", (fq, like, limit + len(have))).fetchall()
            rows += [r for r in more if r["url"] not in have][: limit - len(rows)]
        if rows:
            results = [{**dict(r), "version": f"API v{v}"} for r in rows]
            if v == latest:
                banner = _api_stamp(conn, v)
            elif not version:
                banner = f"⚠️ {_api_stamp(conn, v)} (older; not found in API v{latest})"
            else:
                banner = f"{_api_stamp(conn, v)} (older)"
            return {"results": results, "version_banner": banner, "searched_versions": searched}
    return {"results": [], "version_banner": "No match in the REST API reference: " + ", ".join(searched),
            "searched_versions": searched}


@mcp.tool()
def get_page(url: str, max_chars: int = 20000) -> dict:
    """Return the full markdown of an indexed page (url must come from search_docs).
    The result includes its version; state it in your answer."""
    conn = db.connect_readonly()
    row = conn.execute(
        "SELECT url, title, lastmod, body FROM pages WHERE url = ?", (url,)
    ).fetchone()
    if not row:
        return {"error": "Page not in index. Use search_docs to find valid urls."}
    d = dict(row)
    am = API_RE.match(d["url"])
    if am:  # REST API reference page (from the Swagger import)
        vers = _api_versions(conn)
        old = bool(vers) and am.group(1) != vers[0]
        d["version"] = f"API v{am.group(1)}"
        d["is_latest_version"] = not old
        d["version_banner"] = f"⚠️ {_api_stamp(conn, am.group(1))} (older)" if old else _api_stamp(conn, am.group(1))
        d["truncated"] = len(d["body"]) > max_chars
        d["body"] = d["body"][:max_chars]
        return d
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
    """Pages indexed per version, which version is the latest, imported REST API versions, when each was last
    synced (mm/dd/yy), and any problem with the most recent sync attempt (e.g. expired login)."""
    conn = db.connect_readonly()
    r = conn.execute("SELECT COUNT(*) n, MAX(fetched_at) last FROM pages").fetchone()
    per = {}
    for p in _indexed_projects(conn):
        per[_label(p)] = conn.execute(
            "SELECT COUNT(*) FROM pages WHERE url LIKE ?", (f"https://techdocs.akamai.com/{p}/%",)
        ).fetchone()[0]
    latest = _latest(conn)
    api = {}
    for v in _api_versions(conn):
        n = conn.execute("SELECT COUNT(*) FROM pages WHERE url LIKE ?", (f"swagger://guardicore-api-v{v}/%",)).fetchone()[0]
        api[f"API v{v}"] = {"pages": n, "last_imported": db.last_sync_date(conn, f"api-v{v}")}
    synced, warnings = {}, []
    for p in _indexed_projects(conn):
        synced[_label(p)] = db.last_sync_date(conn, p)
        run = db.last_run(conn, p)
        if run and run["status"] in ("login_required", "error"):
            warnings.append(f"{_short(p)}: last sync attempt {db.fmt_date(run['finished_at'])} failed "
                            f"({run['status']}: {run['message'] or 'no detail'})")
    out = {"pages": r["n"], "last_fetched": r["last"], "latest_version": _label(latest) if latest else None,
           "pages_per_version": per, "last_synced_per_version": synced}
    if api:
        out["rest_api_reference"] = api
    if warnings:
        out["warnings"] = warnings
        if any("login_required" in w for w in warnings):
            out["action"] = "Akamai session expired: the user must run `uv run python login.py`, then ./weekly_sync.sh"
    return out


if __name__ == "__main__":
    mcp.run()
