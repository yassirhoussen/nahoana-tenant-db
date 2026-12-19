"""
Lookups, purge and the manifest's `deletes` (src/core/api/lookup.py, BaseHandler find / purge, RouteRegistry).

Offline, on moto (requirements-dev.txt). Run directly:

    python3 tests/test_lookup.py

A test handler on the Market model (it has list fields: `notes`, `operation_days`) proves what categories
can't: GET /<field>/<value> on array fields (one element, several, exact), cache-first reads, the index
path, declaration errors, and that the manifest's `deletes` must agree with the code.
"""
import asyncio
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, ".")
os.environ.update(
    ENVIRONMENT="production", AWS_REGION="ca-central-1", AWS_DEFAULT_REGION="ca-central-1",
    AWS_ACCESS_KEY_ID="testing", AWS_SECRET_ACCESS_KEY="testing", TABLE_PREFIX="nh_test_",
)

from moto import mock_aws  # noqa: E402

mock = mock_aws()
mock.start()

from quart import Quart  # noqa: E402

from src.business_logic.tenant.db_setup import DbSetup  # noqa: E402
from src.core import base_dao  # noqa: E402
from src.dao.catalog.market_dao import MarketDAO  # noqa: E402
from src.dao.tenant.tenant_dao import TenantDAO  # noqa: E402
from src.exceptions import Conflict, HandlerDeclarationError, RouteManifestError  # noqa: E402
from src.core.base_handler import BaseHandler  # noqa: E402
from src.models.catalog.market import Market  # noqa: E402
from src.models.tenant.tenant import Tenant  # noqa: E402
from src.services import cache as cache_module  # noqa: E402
from src.services.active_sessions import ActiveSessions  # noqa: E402
from src.services.cache import CONTAINER, TTLCache  # noqa: E402
from src.core.api.error_mapper import install_error_mapper  # noqa: E402
from src.core.api.lookup import Lookup, find_all, matches, wanted_values  # noqa: E402
from src.core.api.route_registry import RouteRegistry as rr  # noqa: E402
from src.core.api.schema import Raw, Schema, Str  # noqa: E402
from src.utils.tenant_context import clear_current_tenant, set_current_tenant, tenant_scope  # noqa: E402


# ------------------------------------------------------------------------------------------ the matcher

def check_matcher():
    assert matches("red", "red") and not matches("red", "Red") and not matches("red", "re")
    assert matches(3, "3") and matches(0, "0") and not matches(3, "03")
    assert matches(True, "true") and matches(False, "FALSE") and not matches(True, "false")
    assert not matches(None, "x") and not matches(None, "")
    assert matches("a,b", "a,b"), "a scalar is compared whole: a comma in a name is part of the name"
    tags = ["red", "blue", "green"]
    assert matches(tags, "red") and matches(tags, "green") and not matches(tags, "pink")
    assert matches(tags, "red,blue") and matches(tags, " blue , red ") and matches(tags, "red,blue,green")
    assert not matches(tags, "red,pink"), "every value given must be there"
    assert not matches(tags, "") and not matches(tags, " , ")
    assert matches(tags, "red,blue,green", exact=True) and matches(tags, "green,red,blue", exact=True), "order doesn't matter"
    assert not matches(tags, "red,blue", exact=True) and not matches(tags, "red", exact=True)
    assert matches([1, 3, 5], "3") and matches([1, 3, 5], "5,1") and not matches([1, 3, 5], "2")
    assert matches(("x",), "x") and matches({"x", "y"}, "y,x", exact=True) and not matches([], "x")
    assert wanted_values("a, b,,c ") == {"a", "b", "c"}

    class R:
        def __init__(self, **kw):
            self.__dict__.update(kw)

    rows = [R(n="a", t=["x", "y"]), R(n="b", t=["y"]), R(n="c"), R(n="d", t=[])]
    assert [r.n for r in find_all(rows, "t", "y")] == ["a", "b"]
    assert [r.n for r in find_all(rows, "t", "x,y", exact=True)] == ["a"]
    assert [r.n for r in find_all(rows, "n", "c")] == ["c"] and find_all(rows, "missing", "x") == []
    print("PASS matcher (scalar equality, bool, list: one element / several / exact, missing never matches)")


