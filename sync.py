"""Crawl techdocs projects into the local index (uses the login from login.py).

Discovery: sitemap entries for the project if present, otherwise follow
in-project links starting from seed pages (gated projects are not in the sitemap).
Pages are fetched as markdown (<url>.md).

  uv run python sync.py                                  # segmentation-v54
  uv run python sync.py --project segmentation-v53 --seed /segmentation-v53/docs/welcome-guardicore
  uv run python sync.py --limit 10                       # trial run
  uv run python sync.py --public --project api-definitions
"""
import argparse
import json
import re
import sys
import time
import xml.etree.ElementTree as ET
from collections import deque
from datetime import datetime

import httpx

import db

BASE = "https://techdocs.akamai.com"
SITEMAP = BASE + "/sitemap.xml"
NS = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
UA = "akamai-docs-mcp/0.1 (personal docs indexer)"
DEFAULT_PROJECT = "segmentation-v54"
DEFAULT_SEEDS = {
    f"segmentation-v{n}": [f"/segmentation-v{n}/docs/welcome-guardicore", f"/segmentation-v{n}/changelog"]
    for n in range(50, 55)
}
DEFAULT_SEEDS["segmentation-cloudapp"] = [
    "/segmentation-cloudapp/docs/aws-release-notes",
    "/segmentation-cloudapp/docs/azure-release-notes",
    "/segmentation-cloudapp/docs/gcp-release-notes",
]
DEFAULT_SEEDS["segmentation-home"] = [
    "/segmentation-home/docs/welcome-to-guardicore-segmentation",
    "/segmentation-home/docs/akamai-guardicore-segmentation-version-support-and-release-lifecycle-policy",
]
KINDS = "docs|reference|recipes|changelog|discuss"


def default_seeds(project: str) -> list[str]:
    """Seed pages for a project; any new segmentation-vN (e.g. v55) works without editing this file."""
    if project in DEFAULT_SEEDS:
        return DEFAULT_SEEDS[project]
    if re.fullmatch(r"segmentation-v\d+", project):
        return [f"/{project}/docs/welcome-guardicore", f"/{project}/changelog"]
    return []


class LoginRequired(Exception):
    pass


def make_client(public: bool) -> httpx.Client:
    jar = httpx.Cookies()
    if not public:
        if not db.STATE_FILE.exists():
            sys.exit("No session. Run: uv run python login.py   (or use --public)")
        for c in json.loads(db.STATE_FILE.read_text())["cookies"]:
            jar.set(c["name"], c["value"], domain=c["domain"].lstrip("."), path=c["path"])
    return httpx.Client(cookies=jar, headers={"User-Agent": UA}, timeout=60, follow_redirects=False)


def sitemap_urls(client: httpx.Client, project: str) -> dict[str, str | None]:
    r = client.get(SITEMAP)
    r.raise_for_status()
    out = {}
    for u in ET.fromstring(r.text).findall("s:url", NS):
        loc = u.findtext("s:loc", namespaces=NS)
        if loc and loc.startswith(f"{BASE}/{project}/"):
            out[loc] = u.findtext("s:lastmod", namespaces=NS)
    return out


def find_links(md: str, project: str) -> set[str]:
    pat = re.compile(rf"(?:{re.escape(BASE)})?/{re.escape(project)}/(?:{KINDS})/[\w\-/%.]+")
    out = set()
    for m in pat.findall(md):
        u = m if m.startswith("http") else BASE + m
        u = re.sub(r"\.md$", "", u.split("#")[0].rstrip(".,)"))
        out.add(u)
    return out


def parse_page(md: str, url: str) -> tuple[str, str | None, str]:
    title = lastmod = None
    m = re.match(r"^---\n(.*?)\n---\n", md, re.S)
    if m:
        for key in ("title", "updatedAt"):
            t = re.search(rf"^{key}:\s*(.+)$", m.group(1), re.M)
            if t:
                val = t.group(1).strip().strip("\"'")
                if key == "title":
                    title = val
                else:
                    lastmod = val
        md = md[m.end():]
    if not title:
        h = re.search(r"^#\s+(.+)$", md, re.M)
        title = h.group(1).strip() if h else url.rsplit("/", 1)[-1]
    return title, lastmod, md.strip()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", default=DEFAULT_PROJECT, help="techdocs project slug")
    ap.add_argument("--seed", action="append", help="seed path(s) for link crawling")
    ap.add_argument("--limit", type=int, default=0, help="max pages to fetch (0 = all)")
    ap.add_argument("--max-pages", type=int, default=3000, help="safety cap on crawl size")
    ap.add_argument("--force", action="store_true", help="re-store even if unchanged")
    ap.add_argument("--no-follow", action="store_true", help="don't expand links found inside pages")
    ap.add_argument("--public", action="store_true", help="no login (public docs only)")
    ap.add_argument("--delay", type=float, default=0.4, help="seconds between requests")
    args = ap.parse_args()
    started = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = db.connect()
    try:
        _sync(args, conn, started)
    except SystemExit:
        raise
    except Exception as e:  # network error etc.: leave a trace for index_status / the weekly log
        db.record_run(conn, args.project, started, "error", message=f"{type(e).__name__}: {e}"[:300])
        raise


