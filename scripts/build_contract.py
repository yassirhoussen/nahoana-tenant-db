#!/usr/bin/env python3
"""
Builds API_CONTRACT_V2.md from the code, so the contract cannot drift from it.

    python3 scripts/build_contract.py            # write API_CONTRACT_V2.md
    python3 scripts/build_contract.py --check    # exit 1 if the file on disk is not what the code produces (tests/test_api_contract_v2.py)
    CAPTURE_EXAMPLES=docs/contract_v2/examples.json python3 tests/test_postman_collections.py
                                                  # refresh the recorded examples (real requests and replies from the offline run)

What is generated, per route (every URL the app mounts, read from the Quart URL map): method, path, who may call it (key kind
and minimum staff role, from the same tables `check_api_key()` enforces), the request body (from the route's declared `Schema`,
field by field: type, limits, required, default, allowed values, tenant feature), the query parameters (from the handler's
declared filters, sort fields and search fields, or the `request.args` the view reads), the shape of a record in the answer
(the handler's `response_schema`), and one recorded request/answer pair from the Postman run. What is hand-written is in
docs/contract_v2/: `overview.md` (conventions, auth, errors, version table) and `notes/<blueprint>.md` (flows and rules that
no schema can say). The generated parts are overwritten; edit the code or the notes, never the output.

Offline: touches no AWS (the app is imported in development mode only to read its routes).
"""
import ast
import inspect
import json
import os
import re
import sys
import textwrap

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
os.environ.setdefault("ENVIRONMENT", "development")

OUT = os.path.join(REPO, "API_CONTRACT_V2.md")
PARTS = os.path.join(REPO, "docs", "contract_v2")
EXAMPLES = os.path.join(PARTS, "examples.json")
SECRET_KEYS = re.compile(r"(token|password|secret|otp|reset_code|api_key|hash|authorization|challenge)", re.I)
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")


# ------------------------------------------------------------------------------------------------ schema fields

def _constraints(f):
    from src.core.api import schema as S
    out = []
    if isinstance(f, S.Str):
        if f.min_length is not None: out.append(f"min {f.min_length} chars")
        if f.max_length is not None: out.append(f"max {f.max_length} chars")
        if not f.allow_blank: out.append("not blank")
    elif isinstance(f, (S.Int, S.Money)):
        if f.min is not None: out.append(f"min {f.min}")
        if f.max is not None: out.append(f"max {f.max}")
        if isinstance(f, S.Int) and f.coerce: out.append('digits as text also accepted')
    elif isinstance(f, S.Enum):
        out.append("one of " + ", ".join(f"`{v}`" for v in f.allowed))
        if f.ignore_case: out.append("case-insensitive")
    elif isinstance(f, S.StrList):
        if f.max_items is not None: out.append(f"max {f.max_items} entries")
        out.append("duplicates dropped")
    elif isinstance(f, S.ListOf):
        if f.max_items is not None: out.append(f"max {f.max_items} entries")
    elif isinstance(f, S.Coordinate):
        out.append(f"between -{f.limit} and {f.limit}")
    return out


def _type_name(f):
    from src.core.api import schema as S
    table = [(S.Email, "email"), (S.Phone, "phone number"), (S.Str, "string"), (S.Bool, "boolean"), (S.Int, "integer"),
             (S.Money, "decimal (number or string)"), (S.Enum, "string (enum)"), (S.DateTime, "datetime `YYYY-MM-DDTHH:MM[:SS]`, no offset"),
             (S.Date, "date `YYYY-MM-DD`"), (S.StrList, "string[]"), (S.Coordinate, "number"), (S.Raw, "any JSON")]
    for cls, name in table:
        if isinstance(f, cls):
            return name
    if isinstance(f, S.ListOf):
        return _type_name(f.item) + "[]" if not isinstance(f.item, S.Obj) else "object[]"
    if isinstance(f, S.Obj):
        return "object"
    return type(f).__name__