# ----------------------------------------------------------------------------------- a handler to test

class MarketIn(Schema):
    name = Str(required=True, allow_blank=False, max_length=60)
    status = Str()
    notes = Raw()
    operation_days = Raw()


class MarketPatch(MarketIn):
    partial = True


class MarketOut(Schema):
    market_id = Str()
    name = Str()
    status = Str()
    notes = Raw()
    operation_days = Raw()


class MarketHandler(BaseHandler):
    blueprint_name = "market_management"
    model = Market
    dao = MarketDAO
    create_schema = MarketIn
    update_schema = MarketPatch
    response_schema = MarketOut
    exposes = ("list", "get", "create", "update", "delete", "purge")
    searchable = ("name",)
    filters = ("status",)
    sortable = ("name",)
    default_sort = ("name",)
    lookups = {"name": Lookup(unique=True), "notes": Lookup(), "operation_days": Lookup(), "status": Lookup()}
    resource = "markets"

    def before_purge(self, market):
        if "protected" in (market.notes or []):
            raise Conflict("A protected market can't be purged")


def declare(**changes):
    attrs = dict(blueprint_name="market_management", model=Market, dao=MarketDAO, create_schema=MarketIn,
                 update_schema=MarketPatch, response_schema=MarketOut, lookups={"name": Lookup()})
    attrs.update(changes)
    return type("Declared", (BaseHandler,), attrs)


def check_declarations():
    declare()                                                    # valid
    for changes, text in (
        ({"lookups": {"name": "NameIndex"}}, "must be a Lookup"),
        ({"lookups": {"market_id": Lookup()}}, "is the key"),
        ({"lookups": {"hours": Lookup()}}, "does not show"),                       # on the model, not in the response
        ({"lookups": {"nonsense": Lookup()}}, "does not show"),
        ({"lookups": {"name": Lookup(index="NoSuchIndex")}}, "does not define"),
        ({"exposes": ("find",)}, "non-empty subset"),
        ({"exposes": ("list", "bogus")}, "non-empty subset"),
        ({"exposes": ()}, "non-empty subset"),
        ({"update_schema": dict}, "update_schema"),
        ({"ecom_verbs": ("purge_all",)}, "ecom_verbs"),
    ):
        try:
            declare(**changes)
        except HandlerDeclarationError as e:
            assert text in str(e), (changes, str(e))
        else:
            raise AssertionError(f"accepted {changes}")
    assert declare(lookups={}).verbs() == ("list", "get", "create", "update", "delete", "find"), "get is an alias of find, so find comes with it"
    assert declare(lookups={}, exposes=("list", "create", "update", "delete")).verbs() == ("list", "create", "update", "delete", "find"), "list is an alias of find too"
    assert declare(lookups={}, exposes=("create", "update", "delete")).verbs() == ("create", "update", "delete"), "no list, no get, no lookups: no find route"
    assert declare().verbs()[-1] == "find" and "purge" not in declare().verbs()
    print("PASS declarations (lookups must be Lookups, shown fields, real indexes; exposes/ecom_verbs checked; find comes with lookups, purge is opt-in)")


# -------------------------------------------------------------------------------------------- the app

handler = MarketHandler()
app = Quart("lookup")
install_error_mapper(app)
MANIFEST_RAW = {
    "schema": 1, "versions": {"v1": {"status": "current"}}, "legacy_alias": {"enabled": False},
    "blueprints": {"market_management": "/markets"}, "unmounted": [], "routes": {},
    "cacheable": ["GET /api/markets/<field>/<value>"],
    "deletes": {"DELETE /api/markets/delete/<market_id>": "soft", "DELETE /api/markets/purge/<market_id>": "hard"},
}
MANIFEST = rr.parse(MANIFEST_RAW)
# RouteRegistry.manifest() (which is_cacheable reads) is this one, as the real one is in the app
rr.cache.set(rr.CACHE_OWNER, rr.CACHE_NAMESPACE, str(rr.manifest_path()), MANIFEST)


@app.before_request
async def pick_tenant():
    from quart import request
    set_current_tenant(TenantDAO.get_fresh(request.headers.get("X-Tenant", "a")))


@app.teardown_request
async def clear(exc=None):
    clear_current_tenant()


