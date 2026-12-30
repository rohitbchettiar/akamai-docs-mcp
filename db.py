"""SQLite + FTS5 storage shared by sync.py and server.py."""
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).parent
DB_PATH = ROOT / "data" / "docs.db"
SESSION_DIR = ROOT / ".session"
STATE_FILE = SESSION_DIR / "state.json"


def connect_readonly() -> sqlite3.Connection:
    """Read-only connection for the MCP server: cannot write, create tables or change the journal mode."""
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    return conn


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")  # lets the MCP server read while a sync writes
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS pages (
            url TEXT PRIMARY KEY,
            title TEXT,
            lastmod TEXT,
            fetched_at TEXT DEFAULT CURRENT_TIMESTAMP,
            body TEXT
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS pages_fts USING fts5(
            url UNINDEXED, title, body, tokenize='porter unicode61'
        );
        CREATE TABLE IF NOT EXISTS sync_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project TEXT NOT NULL,
            started_at TEXT NOT NULL,   -- local time, 'YYYY-MM-DD HH:MM:SS'
            finished_at TEXT NOT NULL,
            status TEXT NOT NULL,       -- ok | warn (some pages failed) | login_required | error
            full INTEGER NOT NULL DEFAULT 0,  -- 1 = whole project was crawled (not --limit/--seed/--no-follow)
            fetched INTEGER, changed INTEGER, failed INTEGER, removed INTEGER,
            message TEXT
        );
        """
    )
    return conn


def upsert(conn: sqlite3.Connection, url: str, title: str, lastmod: str | None, body: str) -> None:
    conn.execute(
        "INSERT INTO pages(url, title, lastmod, body) VALUES (?,?,?,?) "
        "ON CONFLICT(url) DO UPDATE SET title=excluded.title, lastmod=excluded.lastmod, "
        "body=excluded.body, fetched_at=CURRENT_TIMESTAMP",
        (url, title, lastmod, body),
    )
    conn.execute("DELETE FROM pages_fts WHERE url = ?", (url,))
    conn.execute("INSERT INTO pages_fts(url, title, body) VALUES (?,?,?)", (url, title, body))
    conn.commit()


def delete_missing(conn: sqlite3.Connection, prefix: str, keep: set[str]) -> int:
    rows = conn.execute("SELECT url FROM pages WHERE url LIKE ?", (prefix + "%",)).fetchall()
    gone = [r["url"] for r in rows if r["url"] not in keep]
    for u in gone:
        conn.execute("DELETE FROM pages WHERE url = ?", (u,))
        conn.execute("DELETE FROM pages_fts WHERE url = ?", (u,))
    conn.commit()
    return len(gone)


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def record_run(conn, project: str, started: str, status: str, full: bool = False, fetched: int = 0,
               changed: int = 0, failed: int = 0, removed: int = 0, message: str | None = None) -> None:
    conn.execute(
        "INSERT INTO sync_runs(project, started_at, finished_at, status, full, fetched, changed, failed, "
        "removed, message) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (project, started, _now(), status, int(full), fetched, changed, failed, removed, message),
    )
    conn.commit()


def fmt_date(iso: str | None) -> str | None:
    """'2026-12-11 03:05:00' -> '12/11/26'."""
    return datetime.strptime(iso[:10], "%Y-%m-%d").strftime("%m/%d/%y") if iso else None


def last_sync_date(conn, project: str) -> str | None:
    """mm/dd/yy of the last complete sync of a project (None if unknown).

    Falls back to the newest page fetch time for indexes built before sync_runs existed.
    """
    row = conn.execute(
        "SELECT MAX(finished_at) FROM sync_runs WHERE project = ? AND full = 1 AND status IN ('ok','warn')",
        (project,),
    ).fetchone()
    if row[0]:
        return fmt_date(row[0])
    row = conn.execute(
        "SELECT MAX(fetched_at) FROM pages WHERE url LIKE ?", (f"https://techdocs.akamai.com/{project}/%",)
    ).fetchone()
    if row[0]:  # CURRENT_TIMESTAMP is UTC
        local = datetime.strptime(row[0], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone()
        return local.strftime("%m/%d/%y")
    return None


def last_run(conn, project: str):
    return conn.execute(
        "SELECT status, finished_at, message FROM sync_runs WHERE project = ? ORDER BY id DESC LIMIT 1",
        (project,),
    ).fetchone()