def field_rows(schema_cls, prefix=""):
    """[(name, type, required, default, notes)] for a Schema class, nested objects flattened with dotted names."""
    from src.core.api import schema as S
    rows = []
    partial = getattr(schema_cls, "partial", False)
    for name, f in schema_cls.fields().items():
        rows.extend(_rows_for(prefix + name, f, partial))
    return rows


def _rows_for(name, f, partial=False):
    from src.core.api import schema as S
    notes = _constraints(f)
    if f.nullable: notes.append("null allowed")
    if f.feature: notes.append(f"needs feature `{f.feature}` ({'refused' if f.when_disabled == 'refuse' else 'ignored'} when off)")
    default = "" if f.default is None else f"`{json.dumps(f.default, default=str)}`"
    required = "yes" if f.required and not partial else "no"
    rows = [(name, _type_name(f), required, default, "; ".join(notes))]
    inner = f.item if isinstance(f, S.ListOf) else f
    if isinstance(inner, S.Obj):
        suffix = "[]" if isinstance(f, S.ListOf) else ""
        for sub, spec in inner.fields.items():
            rows.extend(_rows_for(f"{name}{suffix}.{sub}", spec))
    elif isinstance(f, S.ListOf) and not isinstance(inner, S.Obj):
        pass
    return rows


def schema_table(rows):
    lines = ["| Field | Type | Required | Default | Rules |", "|---|---|---|---|---|"]
    for name, typ, req, default, notes in rows:
        lines.append(f"| `{name}` | {typ} | {req} | {default} | {notes} |")
    return "\n".join(lines)


# ------------------------------------------------------------------------------------------------ routes

def _version_free(rule):
    return not re.match(r"^/api/v\d+/", rule)


def _view_source(view):
    try:
        return textwrap.dedent(inspect.getsource(view))
    except (OSError, TypeError):
        return ""


def _parse_body_names(view):
    """The Schema names a view passes to parse_body(...) / X.parse(...), in order."""
    src = _view_source(view)
    names = re.findall(r"parse_body\(\s*([A-Za-z_][A-Za-z0-9_\.]*)", src)
    names += re.findall(r"\b([A-Z][A-Za-z0-9_]*)\.parse\(", src)
    seen = []
    for n in names:
        if n not in seen and n != "Schema":
            seen.append(n)
    return seen


def _globals_of(view):
    fn = getattr(view, "__func__", view)
    return getattr(fn, "__globals__", {})


def body_schemas(view):
    """[(label, rows)] for the request body of a route, or []."""
    from src.core.api.schema import Schema
    handler = getattr(view, "__self__", None)
    name = getattr(getattr(view, "__func__", view), "__name__", "")
    standard = {"_create_view": ("create_schema", "Body"), "_update_view": ("update_schema", "Body (partial: send only what changes)"),
                "_bulk_create_view": ("bulk_create_schema", "Body: one object, or a list of objects, each:"),
                "_bulk_update_view": ("bulk_update_schema", "Body: one object, or a list of objects, each (carries the key; optional `if_match`):"),
                "_bulk_upsert_view": ("bulk_create_schema", "Body: a list; entries with the key update, entries without create:")}
    if name in standard and handler is not None:
        attr, label = standard[name]
        schema = getattr(handler, attr, None) or getattr(handler, "create_schema" if "create" in attr else "update_schema", None)
        if schema:
            return [(label, field_rows(schema))]
        return []
    out = []
    for n in _parse_body_names(view):
        obj = _globals_of(view).get(n)
        if isinstance(obj, type) and issubclass(obj, Schema):
            out.append((f"Body (`{n}`)", field_rows(obj)))
    return out