rr.mount(app, MANIFEST, {"market_management": handler})
BASE = "/api/v1/markets"


async def _open(method, path, json=None, tenant="a"):
    response = await app.test_client().open(path, method=method, json=json, headers={"X-Tenant": tenant})
    return response.status_code, await response.get_json(), response.headers


def call(method, path, json=None, tenant="a"):
    status, body, _ = asyncio.run(_open(method, path, json, tenant))
    assert isinstance(body, dict) and "message" in body and "data" in body, (method, path, status, body)
    return status, body


def header(path, tenant="a"):
    return asyncio.run(_open("GET", path, None, tenant))[2].get("X-Cache")


def names(body):
    return sorted(m["name"] for m in body["data"])


def setup():
    assert not DbSetup.setup_all_tables()["errors"] and not DbSetup.setup_platform_tables()["errors"]
    for tid in ("a", "b"):
        TenantDAO.create(Tenant(tenant_id=tid, name=f"Tenant {tid.upper()}"))
    with tenant_scope(TenantDAO.get("a")):
        for name, notes, days in (("Alpha", ["red", "blue"], [1, 3]), ("Beta", ["red"], [3, 5]), ("Gamma", ["red", "blue", "green"], [1, 3, 5]),
                                  ("Delta", [], []), ("Protected", ["protected"], [2])):
            MarketDAO.save(Market(name=name, notes=notes, operation_days=days, status="active" if name != "Delta" else "inactive"))
    with tenant_scope(TenantDAO.get("b")):
        MarketDAO.save(Market(name="Alpha", notes=["red"], operation_days=[1]))


class Counter:
    def __enter__(self):
        self.real, self.scans, self.queries = (base_dao.scan_table, base_dao.query_by_gsi), 0, 0
        outer = self

        def scan(*a, **k):
            outer.scans += 1
            return outer.real[0](*a, **k)

        def query(*a, **k):
            outer.queries += 1
            return outer.real[1](*a, **k)

        base_dao.scan_table, base_dao.query_by_gsi = scan, query
        return self

    def __exit__(self, *exc):
        base_dao.scan_table, base_dao.query_by_gsi = self.real


class FakeSession:
    token_hash = "fake"
    expires_at = (datetime.now() + timedelta(hours=1)).isoformat(timespec="seconds")


def check_find_on_arrays():
    ActiveSessions.clear()
    assert names(call("GET", f"{BASE}/notes/red")[1]) == ["Alpha", "Beta", "Gamma"], "one element of the array"
    assert names(call("GET", f"{BASE}/notes/red,blue")[1]) == ["Alpha", "Gamma"], "several: all of them must be there"
    assert names(call("GET", f"{BASE}/notes/blue, red")[1]) == ["Alpha", "Gamma"]
    assert names(call("GET", f"{BASE}/notes/red,blue?exact=true")[1]) == ["Alpha"], "exact: the same set"
    assert names(call("GET", f"{BASE}/notes/red,blue,green?exact=true")[1]) == ["Gamma"]
    assert names(call("GET", f"{BASE}/notes/pink")[1]) == [] and call("GET", f"{BASE}/notes/pink")[0] == 200, "no match in a list: an empty page"
    assert names(call("GET", f"{BASE}/operation_days/3")[1]) == ["Alpha", "Beta", "Gamma"], "numbers in the array"
    assert names(call("GET", f"{BASE}/operation_days/1,5")[1]) == ["Gamma"]
    assert names(call("GET", f"{BASE}/status/inactive")[1]) == ["Delta"], "a scalar field that isn't unique: a page"
    status, body = call("GET", f"{BASE}/name/Beta")
    assert status == 200 and body["data"]["name"] == "Beta", "a unique field: one record"
    assert call("GET", f"{BASE}/name/Nobody")[0] == 404
    # options: the list's own
    body = call("GET", f"{BASE}/notes/red?limit=2")[1]
    assert len(body["data"]) == 2 and body["pagination"]["next_cursor"], body["pagination"]
    rest = call("GET", f"{BASE}/notes/red?limit=2&cursor={body['pagination']['next_cursor']}")[1]
    assert names(body) + names(rest) == ["Alpha", "Beta", "Gamma"] and rest["pagination"]["next_cursor"] is None
    assert [m["name"] for m in call("GET", f"{BASE}/notes/red?sort=name&order=desc")[1]["data"]] == ["Gamma", "Beta", "Alpha"]
    assert names(call("GET", f"{BASE}/notes/red?status=active&q=a")[1]) == ["Alpha", "Beta", "Gamma"]
    assert call("GET", f"{BASE}/notes/red?sort=notes")[0] == 400 and call("GET", f"{BASE}/notes/red?junk=1")[0] == 400
    # only declared fields; others are not found
    for field in ("hours", "location", "tenant_id", "created_at", "excluded_dates", "zzz"):
        assert call("GET", f"{BASE}/{field}/x")[0] == 404, field
    one = call("GET", f"{BASE}/name/Beta")[1]["data"]["market_id"]
    assert call("GET", f"{BASE}/id/{one}")[1]["data"]["name"] == "Beta", "/id/ is an alias of find on the key"
    assert call("GET", f"{BASE}/market_id/{one}")[1]["data"]["name"] == "Beta" and call("GET", f"{BASE}/id/nope")[0] == 404
    # tenant isolation
    assert names(call("GET", f"{BASE}/notes/red", tenant="b")[1]) == ["Alpha"], "B's own Alpha only"
    assert call("GET", f"{BASE}/name/Beta", tenant="b")[0] == 404
    print("PASS find on arrays and scalars (one element, several, exact, numbers, unique vs page, options, only declared fields, tenant isolation)")


