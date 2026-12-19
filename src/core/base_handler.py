"""
BaseHandler: a blueprint that serves the standard routes of one resource from its declarations.
How to write one, and everything it does for you: docs/new/BASE_HANDLER.md.

The model's annotated `__init__` also gives the schemas (src/core/model_helpers/model_schema.py): declare `field_rules` only where a
field needs limits, an enum or a feature; `create_schema`/`update_schema`/`response_schema` only for a different shape.

A resource with no special rules is a class with its model, DAO and schemas:

    class CategoryHandler(BaseHandler):
        blueprint_name = "category_management"       # the key in src/config/route_manifest.json
        model = Category
        dao = CategoryDAO
        field_rules = {"name": Str(required=True, max_length=120)}     # schemas are derived from the model
        searchable = ("name", "description")
        filters = ("status",)
        sortable = ("sort_order", "name")
        default_sort = ("sort_order", "name")
        lookups = {"name": Lookup(index="NameIndex", unique=True)}
        ecom_verbs = ("list",)                       # the storefront key may list

        def build(self, data):                       # a hook: the one category-specific rule
            ...

    category_management = CategoryHandler()          # an NhBlueprint: RouteRegistry finds and mounts it

The standard verbs and their routes (one vocabulary for every resource; `paths` can change a path, not a name).
`update`, `bulk_update` and `bulk_upsert` answer to PUT **and POST** at the same URL, for callers that can't send
PUT or PATCH; `paths` sets the methods of any verb (a tuple, the first is canonical; reads and deletes keep one):

    create  POST   /create                  update  PUT    /update/<id>     (partial: send what changes)
    delete  DELETE /delete/<id>             soft: the record stays, `status` becomes "deleted"
    purge   DELETE /purge/<id>              hard: the record is removed (opt-in; role ADMIN; audited)

Every write is **audited** (src/services/audit.py): create, update and soft delete write a `record_created` /
`record_updated` / `record_deleted` event (what changed, who, when) in the same transaction as the record, purge a
`record_purged` one. `audit_verbs` limits which verbs do it (a handler whose business logic writes a richer event of
its own, like an order cancel, leaves that verb out), `audit_hide` keeps fields out of the event and `audit_mask`
records that a field changed without its values (personal data). An endpoint a handler adds saves through
`save_audited()` to get the same event.
    find    GET    /<field>/<value>         the one read-one/read-some route: the key and every field in `lookups`
    get     GET    /id/<value>              an alias of find with the field fixed to the key (same view, own operation id)
    list    GET    /list                    an alias of find with no field: the same reading, filtering, sorting and paging

and, opt-in through `exposes`, the bulk verbs (one object or an array in, partial success out: an entry that
fails is reported in `errors[]`, the others still go through; at most `BULK_MAX_ENTRIES` entries):

    bulk_create  POST   /bulk-create        entries parsed with `bulk_create_schema` (default: create_schema)
    bulk_update  PUT    /bulk-update        each entry carries the key (and optionally `if_match`); `bulk_update_schema`
    bulk_upsert  PUT    /bulk-upsert        each entry is updated if a record has the same `upsert_key`, else created
    bulk_delete  DELETE /bulk-delete        `{"ids": [...]}` (or an array of ids / objects with the key): soft delete

The schema is a parameter of each bulk method (`bulk_create_records(entries, schema=...)`), defaulting to the
class's, so a handler can bulk-load with a different shape than a single create accepts. Every entry of a
request is parsed before any is written: an entry for a feature the tenant has off refuses the whole request.

Concurrent edits: a single-record answer carries an `ETag` (the record's `updated_at`). `PUT /update/<id>`
with `If-Match: <etag>` is saved only if the record is still at that version, by one conditional write
(412 `VERSION_CONFLICT` otherwise, with the current version in `data`). `require_if_match = True` makes it
mandatory (428 `IF_MATCH_REQUIRED`). Without the header an update works as before (last write wins).

`find` has an alias per lookup field (`/name/<value>` for `lookups = {"name": ...}`): the same view with the
field fixed, published as its own route with the canonical route's role and storefront access unless
`ecom_verbs` says otherwise ("get" for the `/id/` alias, "list" for `/list`, "find" for the rest). The key is
always a lookup. A `Lookup` can add legacy URLs of its own (`aliases`) and restrict its values (`values`).

`exposes` picks the verbs (default: list, get, create, update, delete); each exposed verb has a route
declared as an operation `<resource>.<verb>`. The manifest (`deletes`) states which DELETE route is soft and
which hard, and startup fails if it disagrees with the code (`delete_modes()`).

Each verb reads its request through a schema, which is **required**: a handler that exposes `create` must
declare `create_schema`, one that exposes `update` must declare `update_schema`, and every handler declares
`response_schema`. Declarations are checked when the class is defined, so a missing or inconsistent one stops
startup, not a request.

Reads cost money, so they look in the cheapest place first (see `find_by`, `records`, `cache_state`): the
tenant's cached list (when the manifest marks the route cacheable and the tenant has a live staff session),
then the record's own key, then the field's index, and only then a scan. Writes keep that cache in step
(BaseDAO). Cacheable routes answer with an `X-Cache: hit | miss | bypass` header.

What to override: `records()` (what the list reads), `build(data)` (data -> new model), `apply(record, data)`
(update data onto a record), `mark_deleted(record)`, `before_purge(record)` (raise a `Conflict` to refuse);
or a whole verb (`list_records`, `create_record`, `update_record`, `delete_record`,
`purge_record`, `find_records`; reading by the key is `find_records` on the key). They are not named `get`, `patch` or `delete` because Quart's Blueprint
already has methods of those names. Extra routes are methods decorated with `@endpoint(...)`.

The business rules stay in `src/business_logic/`; this class only shapes requests and responses.
Tenant isolation is the DAO's, as always.
"""
import inspect
from typing import ClassVar