def query_params(view, rule, method):
    """[(name, description)] for the query string of a route."""
    handler = getattr(view, "__self__", None)
    name = getattr(getattr(view, "__func__", view), "__name__", "")
    src = _view_source(view)
    out = []
    is_list = name == "_find_view" and "<value>" in rule and ("/list" in rule or rule.endswith("/<field>/<value>"))
    uses_query = "_query()" in src or "ListQuery" in src
    if handler is not None and (is_list or uses_query or name == "_find_view"):
        if name == "_find_view" or uses_query:
            out += [("limit", "page size (default and maximum from the tenant's pagination settings)"), ("cursor", "opaque `next_cursor` of the previous page")]
            if getattr(handler, "searchable", ()):
                out.append(("q", "case-insensitive text search over " + ", ".join(f"`{s}`" for s in handler.searchable)))
            for f in getattr(handler, "filters", ()):
                out.append((f, PARAM_HELP.get(f) or f"exact-match filter on `{f}`"))
            if getattr(handler, "sortable", ()):
                out.append(("sort", "one of " + ", ".join(f"`{s}`" for s in handler.sortable)))
                out.append(("order", "`asc` (default) or `desc`"))
            for f in getattr(handler, "list_params", ()):
                out.append((f, PARAM_HELP.get(f, "handler-specific switch (see the resource notes)")))
    seen = {n for n, _ in out}
    for arg in re.findall(r"request\.args\.get\(\s*[\"']([A-Za-z_][A-Za-z0-9_]*)[\"']", src) + re.findall(r"iso_date_arg\(\s*[\"']([A-Za-z_]+)[\"']", src):
        if arg not in seen:
            out.append((arg, PARAM_HELP.get(arg, "see the route description")))
            seen.add(arg)
    return out


PARAM_HELP = {
    "from": "ISO date `YYYY-MM-DD`, inclusive: only records created on or after it (400 when not a date)",
    "to": "ISO date `YYYY-MM-DD`, inclusive: only records created on or before it (400 when not a date)",
    "delivery_date_from": "ISO date, inclusive: only orders with a delivery date on or after it",
    "delivery_date_to": "ISO date, inclusive: only orders with a delivery date on or before it",
    "delivery_method": "`Delivery` or `Pickup`: only orders of that method",
    "exact": "`true`: an exact match on the looked-up value instead of a contains match (`1`, `true`, `yes`)",
    "include_merged": "`true`: also list clients that were merged into another (hidden by default)",
    "front_visible": "`true` or `false`: only items shown (or hidden) on the storefront",
    "available": "`true` or `false`: only items that can (or cannot) be ordered now (`is_available`)",
    "status": "exact-match filter on `status`",
    "period": "report grouping: `daily`, `weekly`, `monthly` or `yearly` (400 otherwise)",
    "filter_type": "which date window narrows the orders: `day`, `month`, `range`, `hour`, `season`, `trimester`, `semester`, `month_range`, `weekday_last_week` (400 when the value it needs is missing)",
    "filter_value": "the value for `filter_type` (a day `YYYY-MM-DD`, a month number, `a,b` for `month_range`, a season name)",
    "year": "year for `trimester`, `semester`, `month_range` and `season` filters",
    "start": "`YYYY-MM-DD`: start of a `range` filter",
    "end": "`YYYY-MM-DD`: end of a `range` filter",
    "top": "how many entries to return (default 5)",
    "rotation_due": "`true`: only tenants that have a key due for rotation",
    "exp": "Unix time (seconds) at which the token expires: in the future and within the configured maximum lifetime",
    "scope": "`read`, `pay` or `full` (default `read`)",
    "role": "exact-match filter on the user's role",
}


def doc_of(view):
    doc = inspect.getdoc(getattr(view, "__func__", view)) or ""
    return doc.strip()


def response_rows(view, handler_response):
    name = getattr(getattr(view, "__func__", view), "__name__", "")
    if name in ("_find_view", "_create_view", "_update_view", "_delete_view", "_purge_view") and handler_response:
        return field_rows(handler_response)
    return []