def check_find_reads_cheaply():
    # no live session: no cache; a field with no index is a scan each time
    ActiveSessions.clear()
    cache_module.default_cache.clear()
    with Counter() as n:
        call("GET", f"{BASE}/notes/red")
        call("GET", f"{BASE}/notes/red")
        assert n.scans == 2 and header(f"{BASE}/notes/red") == "bypass"
    # a live session: the first read loads the list, every later find/list/get is answered from it
    ActiveSessions.note("a", FakeSession())
    cache_module.default_cache.clear()
    with Counter() as n:
        assert header(f"{BASE}/notes/red") == "miss" and n.scans == 1
        assert header(f"{BASE}/notes/red") == "hit" and header(f"{BASE}/operation_days/3") == "hit" and header(f"{BASE}/list") == "hit"
        assert call("GET", f"{BASE}/name/Gamma")[0] == 200 and call("GET", f"{BASE}/name/Nobody")[0] == 404
        market_id = call("GET", f"{BASE}/name/Gamma")[1]["data"]["market_id"]
        assert call("GET", f"{BASE}/id/{market_id}")[0] == 200 and call("GET", f"{BASE}/id/nope")[0] == 404
        assert header(f"{BASE}/id/{market_id}") == "hit", "the /id/ alias is cacheable because find is"
        assert n.scans == 1 and n.queries == 0, f"everything came out of the cached list ({n.scans} scans, {n.queries} queries)"
    ActiveSessions.clear()
    print("PASS reads look in the cached list first (no DB read on a hit, one scan to load it, X-Cache bypass/miss/hit)")


