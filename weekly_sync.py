"""Weekly refresh of every indexed docs project (run by launchd via weekly_sync.sh).

For each project it runs sync.py (a full crawl; unchanged pages are skipped), newest
version first. Also:
  * backs up data/docs.db first (data/docs.db.bak, one copy);
  * probes for a newer segmentation-vN than the ones known and adds it automatically;
  * stops early if the Akamai session has expired (exit code 2): login is manual
    (MFA) by design, so this script never tries to log in;
  * keeps going if one project fails for another reason (retries it once);
  * refuses to run twice at once.

  .venv/bin/python weekly_sync.py             # normal run
  .venv/bin/python weekly_sync.py --dry-run   # show what it would do, no network, no changes
  .venv/bin/python weekly_sync.py --projects segmentation-v54 --no-probe   # test with one project

Exit codes: 0 all ok, 1 some project failed, 2 session expired.
"""
import argparse
import fcntl
import re
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import db
import sync

ROOT = Path(__file__).parent
LOCK = ROOT / "data" / ".weekly.lock"
BACKUP = ROOT / "data" / "docs.db.bak"
PER_PROJECT_TIMEOUT = 3 * 3600
NUMERIC = re.compile(r"^segmentation-v(\d+)$")


def log(msg: str) -> None:
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def known_projects() -> list[str]:
    """Configured projects plus anything already in the index, newest version first."""
    projs = set(sync.DEFAULT_SEEDS)
    if db.DB_PATH.exists():
        conn = db.connect()
        for r in conn.execute("SELECT DISTINCT url FROM pages WHERE url LIKE 'https://techdocs.akamai.com/segmentation%'"):
            m = re.match(r"https://techdocs\.akamai\.com/([\w-]+)/", r["url"])
            if m:
                projs.add(m.group(1))
    numeric = sorted((p for p in projs if NUMERIC.match(p)), key=lambda p: -int(NUMERIC.match(p).group(1)))
    return numeric + sorted(p for p in projs if not NUMERIC.match(p))


def probe_newer(projects: list[str]) -> list[str]:
    """Look for segmentation-v(N+1), v(N+2) once the newest known version N is configured."""
    nums = [int(NUMERIC.match(p).group(1)) for p in projects if NUMERIC.match(p)]
    found = []
    client = sync.make_client(public=False)
    for n in range(max(nums) + 1, max(nums) + 3):
        url = f"{sync.BASE}/segmentation-v{n}/docs/welcome-guardicore.md"
        try:
            r = client.get(url)
        except Exception as e:  # network problem: the project syncs below will report it
            log(f"probe v{n} skipped ({type(e).__name__})")
            break
        if r.status_code == 200:
            log(f"NEW VERSION FOUND: segmentation-v{n} (added to this run)")
            found.append(f"segmentation-v{n}")
    return found


def backup_db() -> None:
    if not db.DB_PATH.exists():
        return
    src = sqlite3.connect(db.DB_PATH, timeout=30)
    dst = sqlite3.connect(BACKUP)
    with dst:
        src.backup(dst)
    src.close()
    dst.close()
    log(f"database backed up to {BACKUP.name}")


def page_counts() -> dict[str, int]:
    if not db.DB_PATH.exists():
        return {}
    conn = db.connect()
    out: dict[str, int] = {}
    for r in conn.execute("SELECT url FROM pages WHERE url LIKE 'https://techdocs.akamai.com/segmentation%'"):
        m = re.match(r"https://techdocs\.akamai\.com/([\w-]+)/", r["url"])
        if m:
            out[m.group(1)] = out.get(m.group(1), 0) + 1
    return out


def run_project(project: str, force: bool = False) -> int:
    cmd = [sys.executable, "-u", str(ROOT / "sync.py"), "--project", project] + (["--force"] if force else [])
    for attempt in (1, 2):
        log(f"=== {project} (attempt {attempt})")
        try:
            rc = subprocess.run(cmd, cwd=ROOT, timeout=PER_PROJECT_TIMEOUT).returncode
        except subprocess.TimeoutExpired:
            log(f"{project}: timed out after {PER_PROJECT_TIMEOUT // 3600}h")
            rc = 1
        if rc in (0, 2):  # ok, or session expired (retrying cannot help)
            return rc
        if attempt == 1:
            log(f"{project}: failed with exit {rc}; retrying in 60s")
            time.sleep(60)
    return rc


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="list what would run; no network, no changes")
    ap.add_argument("--projects", nargs="+", help="only these projects (default: all)")
    ap.add_argument("--force", action="store_true", help="re-store every page even if unchanged")
    ap.add_argument("--no-probe", action="store_true", help="skip the check for a newer version")
    args = ap.parse_args()

    projects = args.projects or known_projects()
    if args.dry_run:
        log("DRY RUN. Would sync, in order: " + ", ".join(projects))
        log(f"Would back up the database to {BACKUP} and write logs under {ROOT / 'logs'}")
        return 0

    db.DB_PATH.parent.mkdir(exist_ok=True)
    lock = open(LOCK, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log("another weekly sync is already running; exiting")
        return 0

    started = time.time()
    log(f"weekly sync started ({len(projects)} projects)")
    before = page_counts()
    backup_db()
    if not args.projects and not args.no_probe and db.STATE_FILE.exists():
        projects = probe_newer(projects) + projects

    results: dict[str, int] = {}
    for p in projects:
        results[p] = run_project(p, args.force)
        if results[p] == 2:
            log("SESSION EXPIRED: remaining projects skipped. Run `uv run python login.py` when you are at the laptop.")
            break

    after = page_counts()
    for p, n in before.items():
        if n and after.get(p, 0) < n * 0.75:
            log(f"WARNING: {p} dropped from {n} to {after.get(p, 0)} pages; previous copy is in {BACKUP.name}")

    failed = [p for p, rc in results.items() if rc != 0]
    skipped = [p for p in projects if p not in results]
    took = timedelta(seconds=int(time.time() - started))
    log(f"weekly sync finished in {took}: ok={len(results) - len(failed)} failed={failed or 'none'} skipped={skipped or 'none'}")
    if any(rc == 2 for rc in results.values()):
        return 2
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
