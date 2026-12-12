"""Import a Guardicore Centra REST API OpenAPI/Swagger file into the local index.

Each operation (method + path) becomes one searchable page; a separate page holds the
API overview (authentication, pagination...). Pages get pseudo-URLs of the form
  swagger://guardicore-api-v4.0/get/api/v4.0/labels/{label_id}
and are served by the MCP tools `search_api` / `get_page`.

  uv run python import_swagger.py ~/Downloads/swagger.json            # version auto-detected
  uv run python import_swagger.py "~/Downloads/swagger (1).json" --version 3.0
  uv run python import_swagger.py FILE --dry-run                      # parse only, change nothing

Re-importing a version replaces its pages. Safety: the file is treated as untrusted data
and is never executed. Server hostnames (customer tenants) are NOT stored, and anything that
looks like a JWT or a customer hostname is redacted from the text before indexing.
"""
import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import db

METHODS = ("get", "post", "put", "patch", "delete")
JWT = re.compile(r"eyJ[\w-]{5,}\.[\w-]{5,}\.[\w-]{5,}")
TENANT = re.compile(r"https?://[\w.-]*\.saas\.guardicore\.com", re.I)
MAX_DEPTH = 3
MAX_LINES = 70


def redact(text: str | None) -> str:
    if not text:
        return ""
    return TENANT.sub("https://{management_server}", JWT.sub("<example-jwt-token>", text))


def _ref(spec: dict, node: dict) -> dict:
    """Follow a local $ref like '#/components/schemas/Name'."""
    seen = 0
    while isinstance(node, dict) and "$ref" in node and seen < 10:
        cur = spec
        for part in node["$ref"].lstrip("#/").split("/"):
            cur = cur.get(part.replace("~1", "/").replace("~0", "~"), {}) if isinstance(cur, dict) else {}
        node, seen = cur, seen + 1
    return node if isinstance(node, dict) else {}


def _type(spec: dict, s: dict) -> str:
    s = _ref(spec, s)
    t = s.get("type") or ("object" if "properties" in s else "")
    if t == "array":
        return f"array of {_type(spec, s.get('items', {})) or 'any'}"
    if s.get("enum"):
        return f"{t or 'string'} enum[{', '.join(map(str, s['enum'][:12]))}]"
    fmt = s.get("format")
    return f"{t} ({fmt})" if t and fmt else t or "any"


def describe(spec: dict, schema: dict, depth: int = 0, seen: tuple = (), out: list | None = None) -> list[str]:
    """Flatten a schema into indented '- name (type, required): description' lines."""
    out = [] if out is None else out
    ind = "  " * depth
    schema = _ref(spec, schema)
    ref_name = None
    for part in ("allOf", "oneOf", "anyOf"):
        for sub in schema.get(part, []):
            describe(spec, sub, depth, seen, out)
    if schema.get("type") == "array":
        out.append(f"{ind}- (array items: {_type(spec, schema.get('items', {}))})")
        if depth < MAX_DEPTH:
            describe(spec, schema.get("items", {}), depth + 1, seen, out)
        return out
    required = set(schema.get("required", []))
    for name, prop in (schema.get("properties") or {}).items():
        if len(out) >= MAX_LINES:
            out.append(f"{ind}- ... (truncated)")
            return out
        p = _ref(spec, prop)
        flags = ", required" if name in required else ""
        desc = redact((p.get("description") or "").strip().split("\n")[0])[:160]
        out.append(f"{ind}- `{name}` ({_type(spec, prop)}{flags})" + (f": {desc}" if desc else ""))
        key = prop.get("$ref") if isinstance(prop, dict) else None
        if depth < MAX_DEPTH and key not in seen and (p.get("properties") or p.get("items") or p.get("allOf")):
            describe(spec, p, depth + 1, seen + ((key,) if key else ()), out)
    return out


def _content_schema(content: dict) -> tuple[str, dict] | None:
    for ctype, body in (content or {}).items():
        if isinstance(body, dict) and body.get("schema"):
            return ctype, body["schema"]
    return None


def synth_summary(method: str, full_path: str) -> str:
    """Readable fallback title for operations without a summary, e.g. GET /labels -> 'List labels'."""
    segs = [x for x in full_path.split("/") if x and not x.startswith("{") and x != "api" and not re.fullmatch(r"v\d+(\.\d+)?", x)]
    words = " ".join(segs[-2:]).replace("_", " ").replace("-", " ")
    by_id = full_path.endswith("}")
    verb = {"get": "Get" if by_id else "List", "post": "Create", "put": "Update", "patch": "Update", "delete": "Delete"}[method]
    return f"{verb} {words}".strip() + (" by id" if by_id and method == "get" else "")