def check_write_through():
    ActiveSessions.note("a", FakeSession())
    cache_module.default_cache.clear()
    owner, ns, key = "a", MarketDAO.model_cls.get_table_name(), MarketDAO.SCAN_CACHE_ID
    call("GET", f"{BASE}/list")
    with Counter() as n:
        status, body = call("POST", f"{BASE}/create", {"name": "Epsilon", "notes": ["red"], "operation_days": [4]})
        assert status == 201
        eid = body["data"]["market_id"]
        assert names(call("GET", f"{BASE}/notes/red")[1]) == ["Alpha", "Beta", "Epsilon", "Gamma"], "created: in the cached list"
        assert call("GET", f"{BASE}/name/Epsilon")[0] == 200
        call("PUT", f"{BASE}/update/{eid}", {"notes": ["blue"], "name": "Epsilon 2"})
        assert names(call("GET", f"{BASE}/notes/red")[1]) == ["Alpha", "Beta", "Gamma"] and names(call("GET", f"{BASE}/notes/blue")[1]) == ["Alpha", "Epsilon 2", "Gamma"]
        assert call("GET", f"{BASE}/name/Epsilon")[0] == 404 and call("GET", f"{BASE}/name/Epsilon%202")[0] == 200
        call("DELETE", f"{BASE}/delete/{eid}")
        assert [m["status"] for m in call("GET", f"{BASE}/list?q=epsilon")[1]["data"]] == ["deleted"], "soft delete: kept, marked"
        assert call("DELETE", f"{BASE}/purge/{eid}")[0] == 200
        assert call("GET", f"{BASE}/list?q=epsilon")[1]["data"] == [] and call("GET", f"{BASE}/id/{eid}")[0] == 404
        assert n.scans == 0, f"no table scan after any of it ({n.scans})"
    # what's cached equals what's stored, field by field
    with tenant_scope(TenantDAO.get("a")):
        stored = {m.market_id: m.to_dict() for m in MarketDAO.scan()}
        cached = {m.market_id: m.to_dict() for m in cache_module.default_cache.get(owner, ns, key)}
    assert stored == {k: v for k, v in cached.items()} and set(stored) == set(cached), "cached list == table"
    # a refused purge changes nothing
    pid = call("GET", f"{BASE}/name/Protected")[1]["data"]["market_id"]
    status, body = call("DELETE", f"{BASE}/purge/{pid}")
    assert status == 409 and "protected" in body["message"].lower() and call("GET", f"{BASE}/id/{pid}")[0] == 200
    # other tenant: untouched
    assert names(call("GET", f"{BASE}/list", tenant="b")[1]) == ["Alpha"]
    ActiveSessions.clear()
    print("PASS write-through (create/update/soft delete/purge keep the cached list and the record's entry right with no scan; cached == stored; a refused purge changes nothing)")


def check_dao_cache_rules():
    ActiveSessions.clear()
    cache_module.default_cache.clear()
    with tenant_scope(TenantDAO.get("a")):
        owner, ns, key = "a", MarketDAO.model_cls.get_table_name(), MarketDAO.SCAN_CACHE_ID
        assert MarketDAO.peek_scan_cache() is None
        loaded = MarketDAO.scan_cached()
        assert len(MarketDAO.peek_scan_cache()) == len(loaded)
        market = Market(name="Cached Direct", notes=["z"])
        MarketDAO.save(market)
        peek = MarketDAO.peek_scan_cache()
        assert market.market_id in {m.market_id for m in peek} and len(peek) == len(loaded) + 1
        assert cache_module.default_cache.get(owner, ns, market.market_id).name == "Cached Direct", "its own entry is set, not just dropped"
        MarketDAO.hard_delete({"market_id": market.market_id})
        assert market.market_id not in {m.market_id for m in MarketDAO.peek_scan_cache()}
        assert cache_module.default_cache.get(owner, ns, market.market_id) is None
        # without a cached list a write creates none (a one-record list would be wrong)
        cache_module.default_cache.clear()
        MarketDAO.save(Market(name="No List Yet"))
        assert MarketDAO.peek_scan_cache() is None
        # a platform table keeps drop-on-write
        from src.dao.tenant.tenant_dao import TenantDAO as T
        assert T.requires_tenant is False
    # TTL 0: nothing is stored
    with tenant_scope(TenantDAO.get("a")):
        record = TenantDAO.get_fresh("a")
        record.settings.cache.markets_ttl = 0
        TenantDAO.save(record)
    with tenant_scope(TenantDAO.get("a")):
        assert MarketDAO.scan_cache_enabled() is False
        MarketDAO.scan_cached()
        zero = Market(name="TTL Zero")
        MarketDAO.save(zero)
        assert MarketDAO.peek_scan_cache() is None and cache_module.default_cache.get("a", MarketDAO.model_cls.get_table_name(), zero.market_id) is None
    with tenant_scope(TenantDAO.get("a")):
        record = TenantDAO.get_fresh("a")
        record.settings.cache.markets_ttl = None
        TenantDAO.save(record)
    # a record of another tenant in a cached list is never served: the barrier raises and drops the entry
    from src.exceptions import TenantMismatchError
    for attempt in ("peek_scan_cache", "scan_cached"):
        with tenant_scope(TenantDAO.get("a")):
            MarketDAO.scan_cached()
            foreign = Market(name="Foreign")
            object.__setattr__(foreign, "tenant_id", "b")        # forged: a real one can't be built for another tenant
            ns = MarketDAO.model_cls.get_table_name()
            assert cache_module.default_cache.mutate("a", ns, MarketDAO.SCAN_CACHE_ID, lambda rows: rows.append(foreign))
            try:
                getattr(MarketDAO, attempt)()
            except TenantMismatchError:
                pass
            else:
                raise AssertionError(f"{attempt} served another tenant's record")
            assert cache_module.default_cache.get("a", ns, MarketDAO.SCAN_CACHE_ID) is None, "and the entry is dropped"
    print("PASS DAO cache rules (own entry set, list patched only if there is one, hard delete removes, TTL 0 stores nothing)")