def who(method, rule, spec, ecom_routes):
    """(caller text, role) as `check_api_key()` decides it."""
    import quart_app as Q
    from src.config.route_roles import CONSOLE_PUBLIC_ROUTES, NON_STAFF_ROUTES, LOGOUT_ROUTE, min_role, VERSIONS_ROUTE
    key = (method, rule)
    if rule in ("/", "/api/health"):
        return "none (open)", ""
    if key == VERSIONS_ROUTE:
        return "any valid key", ""
    if rule.startswith("/api/platform/"):
        if key in Q.PLATFORM_BOOTSTRAP_ROUTES:
            return "platform key + `X-Platform-Operator` header", ""
        if key in Q.CONSOLE_OPERATOR_ROUTES:
            return "platform key + operator bearer token, or console key + operator bearer token", ""
        return "platform key + operator bearer token", ""
    if key in CONSOLE_PUBLIC_ROUTES:
        return "console key (no session)", ""
    if key == LOGOUT_ROUTE:
        return "console key + bearer token (a dead token still succeeds)", "any"
    role = None if key in NON_STAFF_ROUTES else (spec.role if spec is not None and spec.role else min_role(method, rule))
    parts = []
    if key in Q.STAFF_ONLY_ROUTES:
        parts.append("console key + staff bearer token")
    else:
        if role:
            parts.append(f"tenant admin key, or console key + staff bearer token (role >= {role})")
        else:
            parts.append("tenant admin key (not for staff sessions)")
        if key in ecom_routes:
            parts.append("storefront key")
    return "; ".join(parts), role or ""


# ------------------------------------------------------------------------------------------------ examples

def load_examples():
    if not os.path.exists(EXAMPLES):
        return []
    return json.load(open(EXAMPLES))


def _template_regex(template):
    path = template.split("?")[0]
    path = re.sub(r"\{\{[^}]+\}\}", "\u0000", path)
    pattern = re.escape(path).replace("\u0000", "[^/]+")
    return re.compile("^" + pattern + "$")


def _redact(value, depth=0):
    if isinstance(value, dict):
        out = {}
        for k, v in list(value.items())[:40]:
            out[k] = "<redacted>" if SECRET_KEYS.search(str(k)) and isinstance(v, (str, int)) and v not in ("", None) else _redact(v, depth + 1)
        return out
    if isinstance(value, list):
        return [_redact(v, depth + 1) for v in value[:2]] + (["..."] if len(value) > 2 else [])
    if isinstance(value, str) and len(value) > 160:
        return value[:157] + "..."
    return value


def example_for(method, rule, examples):
    """(request, status, response, note) of the first recorded success of this route, else the first recorded error."""
    rx = re.compile("^" + re.sub(r"<[^>]+>", "[^/]+", re.escape(rule).replace("\\<", "<").replace("\\>", ">")) + "$")
    rx = re.compile("^" + re.sub(r"<[^>]+>", "[^/]+", re.sub(r"\\([<>])", r"\1", re.escape(rule))) + "$")
    matches = [e for e in examples if e["method"] == method and rx.match(e["url"].split("?")[0])]
    good = [e for e in matches if 200 <= e["status"] < 300]
    bad = [e for e in matches if e["status"] >= 400]
    return (good[:1] or [None])[0], (bad[:1] or [None])[0]


def _shrink(value, depth=0):
    """An example small enough to read: lists cut to one entry, deep objects folded, long text cut."""
    if isinstance(value, dict):
        if depth >= 4:
            return "{...}"
        items = list(value.items())
        out = {k: _shrink(v, depth + 1) for k, v in items[:30]}
        if len(items) > 30:
            out["..."] = f"{len(items) - 30} more fields"
        return out
    if isinstance(value, list):
        return [_shrink(v, depth + 1) for v in value[:1]] + (["..."] if len(value) > 1 else [])
    if isinstance(value, str) and len(value) > 100:
        return value[:97] + "..."
    return value


def _json_block(value):
    return "```json\n" + json.dumps(_shrink(_redact(value)), indent=2, ensure_ascii=False, default=str) + "\n```"