def operation_page(spec: dict, version: str, full_path: str, method: str, op: dict, shared_params: list) -> tuple[str, str, str]:
    url = f"swagger://guardicore-api-v{version}/{method}{full_path}"
    summary = redact(op.get("summary") or "") or synth_summary(method, full_path)
    title = f"{method.upper()} {full_path}" + (f" - {summary}" if summary else "")
    lines = [f"# {method.upper()} {full_path}", "", f"Guardicore Centra REST API v{version}", ""]
    if op.get("deprecated"):
        lines += ["**DEPRECATED**", ""]
    if op.get("tags"):
        lines += [f"Tags: {', '.join(op['tags'])}", ""]
    if summary:
        lines += [summary, ""]
    if op.get("description"):
        lines += [redact(op["description"]).strip(), ""]
    params = [_ref(spec, p) for p in (shared_params + op.get("parameters", []))]
    if params:
        lines.append("## Parameters")
        for p in params:
            d = redact((p.get("description") or "").strip().replace("\n", " "))[:240]
            req = ", required" if p.get("required") else ""
            lines.append(f"- `{p.get('name')}` ({p.get('in')}{req}, {_type(spec, p.get('schema', {}))})" + (f": {d}" if d else ""))
        lines.append("")
    rb = _ref(spec, op.get("requestBody", {}))
    cs = _content_schema(rb.get("content", {}))
    if cs:
        lines.append(f"## Request body ({cs[0]})" + (" - required" if rb.get("required") else ""))
        if rb.get("description"):
            lines.append(redact(rb["description"]).strip())
        lines += describe(spec, cs[1]) or [f"- {_type(spec, cs[1])}"]
        lines.append("")
    if op.get("responses"):
        lines.append("## Responses")
        for code, resp in op["responses"].items():
            resp = _ref(spec, resp)
            lines.append(f"- {code}: {redact(resp.get('description', '')).strip()}")
            rs = _content_schema(resp.get("content", {}))
            if rs and str(code).startswith("2"):
                lines += ["  " + ln for ln in describe(spec, rs[1], 1)] or []
        lines.append("")
    return url, title, "\n".join(lines).strip()


def detect_version(spec: dict) -> str | None:
    cands = [s.get("url", "") for s in spec.get("servers", []) if isinstance(s, dict)] + list(spec.get("paths", {}))[:5]
    for c in cands:
        m = re.search(r"/api/v(\d+\.\d+)", c)
        if m:
            return m.group(1)
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--version", help="API version label, e.g. 4.0 (default: detected from the paths)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    path = Path(args.file).expanduser()
    spec = json.loads(path.read_text())
    if "openapi" not in spec and "swagger" not in spec:
        sys.exit("Not an OpenAPI/Swagger file.")
    version = (args.version or detect_version(spec) or "").lstrip("v")
    if not re.fullmatch(r"\d+(\.\d+)?", version):
        sys.exit("Could not detect the API version; pass --version 4.0")
    if "." not in version:
        version += ".0"

    servers = [s.get("url", "") for s in spec.get("servers", []) if isinstance(s, dict)]
    base = urlparse(servers[0]).path.rstrip("/") if servers else ""  # only the path; the host is dropped on purpose
    prefix = f"swagger://guardicore-api-v{version}/"

    pages = []
    info = spec.get("info", {})
    overview = f"# Guardicore Centra REST API v{version}: overview, authentication, pagination\n\n" \
               f"Title: {info.get('title', '')} (spec version {info.get('version', '')})\n\n" + redact(info.get("description", ""))
    pages.append((prefix + "overview", f"API v{version} overview: authentication, pagination, conventions", overview.strip()))
    for p, item in spec.get("paths", {}).items():
        full = p if p.startswith("/api/") or not base else base + p
        shared = item.get("parameters", []) if isinstance(item, dict) else []
        for m in METHODS:
            if isinstance(item, dict) and m in item:
                pages.append(operation_page(spec, version, full, m, item[m], shared))

    print(f"API v{version}: {len(pages) - 1} operations + overview from {path.name}")
    if args.dry_run:
        print("DRY RUN: nothing written. Example page:\n")
        print(pages[1][2][:1500])
        return

    conn = db.connect()
    started = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for url, title, body in pages:
        db.upsert(conn, url, title, None, body)
    removed = db.delete_missing(conn, prefix, {u for u, _, _ in pages})
    db.record_run(conn, f"api-v{version}", started, "ok", full=True, fetched=len(pages), changed=len(pages), removed=removed)
    print(f"Imported {len(pages)} pages (removed {removed} stale). Restart/reconnect the MCP server to be safe.")


if __name__ == "__main__":
    main()
