"""
Small helpers that build Postman collection (v2.1) JSON, so a collection is a readable Python list of requests
instead of 1000 lines of nested JSON. Used by scripts/build_postman.py. Not imported by the API.

    folder("1. Create", req("Create", "POST", "/api/discounts/create", body={...}, expect=201, save={"discount_id": "data.discount_id"}))

`expect`  one status code (or a list): adds a pm.test on the status.
`save`    {collection_variable: "dot.path.in.response.json"}: stored for the requests after it; `etag: True` also
          keeps the ETag header in `etag`.
`key`     which environment variable carries the X-API-KEY (admin_key, ecom_key, other_admin_key, console_key,
          platform_key), or None for no key; `bearer=True` adds the staff session token (`access_token`) instead; `bearer="operator_token"` names another variable.
"""
import json
import re
import uuid

KEYS = ("admin_key", "ecom_key", "other_admin_key", "console_key", "platform_key")


def _url(path, query):
    raw = "{{base_url}}" + path
    parts = [p for p in re.split(r"/", path.split("?")[0]) if p]
    q = list((query or {}).items())
    if q:
        raw += "?" + "&".join(f"{k}={v}" for k, v in q)
    return {"raw": raw, "host": ["{{base_url}}"], "path": parts,
            "query": [{"key": k, "value": str(v)} for k, v in q]}


def _script(expect, save, etag, extra):
    lines = []
    if expect is not None:
        codes = expect if isinstance(expect, (list, tuple)) else [expect]
        lines.append(f"pm.test(\"status is {' or '.join(map(str, codes))}\", function () {{ pm.expect({list(codes)}).to.include(pm.response.code); }});")
    if save:
        lines.append("let j = {}; try { j = pm.response.json(); } catch (e) {}")
        for var, path in save.items():
            lines.append(f"{{ const v = {_js_path(path)}; if (v !== undefined && v !== null) pm.collectionVariables.set(\"{var}\", v); }}")
    if etag:
        lines.append("{ const e = pm.response.headers.get(\"ETag\"); if (e) pm.collectionVariables.set(\"etag\", e); }")
    lines += extra or []
    return lines


def _js_path(path):
    out = "j"
    for part in path.split("."):
        out += f"[{part}]" if part.isdigit() else f"[\"{part}\"]"
    return "(() => { try { return " + out + "; } catch (e) { return undefined; } })()"


def req(name, method, path, *, key="admin_key", bearer=False, body=None, query=None, headers=None, desc=None,
        expect=None, save=None, etag=False, tests=None, prerequest=None):
    header = []
    if key:
        header.append({"key": "X-API-KEY", "value": "{{" + key + "}}"})
    if bearer:
        header.append({"key": "Authorization", "value": "Bearer {{" + (bearer if isinstance(bearer, str) else "access_token") + "}}"})
    for k, v in (headers or {}).items():
        header.append({"key": k, "value": v})
    request = {"method": method, "header": header, "url": _url(path, query)}
    if body is not None:
        header.append({"key": "Content-Type", "value": "application/json"})
        request["body"] = {"mode": "raw", "raw": body if isinstance(body, str) else json.dumps(body, indent=2, ensure_ascii=False),
                           "options": {"raw": {"language": "json"}}}
    if desc:
        request["description"] = desc
    item = {"name": name, "request": request}
    events = []
    script = _script(expect, save, etag, tests)
    if script:
        events.append({"listen": "test", "script": {"type": "text/javascript", "exec": script}})
    if prerequest:
        events.append({"listen": "prerequest", "script": {"type": "text/javascript", "exec": prerequest}})
    if events:
        item["event"] = events
    return item


def folder(name, *items, desc=None):
    f = {"name": name, "item": list(items)}
    if desc:
        f["description"] = desc
    return f


# Collection-level pre-request: dates the examples need, always relative to now, in the formats the API takes.
DATE_VARS = [
    "const d = (days) => new Date(Date.now() + days * 86400000);",
    "const dt = (days) => d(days).toISOString().slice(0, 16);   // 2026-12-13T09:00 (local date-time, no offset)",
    "const day = (days) => d(days).toISOString().slice(0, 10);  // 2026-12-13",
    "pm.collectionVariables.set('start_dt', dt(-1)); pm.collectionVariables.set('end_dt', dt(60));",
    "pm.collectionVariables.set('past_start_dt', dt(-30)); pm.collectionVariables.set('past_end_dt', dt(-2));",
    "pm.collectionVariables.set('exp', Math.floor(Date.now() / 1000) + 3600);   // a unix time one hour ahead: pay-link / link-token 'exp'",
    "pm.collectionVariables.set('today', day(0)); pm.collectionVariables.set('in_6_months', day(180)); pm.collectionVariables.set('in_10_days', day(10));",
]


def collection(name, description, variables, *items, prerequest=None):
    c = {
        "info": {"name": name, "_postman_id": str(uuid.uuid5(uuid.NAMESPACE_URL, "nahoana-tenant-db/" + name)),
                 "description": description, "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"},
        "variable": [{"key": k, "value": v} for k, v in variables.items()],
        "item": list(items),
    }
    if prerequest:
        c["event"] = [{"listen": "prerequest", "script": {"type": "text/javascript", "exec": prerequest}}]
    return c


def common_folders():
    """Folders every collection starts/ends with."""
    return {
        "health": folder("0. Health & versions",
                         req("Health (no key)", "GET", "/api/health", key=None, expect=200),
                         req("API versions (what is mounted, deprecations)", "GET", "/api/versions", expect=200)),
        "login": req("Login (console key; saves access_token)", "POST", "/api/users/login", key="console_key",
                     body={"tenant_slug": "{{tenant_slug}}", "username": "{{staff_username}}", "password": "{{staff_password}}"},
                     desc="Needs the StaffSessions table and a staff user with a password (scripts/tenant_users.py). Saves access_token for the requests that use a staff session.",
                     expect=200, save={"access_token": "data.access_token"}),
    }