from quart import g, request

from src.config.config import config
from src.exceptions import NhBaseException, HandlerDeclarationError, PreconditionFailed, PreconditionRequired
from src.models.constants import ErrorCode, UserRole
from src.services.active_sessions import ActiveSessions
from src.services import audit
from src.services.audit import AuditType
from src.core.model_helpers import model_schema
from src.core.api.list_query import ListQuery
from src.core.api.lookup import Lookup, find_all
from src.core.api.nh_blueprint import Alias, NhBlueprint
from src.core.api.response import created, error_response, ok
from src.core.api.route_registry import RouteRegistry
from src.core.api.schema import Schema
from src.utils.tenant_context import get_current_tenant_or_none
from src.utils.utils import build_pagination

BULK_VERBS = ("bulk_create", "bulk_update", "bulk_upsert", "bulk_delete")
CRUD_VERBS = ("list", "get", "create", "update", "delete", "purge", "find") + BULK_VERBS
DEFAULT_VERBS = ("list", "get", "create", "update", "delete")      # purge and the bulk verbs are opt-in; find comes with `lookups`
READ_VERBS = ("list", "get", "find")
SOFT, HARD = "soft", "hard"
CACHE_HEADER = "X-Cache"
ETAG_HEADER = "ETag"
HIT, MISS, BYPASS = "hit", "miss", "bypass"

HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
# Verbs that remove or hide data keep exactly one method: the manifest's `deletes` is keyed by it.
SINGLE_METHOD_VERBS = ("delete", "purge", "bulk_delete") + READ_VERBS

# The API's existing URL convention. {id} is the model's key name, e.g. /id/<category_id>.
# A verb's method is one HTTP method, or a tuple of them: the first is the canonical one, the others serve the
# same URL and view for callers that can't send it (some languages, proxies and firewalls drop PUT and PATCH).
# A handler changes them with `paths`, e.g. {"update": (("PATCH", "PUT", "POST"), "/update/<{id}>")}.
DEFAULT_PATHS = {
    "list": ("GET", "/list"),
    "get": ("GET", "/id/<value>"),
    "create": ("POST", "/create"),
    "update": (("PUT", "POST"), "/update/<{id}>"),
    "delete": ("DELETE", "/delete/<{id}>"),
    "purge": ("DELETE", "/purge/<{id}>"),
    "find": ("GET", "/<field>/<value>"),
    "bulk_create": ("POST", "/bulk-create"),
    "bulk_update": (("PUT", "POST"), "/bulk-update"),
    "bulk_upsert": (("PUT", "POST"), "/bulk-upsert"),
    "bulk_delete": ("DELETE", "/bulk-delete"),
}


def endpoint(rule: str, **route_kwargs):
    """
    Mark a method of a BaseHandler as an extra route:

        @endpoint("/bulk-update", methods=["PUT"], operation="categories.bulk_update")
        async def bulk_update(self): ...

    Takes what NhBlueprint.route() takes. `role` defaults to the handler's read role for GET and its
    write role otherwise, so no route is left without one.
    """
    def mark(fn):
        fn.__endpoint__ = (rule, route_kwargs)
        return fn
    return mark


class _Refused(Exception):
    """A bulk request has an entry for a feature the tenant doesn't have: the whole request is refused."""
    def __init__(self, errors):
        super().__init__("feature refused")
        self.errors = errors