# ------------------------------------------------------------------------------------------------ assembly

TITLES = {
    "user_management": ("Staff users, login and sessions", 10), "tenant_management": ("Tenant information (console login page)", 11),
    "client_management": ("Clients", 20), "item_management": ("Items", 21), "category_management": ("Categories", 22),
    "customization_group_management": ("Customization groups (library)", 23), "discount_management": ("Discounts", 24),
    "market_management": ("Markets", 25), "order_management": ("Orders", 30), "preorder_management": ("Preorders (storefront)", 31),
    "invoices_management": ("Invoices", 32), "payment_management": ("Payments", 33), "pay_link_management": ("Pay link (customer payment)", 34),
    "inventory_management": ("Inventory: stock movements", 40), "inventory_count_management": ("Inventory: stock counts", 41),
    "delivery_management": ("Delivery", 50), "order_tracking": ("Order tracking", 51), "notification_management": ("Notifications and inquiries", 52),
    "analytics": ("Analytics and reports", 53), "audit_management": ("Audit log", 60), "platform_tenants": ("Platform: tenants (operators)", 70),
}


def resources():
    """[(blueprint name, title, prefix, [(method, rule, view, spec)])], manifest order first."""
    import quart_app as Q
    from src.core.api.route_registry import RouteRegistry
    app = Q.app
    manifest = RouteRegistry.manifest()
    by_bp = {}
    for r in app.url_map.iter_rules():
        if not (r.rule.startswith("/api") or r.rule == "/") or not _version_free(r.rule):
            continue
        if r.rule.startswith("/static"):
            continue
        bp = r.endpoint.split(".")[0].replace("_legacy", "")
        view = app.view_functions[r.endpoint]
        for m in sorted(r.methods - {"HEAD", "OPTIONS"}):
            by_bp.setdefault(bp, []).append((m, r.rule, view))
    order = sorted(by_bp, key=lambda b: (TITLES.get(b, ("", 99))[1], b))
    misc = [b for b in order if b not in TITLES]
    order = [b for b in order if b in TITLES] + misc
    out = []
    for bp in order:
        if bp not in by_bp:
            continue
        prefix = "/api" + manifest.blueprints[bp] if bp in manifest.blueprints else None
        routes = []
        for m, rule, view in by_bp[bp]:
            routes.append((m, rule, view, RouteRegistry.spec_for(m, rule, "v1")))
        routes.sort(key=lambda t: (t[1], METHODS.index(t[0]) if t[0] in METHODS else 9))
        out.append((bp, TITLES.get(bp, ("Service routes",))[0], prefix, routes))
    # every blueprint without a title (health, versions, root, platform setup) is one section
    merged, rest = [], []
    for item in out:
        (merged if item[0] in TITLES else rest).append(item)
    if rest:
        merged.append(("service_routes", "Service routes", None, [r for it in rest for r in it[3]]))
    return merged