def check_cache_primitives():
    now = [100.0]
    cache = TTLCache(default_ttl=10, clock=lambda: now[0])
    cache.set("o", "ns", "list", [1, 2], ttl=10)
    now[0] = 108
    assert cache.mutate("o", "ns", "list", lambda rows: rows.append(3)) is True
    assert cache.get("o", "ns", "list") == [1, 2, 3]
    now[0] = 111
    assert cache.get("o", "ns", "list") is None, "mutating didn't extend the expiry (set at 100, ttl 10)"
    assert cache.mutate("o", "ns", "list", lambda rows: rows.append(4)) is False, "nothing to keep in step"
    assert cache.mutate("o", "ns", "never", lambda rows: None) is False and cache.mutate("nobody", "ns", "x", lambda r: None) is False
    cache.set("o", "ns", "keep", {"a": 1}, ttl=CONTAINER)
    cache.mutate("o", "ns", "keep", lambda d: d.update(b=2))
    assert cache.get("o", "ns", "keep") == {"a": 1, "b": 2}
    try:
        cache.mutate("o", "ns", "keep", lambda d: 1 / 0)
    except ZeroDivisionError:
        pass
    else:
        raise AssertionError("the error should propagate")
    assert cache.get("o", "ns", "keep") is None, "a failed change drops the entry rather than leave it half-changed"
    assert cache.size("o") == 0
    print("PASS TTLCache.mutate (in place, expiry kept, False without an entry, a failed change drops it)")


def check_deletes_contract():
    def mount(deletes=None, extra=None, **raw_changes):
        raw = {**MANIFEST_RAW, **raw_changes}
        if deletes is not None:
            raw["deletes"] = deletes
        return rr.mount(Quart("x"), rr.parse(raw), {"market_management": handler})

    mount()                                                      # as in the app: fine
    right = MANIFEST_RAW["deletes"]
    for bad in ({}, {"DELETE /api/markets/delete/<market_id>": "soft"},                                   # purge route not listed
                {**right, "DELETE /api/markets/purge/<market_id>": "soft"},                               # purge labelled soft
                {**right, "DELETE /api/markets/delete/<market_id>": "hard"},                              # delete labelled hard
                {**right, "DELETE /api/markets/remove/<market_id>": "hard"}):                             # a route the code doesn't have
        try:
            mount(deletes=bad)
        except RouteManifestError as e:
            assert "deletes" in str(e), e
        else:
            raise AssertionError(f"accepted {bad}")
    for bad in ({"GET /api/markets/x": "soft"}, {"DELETE /api/markets/x": "gone"}, {"DELETE nothing": "soft"}, ["x"]):
        try:
            rr.parse({**MANIFEST_RAW, "deletes": bad})
        except RouteManifestError:
            pass
        else:
            raise AssertionError(f"parsed {bad}")
    assert handler.delete_modes() == {"/delete/<market_id>": "soft", "/purge/<market_id>": "hard"}
    assert declare(exposes=("list", "get"))().delete_modes() == {}
    # a handler with no delete route needs no entries
    rr.mount(Quart("y"), rr.parse({**MANIFEST_RAW, "deletes": {}}), {"market_management": declare(blueprint_name="market_management", exposes=("list", "get"))()})
    print("PASS deletes contract (manifest must list exactly the handler's delete routes with the right mode; bad entries refused)")


if __name__ == "__main__":
    check_matcher()
    check_declarations()
    setup()
    check_find_on_arrays()
    check_find_reads_cheaply()
    check_write_through()
    check_dao_cache_rules()
    check_cache_primitives()
    check_deletes_contract()
    print("\nAll lookup checks passed.")
