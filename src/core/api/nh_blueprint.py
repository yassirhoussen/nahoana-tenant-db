"""NhBlueprint: a quart Blueprint whose routes can also declare their contract."""
import re
from dataclasses import dataclass, field, replace
from functools import wraps
from quart import Blueprint, request

VERSION_PREFIX = re.compile(r"^/api/v\d+/")


def normalize(rule):
    """/api/v2/categories/list -> /api/categories/list (what the role tables are keyed by)."""
    return VERSION_PREFIX.sub("/api/", rule, count=1)


@dataclass(frozen=True)
class RouteSpec:
    operation: str                       # stable name: "categories.update"
    method: str
    rule: str                            # relative to the blueprint prefix
    role: str | None = None              # minimum staff role; None = not set (falls back to the old table)
    ecom: bool = False                   # callable with the storefront key
    fields: tuple | None = None          # allowed body fields; None = not checked
    many: bool = False                   # body may be a list of objects
    since: str = "v1"
    until: str | None = None             # first version that no longer serves it
    alias_of: str | None = None          # for an alias: the canonical route's rule (relative, like `rule`)


@dataclass(frozen=True)
class Alias:
    """
    Another URL for the same view, with some of its arguments fixed:

        @bp.route("/<field>/<value>", aliases=[Alias("/name/<value>", {"field": "name"})])

    It shares the view, version, role (unless `role` is given) and (unless `ecom` is given) storefront access of the canonical route,
    and its operation id unless `operation` is given. It is published as its own route (the role tables and
    the storefront allow-list are keyed by route) with `alias_of` naming the canonical one.
    """
    rule: str
    defaults: dict = field(default_factory=dict)
    ecom: bool | None = None
    operation: str | None = None
    role: str | None = None              # its own minimum staff role; None = the canonical route's


class NhBlueprint(Blueprint):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.specs: list[RouteSpec] = []

    # ---- the one extension point: same call as Blueprint.route, extra keywords ----
    def route(self, rule, *, role=None, ecom=False, fields=None, many=False,
              operation=None, since="v1", until=None, aliases=(), **options):
        quart_route = super().route

        def decorator(view):
            wrapped = _check_fields(view, fields, many) if fields is not None else view
            methods = options.get("methods", ["GET"])
            op = operation or f"{self.name}.{view.__name__}"
            allowed = tuple(fields) if fields else None

            def declare(path, spec_ecom, spec_op, alias_of=None, spec_role=role):
                for method in methods:
                    if any(s.method == method and s.rule == path for s in self.specs):
                        raise ValueError(f"{self.name}: {method} {path} is declared twice")
                    self.specs.append(RouteSpec(spec_op, method, path, spec_role, spec_ecom, allowed, many, since, until, alias_of))

            declare(rule, ecom, op)
            registered = quart_route(rule, **options)(wrapped)
            base = options.get("endpoint") or view.__name__
            for i, alias in enumerate(aliases):
                declare(alias.rule, ecom if alias.ecom is None else alias.ecom, alias.operation or op, alias_of=rule,
                        spec_role=alias.role or role)
                self.add_url_rule(alias.rule, endpoint=f"{base}_alias{i}", view_func=wrapped, methods=methods,
                                  defaults=dict(alias.defaults))
            return registered

        return decorator

    # ---- when the app registers us, publish our specs under their full, version-less rule ----
    def register(self, app, options):
        super().register(app, options)
        prefix = options.get("url_prefix") or self.url_prefix or ""
        table = app.extensions.setdefault("nh_routes", {})
        for spec in self.specs:
            table[(spec.method, normalize(prefix + spec.rule))] = spec

    # ---- added: hand the declared routes to RouteRegistry (RouteRegistry.mount() calls this) ----
    def publish_specs(self, version, url_prefix, manifest=None):
        """
        Publish this blueprint's declared routes to RouteRegistry for one mounted version, so the
        access checks can look a route up with RouteRegistry.spec_for(method, rule). Only routes
        live in `version` (since/until) are published, and a route that names a version the
        manifest doesn't list stops startup.
        """
        from src.core.api.route_registry import RouteRegistry   # imported here: route_registry imports this module

        for spec in self.specs:
            RouteRegistry.check_versions(spec.since, spec.until, manifest)
            if RouteRegistry.serves(spec, version):
                if spec.alias_of:       # published with the canonical route's full rule, like its own
                    spec = replace(spec, alias_of=normalize(url_prefix + spec.alias_of))
                RouteRegistry.publish(version, spec.method, url_prefix + spec.rule, spec)


def _check_fields(view, allowed, many):
    allowed = set(allowed)

    @wraps(view)
    async def checked(*args, **kwargs):
        body = await request.get_json(silent=True)
        entries = body if isinstance(body, list) and many else [body] if isinstance(body, dict) else []
        unknown = sorted({k for e in entries if isinstance(e, dict) for k in e} - allowed)
        if unknown:
            return {"message": f"Unknown field(s): {', '.join(unknown)}", "data": None}, 400
        return await view(*args, **kwargs)

    return checked