class BaseHandler(NhBlueprint):
    # ---- declared by every subclass ------------------------------------------------------------
    blueprint_name: ClassVar[str]                      # the key in route_manifest.json "blueprints"
    model: ClassVar[type]                              # a BaseModel subclass
    dao: ClassVar[type]                                # its BaseDAO subclass
    # The four schemas below are DERIVED from the model unless the handler declares them (src/core/model_helpers/model_schema.py).
    response_schema: ClassVar[type] = None             # how a record leaves the API
    create_schema: ClassVar[type] = None               # what create accepts
    update_schema: ClassVar[type] = None               # what update accepts (partial)
    field_rules: ClassVar[dict] = {}                   # {field: Field} replacing the derived input field, on create/update/bulk
    bulk_update_rules: ClassVar[dict] = {}             # {field: Field} replacing it for bulk-update only
    readonly: ClassVar[tuple] = ()                     # model fields the API never accepts (besides key, tenant_id, created_at, updated_at)
    hidden: ClassVar[tuple] = ()                       # model fields the API never shows (besides tenant_id and secret-looking names)
    show: ClassVar[tuple] = ()                         # secret-looking names (password, token, ...) to show anyway, or extra computed names
    bulk_create_schema: ClassVar[type] = None          # an entry of bulk-create / the create half of bulk-upsert; default: create_schema
    bulk_update_schema: ClassVar[type] = None          # an entry of bulk-update / the update half of bulk-upsert; default: update_schema
    upsert_key: ClassVar[str] = None                   # the unique lookup field bulk-upsert matches on (required for bulk_upsert)
    require_if_match: ClassVar[bool] = False           # update must say which version it is based on (If-Match) or get 428
    audit_verbs: ClassVar[tuple] = ("create", "update", "delete")   # the verbs that write an audit event (purge always does)
    audit_hide: ClassVar[tuple] = ()                   # fields kept out of the audit event
    audit_mask: ClassVar[tuple] = ()                   # fields whose change is recorded without the values (personal data)

    # ---- optional ------------------------------------------------------------------------------
    exposes: ClassVar[tuple] = DEFAULT_VERBS
    paths: ClassVar[dict] = DEFAULT_PATHS
    read_role: ClassVar[str] = UserRole.VIEWER
    write_role: ClassVar[str] = UserRole.MANAGER
    purge_role: ClassVar[str] = UserRole.ADMIN
    verb_roles: ClassVar[dict] = {}                    # {verb: role} where one verb needs another role than read/write/purge (users: list is ADMIN, get is VIEWER)
    ecom_verbs: ClassVar[tuple] = ()                   # verbs the storefront key may call
    searchable: ClassVar[tuple] = ()                   # fields ?q= looks in
    filters: ClassVar[tuple] = ()                      # fields ?<field>=value filters on
    sortable: ClassVar[tuple] = ()                     # fields ?sort= accepts
    default_sort: ClassVar[tuple] = ()                 # fields the list is ordered by
    list_params: ClassVar[tuple] = ()                  # extra query parameters a list accepts that the handler reads itself (?include_merged)
    lookups: ClassVar[dict] = {}                       # field -> Lookup: the fields GET /<field>/<value> may search
    deleted_status: ClassVar[str] = "deleted"          # what the soft delete sets on `status`
    since: ClassVar[str] = "v1"                        # first API version serving the standard routes
    label: ClassVar[str] = None                        # "Category"; defaults to the model's class name
    resource: ClassVar[str] = None                     # "categories"; defaults to the model's table name

    # ----- declaration checks ---------------------------------------------------------------------

    @classmethod
    def verbs(cls) -> tuple:
        """The verbs this handler serves: `exposes`, plus `find` when it declares lookups or exposes `get` or `list`."""
        verbs = tuple(cls.exposes)
        return verbs + ("find",) if (cls.lookups or {"get", "list"} & set(verbs)) and "find" not in verbs else verbs

    @classmethod
    def _derive_schemas(cls) -> None:
        """Fill in every schema the handler didn't declare, from the model (src/core/model_helpers/model_schema.py)."""
        id_field = cls.model.key_schema[0]["AttributeName"]
        try:
            derived = model_schema.derive(cls.model, id_field, readonly=cls.readonly, hidden=cls.hidden, show=cls.show,
                                          field_rules=cls.field_rules, bulk_update_rules=cls.bulk_update_rules)
        except ValueError as e:
            raise HandlerDeclarationError(f"{cls.__name__}: {e}") from None
        for attr, key in (("response_schema", "response"), ("create_schema", "create"), ("update_schema", "update"),
                          ("bulk_update_schema", "bulk_update")):
            current = getattr(cls, attr, None)
            if current is None or getattr(current, "derived", False):       # not declared by a handler: derive it
                setattr(cls, attr, derived[key] if key != "bulk_update" or cls.bulk_update_rules else None)

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if "blueprint_name" not in vars(cls) and not any("blueprint_name" in vars(k) for k in cls.__mro__[1:]):
            return                                     # an abstract intermediate class
        name = cls.__name__

        def need(condition, message):
            if not condition:
                raise HandlerDeclarationError(f"{name}: {message}")

        for attr in ("model", "dao"):
            need(getattr(cls, attr, None) is not None, f"declare `{attr}`")
        cls._derive_schemas()
        need(isinstance(getattr(cls, "response_schema", None), type) and issubclass(cls.response_schema, Schema),
             "declare `response_schema` (a Schema subclass): a record only leaves the API through one")
        need(cls.exposes and set(cls.exposes) <= set(CRUD_VERBS) - {"find"},
             f"`exposes` must be a non-empty subset of {tuple(v for v in CRUD_VERBS if v != 'find')} (`find` comes with `lookups`)")
        verbs = cls.verbs()
        need(set(verbs) <= set(cls.paths), "`paths` has no entry for an exposed verb")
        for verb in verbs:
            methods = cls.paths[verb][0]
            methods = [methods] if isinstance(methods, str) else list(methods)
            need(methods and set(methods) <= set(HTTP_METHODS) and len(set(methods)) == len(methods),
                 f"`paths[{verb!r}]` must name each HTTP method of {HTTP_METHODS} once")
            need(verb not in SINGLE_METHOD_VERBS or len(methods) == 1,
                 f"`{verb}` keeps one method (reads are GET, deletes are DELETE: the manifest's `deletes` is keyed by it)")
        for verb, attr in (("create", "create_schema"), ("update", "update_schema")):
            if verb in verbs:
                schema = getattr(cls, attr, None)
                need(isinstance(schema, type) and issubclass(schema, Schema),
                     f"exposes `{verb}`, so it must declare `{attr}` (a Schema subclass)")
        need(set(cls.ecom_verbs) <= set(verbs), "`ecom_verbs` names a verb that is not exposed")
        need(not set(cls.ecom_verbs) & set(BULK_VERBS), "the bulk verbs can't be opened to the storefront key")
        for verb, schemas in (("bulk_create", ("bulk_create_schema", "create_schema")), ("bulk_update", ("bulk_update_schema", "update_schema")),
                              ("bulk_upsert", ("bulk_create_schema", "create_schema")), ("bulk_upsert", ("bulk_update_schema", "update_schema"))):
            if verb in verbs:
                need(any(isinstance(getattr(cls, a, None), type) and issubclass(getattr(cls, a), Schema) for a in schemas),
                     f"exposes `{verb}`, so it needs `{schemas[0]}` or `{schemas[1]}` (a Schema subclass)")
        if cls.require_if_match:
            need("update" in verbs or "bulk_update" in verbs, "`require_if_match` needs the `update` or `bulk_update` verb")
            need("updated_at" in inspect.signature(cls.model.__init__).parameters, f"`require_if_match` needs {cls.model.__name__}.updated_at (the version)")
        shown = set(cls.response_schema.field_names())
        for attr in ("searchable", "filters", "sortable", "default_sort"):
            unknown = sorted(set(getattr(cls, attr)) - shown)
            need(not unknown, f"`{attr}` names {unknown}, which `response_schema` does not show")
        id_field = cls.model.key_schema[0]["AttributeName"]
        indexes = {i["IndexName"] for i in (getattr(cls.model, "global_secondary_indexes", None) or [])}
        params = set(inspect.signature(cls.model.__init__).parameters)
        for field, lookup in cls.lookups.items():
            need(isinstance(lookup, Lookup), f"lookups[{field!r}] must be a Lookup")
            need(field != id_field, f"`{field}` is the key: the `get` verb already finds by it")
            need(field in shown, f"lookups names {field!r}, which `response_schema` does not show (a lookup would reveal it)")
            need(field in params or hasattr(cls.model, field), f"lookups names {field!r}, which is not a field of {cls.model.__name__}")
            need(all("<value>" in alias for alias in lookup.aliases), f"lookups[{field!r}].aliases must each contain <value>")
            need(lookup.index is None or lookup.index in indexes, f"lookups[{field!r}] names index {lookup.index!r}, which {cls.model.__name__} does not define")

        if "bulk_upsert" in verbs:
            key = cls.upsert_key
            need(key is not None, "exposes `bulk_upsert`, so it must declare `upsert_key` (a unique lookup field)")
            known = {id_field: Lookup(unique=True), **cls.lookups}
            need(key in known and known[key].unique, f"`upsert_key` {key!r} must be the key or a unique lookup")

    # ----- construction ---------------------------------------------------------------------------

    def __init__(self):
        super().__init__(self.blueprint_name, __name__)
        self.id_field = self.model.key_schema[0]["AttributeName"]
        self.label = type(self).label or self.model.__name__
        self.resource = type(self).resource or self.model.base_table_name.lower()
        self._register_standard_routes()
        self._register_endpoints()
        self.after_request(self._tag_cache)
        self.after_request(self._tag_etag)
        if self.dao.cacheable and self.dao.drop_scan_cache not in ActiveSessions.on_idle:
            ActiveSessions.on_idle.append(self.dao.drop_scan_cache)    # the tenant's last session ended: drop its cache

    def _register_standard_routes(self):
        for verb in self.verbs():
            if verb in ("get", "list"):
                continue                                   # served by the find route: aliases of it
            methods, path = self.paths[verb]
            methods = [methods] if isinstance(methods, str) else list(methods)
            role = self._verb_role(verb)
            self.route(path.format(id=self.id_field), methods=methods, role=role,
                       ecom=verb in self.ecom_verbs, operation=f"{self.resource}.{verb}", since=self.since,
                       aliases=self._find_aliases() if verb == "find" else (),
                       )(getattr(self, f"_{verb}_view"))

    def _verb_role(self, verb: str) -> str:
        """The minimum staff role of a verb: `verb_roles`, else purge_role / read_role / write_role."""
        if verb in self.verb_roles:
            return self.verb_roles[verb]
        return self.purge_role if verb == "purge" else self.read_role if verb in READ_VERBS else self.write_role

    def _find_aliases(self) -> list:
        """
        The fixed-argument URLs of the find route: `/list` (no field), `/id/<value>` (the key) and
        `/<field>/<value>` per lookup, plus each lookup's own legacy URLs.
        """
        aliases = []
        if "list" in self.verbs():
            aliases.append(Alias(self.paths["list"][1], {"field": None, "value": None}, ecom="list" in self.ecom_verbs,
                                 operation=f"{self.resource}.list", role=self.verb_roles.get("list")))
        if "get" in self.verbs():
            aliases.append(Alias(self.paths["get"][1], {"field": self.id_field}, ecom="get" in self.ecom_verbs,
                                 operation=f"{self.resource}.get", role=self.verb_roles.get("get")))
        for field, lookup in self.lookups.items():
            for path in (f"/{field}/<value>", *lookup.aliases):
                aliases.append(Alias(path, {"field": field}))
        return aliases

    def all_lookups(self) -> dict:
        """The declared lookups plus the key, which can always be looked up (and is unique)."""
        return {self.id_field: Lookup(unique=True), **self.lookups}

    def _register_endpoints(self):
        for name in dir(type(self)):
            marker = getattr(getattr(type(self), name, None), "__endpoint__", None)
            if marker is None:
                continue
            rule, kwargs = marker
            kwargs = dict(kwargs)
            methods = kwargs.setdefault("methods", ["GET"])
            kwargs.setdefault("role", self.read_role if methods == ["GET"] else self.write_role)
            kwargs.setdefault("operation", f"{self.resource}.{name}")
            kwargs.setdefault("since", self.since)
            self.route(rule, **kwargs)(getattr(self, name))

    def delete_modes(self) -> dict:
        """{route rule relative to the prefix: "soft" | "hard"} for the delete routes this handler serves.
        RouteRegistry checks it against the manifest's `deletes`."""
        modes = {}
        for verb, mode in (("delete", SOFT), ("purge", HARD), ("bulk_delete", SOFT)):
            if verb in self.verbs():
                modes[self.paths[verb][1].format(id=self.id_field)] = mode
        return modes

    # ----- where a read looks ---------------------------------------------------------------------

    def cache_route(self) -> bool:
        """The manifest marks this route cacheable."""
        return bool(request.url_rule) and RouteRegistry.is_cacheable(request.method, request.url_rule.rule)

    def cache_allowed(self) -> bool:
        """A cacheable route, a cacheable DAO with a TTL above 0, and the tenant has a live staff session."""
        tenant = get_current_tenant_or_none()
        if tenant is None or not self.dao.cacheable or not self.cache_route():
            return False
        return self.dao.scan_cache_enabled() and ActiveSessions.has_active(tenant.tenant_id)

    def cache_state(self) -> str | None:
        """What this request's read did: "hit", "miss", "bypass", or None for a route that isn't cacheable."""
        return g.get("cache_state")

    def _note(self, state: str) -> None:
        g.cache_state = state

    def _cached_list(self):
        """The tenant's cached whole list if this request may use it and there is one; notes hit/miss/bypass."""
        if not self.cache_route():
            return None
        if not self.cache_allowed():
            self._note(BYPASS)
            return None
        cached = self.dao.peek_scan_cache()
        self._note(HIT if cached is not None else MISS)
        return cached

    async def _tag_cache(self, response):
        state = g.get("cache_state") if request.url_rule is not None else None
        if state:
            response.headers[CACHE_HEADER] = state
        return response

    async def _tag_etag(self, response):
        etag = g.get("etag") if request.url_rule is not None else None
        if etag:
            response.headers[ETAG_HEADER] = etag
        return response

    def etag_of(self, record) -> str | None:
        """The record's version as an ETag (its `updated_at`, quoted), or None for a model without one."""
        stamp = getattr(record, "updated_at", None)
        return f'"{stamp.isoformat()}"' if stamp else None

    def _tag(self, record):
        """Make the answer carry the record's ETag; returns the record."""
        g.etag = self.etag_of(record)
        return record

    def records(self):
        """
        What the list works from. The tenant's cached list when this route may use it, loading it on a
        miss; otherwise a scan. A handler with an index can return less.
        """
        cached = self._cached_list()
        if cached is not None:
            return cached
        return self.dao.scan_cached() if self.cache_allowed() else self.dao.scan()

    def find_by(self, field: str, value, exact: bool = False) -> list:
        """
        Every record whose `field` matches `value` (see src/core/api/lookup.py: scalar equality; for a list
        field one element or all of several comma-separated ones), reading as little as possible:
          1. the tenant's cached list, if this route may use it and one is there (no DB read; a miss in a
             complete cached list is a real miss);
          2. the record's key (`field` is the id): the DAO's per-record cache, then one GetItem;
          3. the field's index (`lookups[field].index`): a Query, never a Scan;
          4. last resort, `records()` (a scan, cached when allowed).
        """
        cached = self._cached_list()
        if cached is not None:
            return find_all(cached, field, value, exact)
        if field == self.id_field:
            record = self.dao.get({field: value})
            return [record] if record else []
        lookup = self.all_lookups().get(field)
        if lookup is not None and lookup.index:
            return find_all(self.dao.get_by_secondary_key(lookup.index, field, value), field, value, exact)
        return find_all(self.records(), field, value, exact)

    # ----- the standard verbs (override any of them) ----------------------------------------------

    async def list_records(self, query: ListQuery):
        return await self._page(self.records(), query)

    # ----- the audit event of a write -------------------------------------------------------------

    _AUDIT_SKIP = ("created_at", "updated_at")

    def audit_snapshot(self, record) -> dict:
        """What an audit event compares: the record as the API shows it, minus timestamps and `audit_hide`."""
        shown = self.response_schema.dump(record)
        return {k: v for k, v in shown.items() if k not in self._AUDIT_SKIP and k not in self.audit_hide}

    def _audit_event(self, verb: str, event_type: str, record, before: dict = None):
        """The event for one write, or None: the verb isn't audited, or an update changed nothing."""
        if verb not in self.audit_verbs:
            return None
        after = self.audit_snapshot(record)
        changes = []
        for name in sorted(set(before or {}) | set(after)):
            old, new = (before or {}).get(name), after.get(name)
            if old == new:
                continue
            if name in self.audit_mask:
                old, new = (None if old is None else "[hidden]"), (None if new is None else "[hidden]")
            changes.append(audit.change(name, old, new))
        if verb == "update" and not changes:
            return None
        return audit.build(event_type, target_type=self.label.lower(), target_id=getattr(record, self.id_field), changes=changes)

    def save_audited(self, record, verb: str, before: dict = None, expected_stored: str = None):
        """
        Save `record` together with the audit event of `verb` ("create", "update" or "delete") in one
        transaction; `before` is `audit_snapshot()` taken before the change (update only). With
        `expected_stored` the save is conditional (see BaseDAO.save_if_unchanged) and None means it lost.
        The one way every standard verb, and any endpoint a handler adds, writes.
        """
        event = self._audit_event(verb, {"create": AuditType.RECORD_CREATED, "update": AuditType.RECORD_UPDATED,
                                         "delete": AuditType.RECORD_DELETED}[verb], record, before)
        ops = (audit.op(event),) if event else ()
        if expected_stored is not None:
            return self.dao.save_if_unchanged(record, expected_stored, *ops)
        return self.dao.save_with(record, *ops) if ops else self.dao.save(record)

    async def create_record(self, data: dict):
        record = self.build(data)
        self.save_audited(record, "create")
        self._tag(record)
        return await created(self.response_schema.dump(record), f"{self.label} created successfully")

    async def update_record(self, record_id: str, data: dict, expected: str = None):
        """`expected`: the version (ETag) the caller based the change on, or None for last-write-wins."""
        record = self.update_one(record_id, data, expected)
        if record is None:
            return await self._not_found()
        self._tag(record)
        return await ok(self.response_schema.dump(record), f"{self.label} updated successfully")

    def update_one(self, record_id: str, data: dict, expected: str = None):
        """
        Apply `data` to a record and save it; None if there is no such record. With `expected` (an ETag, or
        "*" for "any version, but it must exist") the record is read straight from the table (never the cache)
        and written only if still at that version: `PreconditionFailed` otherwise, carrying the current one.
        `PreconditionRequired` when the handler insists on a version and none was given.
        """
        if expected is None and self.require_if_match:
            raise PreconditionRequired(error_code=ErrorCode.IF_MATCH_REQUIRED)
        if expected is None:
            record = self.dao.get({self.id_field: record_id})
            if not record:
                return None
            before = self.audit_snapshot(record)
            self.apply(record, data)
            self.save_audited(record, "update", before)
            return record
        record = self.dao.get({self.id_field: record_id}, consistent=True)
        if not record:
            return None
        if expected != "*" and expected != self.etag_of(record):
            raise self._version_conflict(record)
        stored = record.updated_at.isoformat()
        before = self.audit_snapshot(record)
        self.apply(record, data)
        if expected == "*":
            self.save_audited(record, "update", before)
            return record
        if self.save_audited(record, "update", before, expected_stored=stored) is None:       # changed between the read and the write
            current = self.dao.get({self.id_field: record_id}, consistent=True)
            raise self._version_conflict(current)
        return record

    def _version_conflict(self, current):
        shown = self.response_schema.dump(current) if current else None
        return PreconditionFailed(f"This {self.label.lower()} was changed by someone else: reload it and try again",
                                  error_code=ErrorCode.VERSION_CONFLICT,
                                  data={"current_etag": self.etag_of(current) if current else None, "current": shown})

    async def delete_record(self, record_id: str):
        """Soft delete: the record stays, marked deleted."""
        record = self.dao.get({self.id_field: record_id})
        if not record:
            return await self._not_found()
        before = self.audit_snapshot(record)
        self.mark_deleted(record)
        self.save_audited(record, "delete", before)
        self._tag(record)
        return await ok(self.response_schema.dump(record), f"{self.label} deleted successfully")

    async def purge_record(self, record_id: str):
        """Hard delete: the record is removed, in one transaction with its audit event."""
        record = self.dao.get({self.id_field: record_id})
        if not record:
            return await self._not_found()
        self.before_purge(record)
        shown = self.response_schema.dump(record)
        event = audit.build(AuditType.RECORD_PURGED, target_type=self.label.lower(), target_id=record_id,
                            changes=[audit.change(name, value, None) for name, value in shown.items()])
        self.dao.hard_delete_with({self.id_field: record_id}, audit.op(event))
        return await ok(shown, f"{self.label} purged")

    async def find_records(self, field: str, value: str, query: ListQuery, exact: bool):
        found = self.find_by(field, value, exact)
        if self.all_lookups()[field].unique:
            if not found:
                return await self._not_found()
            self.check_found(found[0])
            return await ok(self.dump_one(self._tag(found[0])), f"{self.label} retrieved")
        return await self._page(found, query)

    async def _page(self, records, query: ListQuery):
        """The one way a set of records is answered: the query's filters, order and page, as dumped records."""
        page, next_cursor = query.apply(records)
        return await ok([self.response_schema.dump(r) for r in page], f"{self._plural()} retrieved",
                        pagination=build_pagination(query.limit, query.cursor, next_cursor))

    # ----- the bulk verbs: plan every entry, then write; one entry's failure never stops the others -------

    def begin_bulk(self) -> None:
        """Called once at the start of every bulk request: reset anything `build` keeps per batch (a counter)."""
        g.bulk_scope = {}

    def _problem(self, entry, parsed) -> dict:
        return {"entry": entry, "errors": [e.to_dict() for e in parsed.errors]}

    def _split_version(self, entry: dict):
        """(the entry without `if_match`, its expected version as an ETag or None)."""
        entry = dict(entry)
        given = entry.pop("if_match", None)
        return entry, (self._normalize_etag(given) if given not in (None, "") else None)

    @staticmethod
    def _normalize_etag(value: str) -> str:
        value = str(value).strip()
        if value.startswith("W/"):
            value = value[2:]
        return value if value == "*" or value.startswith('"') else f'"{value}"'

    def _parse_all(self, entries, schema, partial=None):
        """[(entry, parsed)] for every entry. Raises `_Refused` when an entry is about a feature the tenant has off."""
        planned = [(e, schema.parse(e, partial=partial)) for e in entries]
        refused = next((p for _, p in planned if p.feature_refused), None)
        if refused:
            raise _Refused(refused.errors)
        return planned

    async def bulk_create_records(self, entries: list, schema=None):
        """Create every valid entry. Returns (created records, errors)."""
        schema = schema or self.bulk_create_schema or self.create_schema
        done, errors = [], []
        planned = self._parse_all(entries, schema)
        self.begin_bulk()
        with self.dao.deferred_stamp():
            for entry, parsed in planned:
                if not parsed.ok:
                    errors.append(self._problem(entry, parsed))
                    continue
                try:
                    record = self.build(parsed.data)
                    self.save_audited(record, "create")
                except NhBaseException as e:
                    errors.append({"entry": entry, "error": e.message})
                    continue
                done.append(record)
        return done, errors

    async def bulk_update_records(self, entries: list, schema=None):
        """
        Update the record each entry names by its key (partial: send what changes). An entry may carry
        `if_match` (an ETag): it is then saved only if the record is still at that version.
        Returns (updated records, errors).
        """
        schema = schema or self.bulk_update_schema or self.update_schema
        done, errors = [], []
        prepared = []
        for entry in entries:
            entry, expected = self._split_version(entry)
            prepared.append((entry, expected))
        planned = self._parse_all([e for e, _ in prepared], schema, partial=True)
        self.begin_bulk()
        with self.dao.deferred_stamp():
            for (entry, parsed), (_, expected) in zip(planned, prepared):
                record_id = entry.get(self.id_field)
                if not record_id:
                    errors.append({"entry": entry, "error": f"{self.id_field} is required"})
                    continue
                if not parsed.ok:
                    errors.append(self._problem(entry, parsed))
                    continue
                try:
                    record = self.update_one(record_id, parsed.data, expected)
                except PreconditionFailed as e:
                    errors.append({self.id_field: record_id, "error": e.message, "error_code": e.error_code,
                                   "current_etag": e.extra["data"]["current_etag"]})
                    continue
                except NhBaseException as e:
                    errors.append({self.id_field: record_id, "error": e.message, "error_code": e.error_code})
                    continue
                if record is None:
                    errors.append({self.id_field: record_id, "error": f"{self.label} not found"})
                    continue
                done.append(record)
        return done, errors

    async def bulk_upsert_records(self, entries: list, create_schema=None, update_schema=None):
        """
        For each entry: the record whose `upsert_key` equals the entry's is updated, none means create. An
        entry without the key is an error. Returns (created records, updated records, errors).
        """
        create_schema = create_schema or self.bulk_create_schema or self.create_schema
        update_schema = update_schema or self.bulk_update_schema or self.update_schema
        key = self.upsert_key
        created_, updated, errors = [], [], []
        plan = []
        for entry in entries:
            entry, expected = self._split_version(entry)
            if entry.get(key) in (None, ""):
                plan.append((entry, None, None, expected, {"entry": entry, "error": f"{key} is required"}))
                continue
            found = self.find_by(key, str(entry[key]))
            parsed = (update_schema.parse(entry, partial=True) if found else create_schema.parse(entry))
            plan.append((entry, found[0] if found else None, parsed, expected, None))
        refused = next((p for _, _, p, _, bad in plan if bad is None and p.feature_refused), None)
        if refused:
            raise _Refused(refused.errors)
        self.begin_bulk()
        with self.dao.deferred_stamp():
            for entry, existing, parsed, expected, bad in plan:
                if bad:
                    errors.append(bad)
                    continue
                if not parsed.ok:
                    errors.append(self._problem(entry, parsed))
                    continue
                try:
                    if existing is None:
                        record = self.build(parsed.data)
                        self.save_audited(record, "create")
                        created_.append(record)
                    else:
                        record = self.update_one(getattr(existing, self.id_field), parsed.data, expected)
                        if record is None:
                            errors.append({"entry": entry, "error": f"{self.label} not found"})
                        else:
                            updated.append(record)
                except NhBaseException as e:
                    errors.append({"entry": entry, "error": e.message, "error_code": e.error_code})
        return created_, updated, errors

    async def bulk_delete_records(self, ids: list):
        """Soft delete each record by key. Returns (deleted records, errors). Already-deleted records are reported, not re-saved."""
        done, errors = [], []
        self.begin_bulk()
        with self.dao.deferred_stamp():
            for record_id in ids:
                record = self.dao.get({self.id_field: record_id}) if isinstance(record_id, str) and record_id else None
                if not record:
                    errors.append({self.id_field: record_id, "error": f"{self.label} not found"})
                    continue
                if getattr(record, "status", None) == self.deleted_status:
                    errors.append({self.id_field: record_id, "error": f"{self.label} is already deleted"})
                    continue
                before = self.audit_snapshot(record)
                self.mark_deleted(record)
                self.save_audited(record, "delete", before)
                done.append(record)
        return done, errors

    def _dump_all(self, records) -> list:
        return [self.response_schema.dump(r) for r in records]

    def _etags(self, *groups) -> dict:
        return {getattr(r, self.id_field): self.etag_of(r) for group in groups for r in group if self.etag_of(r)}

    async def _bulk_entries(self):
        """The body as a list of objects, within the size limit: ([entries], None), or (None, the error response)."""
        body = await self.read_body()
        if body is None or body == [] or body == {}:
            return None, await error_response("No data provided", 400)
        entries = body if isinstance(body, list) else [body]
        if not all(isinstance(e, dict) for e in entries):
            return None, await error_response("Every entry must be an object", 400, error_code=ErrorCode.VALIDATION_FAILED)
        return entries, await self._too_many(entries)

    async def _too_many(self, entries):
        limit = config.get("BULK_MAX_ENTRIES", 200)
        if len(entries) > limit:
            return await error_response(f"Too many entries: at most {limit} per request", 400, error_code=ErrorCode.VALIDATION_FAILED)
        return None

    async def _bulk_create_view(self):
        entries, problem = await self._bulk_entries()
        if problem:
            return problem
        try:
            done, errors = await self.bulk_create_records(entries)
        except _Refused as refused:
            return await self._invalid(refused.errors)
        return await created({"created": self._dump_all(done), "errors": errors, "etags": self._etags(done)},
                             f"{len(done)} {self.resource.replace('_', ' ')} created successfully")

    async def _bulk_update_view(self):
        entries, problem = await self._bulk_entries()
        if problem:
            return problem
        try:
            done, errors = await self.bulk_update_records(entries)
        except _Refused as refused:
            return await self._invalid(refused.errors)
        return await ok({"updated": self._dump_all(done), "errors": errors, "etags": self._etags(done)},
                        f"{len(done)} {self.resource.replace('_', ' ')} updated successfully")

    async def _bulk_upsert_view(self):
        entries, problem = await self._bulk_entries()
        if problem:
            return problem
        try:
            made, updated, errors = await self.bulk_upsert_records(entries)
        except _Refused as refused:
            return await self._invalid(refused.errors)
        return await ok({"created": self._dump_all(made), "updated": self._dump_all(updated), "errors": errors,
                         "etags": self._etags(made, updated)},
                        f"{len(made)} created, {len(updated)} updated")

    async def _bulk_delete_view(self):
        body = await self.read_body()
        ids = body.get("ids") if isinstance(body, dict) else body
        if not isinstance(ids, list) or not ids:
            return await error_response("Send the ids to delete: {\"ids\": [...]}", 400, error_code=ErrorCode.VALIDATION_FAILED)
        ids = [i.get(self.id_field) if isinstance(i, dict) else i for i in ids]
        too_many = await self._too_many(ids)
        if too_many:
            return too_many
        done, errors = await self.bulk_delete_records(ids)
        return await ok({"deleted": self._dump_all(done), "errors": errors}, f"{len(done)} deleted successfully")

    def _if_match(self):
        """The request's If-Match as an ETag (or "*"), None when absent."""
        given = (request.headers.get("If-Match") or "").strip()
        return self._normalize_etag(given) if given else None

    # ----- hooks ----------------------------------------------------------------------------------

    def build(self, data: dict):
        """A new model from validated request data. Override to add defaults or derived values."""
        return self.model.from_dict(data)

    def apply(self, record, data: dict) -> None:
        """Put validated update data onto a loaded record. Only declared, validated fields get here."""
        for name, value in data.items():
            if name != self.id_field:                      # a patch may echo the key; the URL's id is the record's
                setattr(record, name, value)

    def mark_deleted(self, record) -> None:
        """Soft delete: records are kept. Override for models that use a `deleted` flag."""
        record.status = self.deleted_status

    def dump_one(self, record) -> dict:
        """The record as a single-record read answers it. Override to add computed fields (a duplicate hint)."""
        return self.response_schema.dump(record)

    def check_found(self, record) -> None:
        """Called with the one record a unique lookup found, before it is answered; raise an `NhBaseException` (e.g. `Gone`) to refuse."""

    def before_purge(self, record) -> None:
        """Called before a hard delete; raise a `Conflict` (src/exceptions) to refuse, e.g. while it is referenced."""

    # ----- the routes: parse the request, then call the verb ---------------------------------------

    async def _find_view(self, field=None, value=None):
        """
        The one read route. `field` and `value` come from the URL, or are fixed by an alias; `/list` is the
        alias with neither: every record, through the same filters, order and paging.
        """
        lookup = None
        from_query = field is not None and value is None
        if field is not None:
            lookup = self.all_lookups().get(field)
            if lookup is None:
                return await error_response(f"{field!r} is not a field {self.resource} can be looked up by", 404)
            if from_query:          # an alias that fixes the field but not the value (`/lookup?code=X`): the value is `?<field>=`
                value = (request.args.get(field) or "").strip()
                if not value:
                    return await error_response(f"{field} query parameter is required", 400)
            if lookup.values is not None and value not in lookup.values:
                return await error_response(f"Invalid {field}", 400)
        options = {k: v for k, v in request.args.items() if k != "exact" and not (from_query and k == field)} if field is not None else request.args
        query = ListQuery.parse(options, searchable=self.searchable, filters=self.filters,
                                sortable=self.sortable, default_sort=self.default_sort, extra=self.list_params)
        if query.errors:
            return await self._invalid(query.errors)
        if field is None:
            return await self.list_records(query)
        exact = (request.args.get("exact") or "").strip().lower() in ("1", "true", "yes")
        return await self.find_records(field, value, query, exact)

    async def _create_view(self):
        parsed, problem = await self._parse(self.create_schema)
        return problem or await self.create_record(parsed.data)

    async def _update_view(self, **path):
        parsed, problem = await self._parse(self.update_schema, partial=True)
        if problem:
            return problem
        if not parsed.data:
            return await error_response("No data provided", 400)
        return await self.update_record(path[self.id_field], parsed.data, expected=self._if_match())

    async def _delete_view(self, **path):
        return await self.delete_record(path[self.id_field])

    async def _purge_view(self, **path):
        return await self.purge_record(path[self.id_field])

    # ----- helpers --------------------------------------------------------------------------------

    async def read_body(self):
        """The JSON body, or None when it is missing or not valid JSON (same cached call the handlers make)."""
        try:
            return await request.get_json()
        except Exception:  # noqa: BLE001 - invalid JSON is the caller's mistake, answered below
            return None

    async def _parse(self, schema, partial=None):
        """(ParseResult, None), or (None, the error response to return)."""
        body = await self.read_body()
        if body is None:
            return None, await error_response("Invalid JSON payload", 400)
        parsed = schema.parse(body, partial=partial)
        if not parsed.ok:
            return None, await self._invalid(parsed.errors)
        return parsed, None

    async def _invalid(self, errors):
        refused = [e for e in errors if e.code == "FEATURE_DISABLED"]
        if refused and len(refused) == len(errors):
            return await error_response(refused[0].message.capitalize(), 403, error_code=ErrorCode.FEATURE_DISABLED,
                                        data={"errors": [e.to_dict() for e in errors]})
        return await error_response("The request does not fit this resource", 400, error_code=ErrorCode.VALIDATION_FAILED,
                                    data={"errors": [e.to_dict() for e in errors]})

    async def _not_found(self):
        return await error_response(f"{self.label} not found", 404)

    def _plural(self) -> str:
        return self.resource.replace("_", " ").capitalize()