def _sync(args, conn, started: str) -> None:
    project = args.project

    if not args.public and not db.STATE_FILE.exists():
        msg = "No session. Run: uv run python login.py   (or use --public)"
        db.record_run(conn, project, started, "login_required", message=msg)
        print(msg, file=sys.stderr)
        sys.exit(2)
    client = make_client(args.public)
    queue: deque[str] = deque()
    seen: set[str] = set()

    sm = sitemap_urls(client, project)
    if sm:
        print(f"{len(sm)} pages from sitemap for {project}")
        queue.extend(sm)
        seen.update(sm)
    else:
        seeds = args.seed or default_seeds(project)
        if not seeds:
            sys.exit(f"{project} is not in the sitemap; pass --seed /{project}/docs/<page>")
        print(f"{project} not in sitemap; crawling links from {len(seeds)} seed(s)")
        for s in seeds:
            u = BASE + s
            if not s.rstrip("/").endswith(("/changelog", "/docs", "/reference")):  # section index, not a page
                queue.append(u)
                seen.add(u)
            # The seed's HTML contains the whole sidebar (the .md does not).
            h = client.get(u)
            if h.status_code != 200:
                msg = f"Seed page returned {h.status_code}; session expired? Re-run login.py"
                db.record_run(conn, project, started, "login_required", message=msg)
                print(msg, file=sys.stderr)
                sys.exit(2)
            for link in sorted(find_links(h.text, project)):
                if link not in seen:
                    seen.add(link)
                    queue.append(link)
            if s.rstrip("/").endswith("/changelog"):  # release notes are paginated (10 per page)
                for page in range(2, 100):
                    ph = client.get(u, params={"page": page})
                    new = {l for l in find_links(ph.text, project) if l not in seen} if ph.status_code == 200 else set()
                    if not new:
                        break
                    for link in sorted(new):
                        seen.add(link)
                        queue.append(link)
                    time.sleep(args.delay)
                print(f"  changelog pages walked: {page - 1}")
        print(f"{len(queue)} pages discovered from sidebar")

    known = {r["url"]: r["lastmod"] for r in conn.execute("SELECT url, lastmod FROM pages")}
    fetched = changed = skipped = 0
    failures: list[tuple[int, str]] = []
    reached: set[str] = set()
    try:
        while queue and fetched < (args.limit or args.max_pages):
            url = queue.popleft()
            r = client.get(url + ".md")
            if r.status_code in (301, 302, 303, 307, 308):
                loc = r.headers.get("location", "")
                if any(x in loc for x in ("dual-login", "/auth", "control.akamai.com", "auth0")):
                    raise LoginRequired
                failures.append((r.status_code, url))
                continue
            if r.status_code != 200:
                failures.append((r.status_code, url))
                print(f"  skip {r.status_code} {url}")
                continue
            title, lastmod, body = parse_page(r.text, url)
            fetched += 1
            reached.add(url)
            if args.force or known.get(url) != lastmod or lastmod is None:
                db.upsert(conn, url, title, lastmod, body)
                changed += 1
                print(f"  [{fetched}] {title}")
            else:
                skipped += 1
            for link in ([] if args.no_follow else find_links(r.text, project)):
                if link not in seen:
                    seen.add(link)
                    queue.append(link)
            time.sleep(args.delay)
    except LoginRequired:
        db.record_run(conn, project, started, "login_required", fetched=fetched, changed=changed,
                      message="Session expired; re-run login.py")
        print("\nSession expired or missing. Re-run: uv run python login.py", file=sys.stderr)
        sys.exit(2)

    removed = 0
    full = not queue and not args.limit and not args.seed and not args.no_follow  # whole project was crawled
    if full and not failures:  # only prune after a complete clean crawl
        removed = db.delete_missing(conn, f"{BASE}/{project}/", reached)
    db.record_run(conn, project, started, "warn" if failures else "ok", full=full, fetched=fetched,
                  changed=changed, failed=len(failures), removed=removed)
    print(
        f"Done. fetched={fetched} stored/updated={changed} unchanged={skipped} "
        f"failed={len(failures)} removed={removed} queue_left={len(queue)}"
    )
    if failures:
        print("Failures (status, url):")
        for st, u in failures[:20]:
            print(f"  {st} {u}")


if __name__ == "__main__":
    main()