def render_resource(bp, title, prefix, routes, examples, ecom_routes):
    lines = [f"## {title}", ""]
    note = os.path.join(PARTS, "notes", f"{bp}.md")
    if os.path.exists(note):
        lines += [open(note).read().strip(), ""]
    if prefix:
        lines += [f"Mounted at `{prefix}` (`/api/v1{prefix[4:]}` is the same route).", ""]
    groups = {}
    for method, rule, view, spec in routes:
        groups.setdefault((method, id(getattr(view, "__func__", view)), id(getattr(view, "__self__", None))), []).append((method, rule, view, spec))
    for members in groups.values():
        canon = next((m for m in members if m[3] is not None and not m[3].alias_of), members[0])
        others = [m[1] for m in members if m is not canon]
        method, rule, view, spec = canon
        caller, role = who(method, rule, spec, ecom_routes)
        handler = getattr(view, "__self__", None)
        lines += [f"### {method} `{rule}`", ""]
        alias = f" Alias of `{prefix}{spec.alias_of}`." if spec is not None and spec.alias_of and prefix else ""
        doc = doc_of(view)
        if doc:
            lines += [doc, ""]
        lines += [f"- **Who can call it:** {caller}." + alias]
        if others:
            lines.append("- **Same view also at:** " + ", ".join(f"`{o}`" for o in others))
        if spec is not None and spec.operation:
            lines.append(f"- **Operation id:** `{spec.operation}`")
        lines.append("")
        for label, rows in body_schemas(view):
            lines += [f"**{label}**", "", schema_table(rows), ""]
        qp = query_params(view, rule, method)
        if qp:
            lines += ["**Query parameters**", "", "| Parameter | Meaning |", "|---|---|"] + [f"| `{n}` | {d} |" for n, d in qp] + [""]
        resp = response_rows(view, getattr(handler, "response_schema", None) if handler is not None else None)
        if resp:
            lines += ["**Record in the answer (`data`)**", "", "| Field | Type |", "|---|---|"] + [f"| `{n}` | {t} |" for n, t, _r, _d, _n in resp] + [""]
        good, bad = example_for(method, rule, examples)
        for tag, ex in (("Example", good), ("Example error", bad)):
            if ex:
                lines.append(f"**{tag}** (`{ex['status']}`): `{ex['method']} {ex['template'].split('?')[0]}`")
                lines.append("")
                if ex.get("request") is not None:
                    lines += ["Request body:", "", _json_block(ex["request"]), ""]
                if ex.get("response") is not None:
                    lines += ["Answer:", "", _json_block(ex["response"]), ""]
    return "\n".join(lines)


def error_code_table():
    from src.models.constants import ErrorCode
    src = inspect.getsource(ErrorCode)
    rows = []
    for m in re.finditer(r"^\s{4}([A-Z_]+)\s*=\s*\"([A-Z_]+)\"\s*(?:#\s*(.*))?$", src, re.M):
        rows.append((m.group(2), m.group(3) or ""))
    return "| `error_code` | Meaning |\n|---|---|\n" + "\n".join(f"| `{c}` | {t} |" for c, t in rows)


def build():
    import quart_app
    ECOM_ALLOWED_ROUTES = quart_app.ECOM_ALLOWED_ROUTES
    from src.core.api.route_registry import RouteRegistry
    ecom = set(ECOM_ALLOWED_ROUTES) | set(RouteRegistry.ecom_routes())
    examples = load_examples()
    res = resources()
    count = len({(m, r) for _b, _t, _p, routes in res for m, r, _v, _s in routes})
    parts = [open(os.path.join(PARTS, "overview.md")).read().strip().replace("{{ROUTE_COUNT}}", str(count)), ""]
    parts += ["---", "", "# Resource reference", "",
              "Generated from the code by `scripts/build_contract.py`. Resources, in order: " + ", ".join(f"[{t}](#{re.sub(r'[^a-z0-9 -]', '', t.lower()).replace(' ', '-')})" for _b, t, _p, _r in res) + ".", ""]
    for bp, title, prefix, routes in res:
        parts += [render_resource(bp, title, prefix, routes, examples, ecom), ""]
    parts += ["---", "", "# Appendix A: error codes", "", error_code_table(), ""]
    appendix = os.path.join(PARTS, "appendix.md")
    if os.path.exists(appendix):
        parts += ["---", "", open(appendix).read().strip(), ""]
    return "\n".join(parts).rstrip() + "\n"


def main():
    text = build()
    if "--check" in sys.argv:
        current = open(OUT).read() if os.path.exists(OUT) else ""
        if current != text:
            print("API_CONTRACT_V2.md is out of date: run python3 scripts/build_contract.py")
            sys.exit(1)
        print("API_CONTRACT_V2.md is current")
        return
    open(OUT, "w").write(text)
    print(f"wrote {OUT} ({text.count(chr(10))} lines)")


if __name__ == "__main__":
    main()
