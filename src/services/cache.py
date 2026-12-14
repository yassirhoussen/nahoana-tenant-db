"""
In-memory TTL cache, one per Lambda container.

`TTLCache` is the reusable class: make one wherever something is read often
and changes rarely (BaseDAO's records, the route manifest, anything else in a
container). Each instance keeps its own entries and limits.

    cache = TTLCache(default_ttl=30, max_entries=500)
    cache.set("owner", "namespace", "key", value)
    value = cache.get("owner", "namespace", "key")                    # None when absent or expired
    value = cache.get_or_load("owner", "namespace", "key", loader)    # loads and stores on a miss

The module-level functions (`get`, `set`, `invalidate`, `clear`, `size`) are
the container-wide default instance, `default_cache`, which BaseDAO uses for
DAOs with cacheable = True. Their signatures are unchanged.

Multi-tenancy (Phase 1 record 1.D14; Phase 3 record P5):
- One dictionary per owner: `{owner: {"<namespace>:<id>": entry}}`. The owner
  is the tenant_id, or PLATFORM_OWNER for platform data. Two tenants' records
  with the same table and ID (or the same discount code, SKU, ...) live in
  different dictionaries, so they can never collide or evict each other, and
  one owner's whole cache can be dropped at once (clear(owner)).
- `max_per_owner` caps one owner: a tenant with a large catalogue evicts only
  its own entries. `max_entries` caps the whole cache: when it's reached, the
  least recently used owner's oldest entries go first. Eviction is
  least-recently-used at both levels.
- Expired entries are removed when they're read or when space is needed. The
  TTL is the instance's default_ttl unless the caller passes one: BaseDAO
  passes the tenant's settings.cache TTL for tenant tables (seconds, 0 =
  don't cache, or CONTAINER = until the container is recycled or the entry is
  evicted). Platform tables always use the default.
- Values are copied on the way in and on the way out (copy_values=True, the
  default): a caller that changes a returned model without saving it can't
  change what the next request (in this container) gets. Pass
  copy_values=False only for immutable values (frozen dataclasses, strings),
  where copying every read is pure cost.

A write through the DAO invalidates its entry in this container only; other
warm containers keep their copy until it expires (default 60 s).

One Lambda container handles one request at a time and Quart runs on one
event loop, so the cache takes no locks.
"""
import copy
import time
from collections import OrderedDict
from typing import Callable

from src.config.config import config

PLATFORM_OWNER = "platform"
CONTAINER = "container"  # ttl value: keep until the container is recycled (or evicted)


class TTLCache:
    def __init__(self, *, default_ttl=60, max_entries=5000, max_per_owner=1000, copy_values=True,
                 clock: Callable[[], float] = time.monotonic, settings: Callable[[], tuple] = None):
        """
        default_ttl: seconds, or CONTAINER.
        settings: optional callable returning (default_ttl, max_entries, max_per_owner), read on every
            use, so limits that come from configuration follow it. Overrides the three arguments.
        clock: a monotonic clock; tests pass a fake one.
        """
        self._defaults = (default_ttl, max_entries, max_per_owner)
        self._settings = settings
        self._copy_values = copy_values
        self._clock = clock
        # owner -> OrderedDict(key -> (value, expires_at)). Both levels are ordered least recently used first.
        self._stores: "OrderedDict[str, OrderedDict]" = OrderedDict()
        self._total = 0

    # ----- reading and writing ---------------------------------------------------------------

    def get(self, owner: str, namespace: str, id_: str):
        """The owner's cached value (a copy unless copy_values=False), or None if absent or expired."""
        store = self._stores.get(owner)
        if store is None:
            return None
        key = self._key(namespace, id_)
        entry = store.get(key)
        if entry is None:
            return None
        if self._clock() >= entry[1]:
            self._remove(owner, key)
            return None
        store.move_to_end(key)
        self._stores.move_to_end(owner)
        return self._out(entry[0])

    def set(self, owner: str, namespace: str, id_: str, value, ttl=None) -> None:
        """ttl: seconds, CONTAINER, or None for the instance default. 0 stores nothing."""
        default_ttl, max_entries, max_per_owner = self._limits()
        ttl = default_ttl if ttl is None else ttl
        key = self._key(namespace, id_)
        self._remove(owner, key)
        if ttl == 0:
            return
        now = self._clock()
        if len(self._stores.get(owner, ())) >= max_per_owner:
            self._evict_oldest(owner)
        if self._total >= max_entries:
            self._purge_expired(now)
            while self._total >= max_entries and self._stores:
                self._evict_oldest(next(iter(self._stores)))  # least recently used owner
        store = self._stores.setdefault(owner, OrderedDict())
        self._stores.move_to_end(owner)
        expires = float("inf") if ttl == CONTAINER else now + ttl
        store[key] = (self._out(value), expires)
        self._total += 1

    def get_or_load(self, owner: str, namespace: str, id_: str, loader: Callable[[], object], ttl=None):
        """The cached value, or `loader()` stored and returned on a miss. A loader result of None is not stored."""
        value = self.get(owner, namespace, id_)
        if value is None:
            value = loader()
            if value is not None:
                self.set(owner, namespace, id_, value, ttl=ttl)
        return value

    def mutate(self, owner: str, namespace: str, id_: str, change: Callable[[object], None]) -> bool:
        """
        Change a cached value in place (no copy in or out) and keep its expiry: for keeping a cached
        collection in step with a write. Returns False when there is no live entry (nothing to keep in
        step). If `change` raises, the entry is dropped (never left half-changed) and the error re-raised.
        """
        store = self._stores.get(owner)
        key = self._key(namespace, id_)
        entry = store.get(key) if store is not None else None
        if entry is None:
            return False
        if self._clock() >= entry[1]:
            self._remove(owner, key)
            return False
        try:
            change(entry[0])
        except Exception:
            self._remove(owner, key)
            raise
        return True

    def invalidate(self, owner: str, namespace: str, id_: str) -> None:
        self._remove(owner, self._key(namespace, id_))

    def invalidate_namespace(self, owner: str, namespace: str) -> None:
        """Drop everything one owner has cached under `namespace` (e.g. every cached record and the cached list of one table)."""
        store = self._stores.get(owner)
        if store:
            for key in [k for k in store if k.startswith(f"{namespace}:")]:
                self._remove(owner, key)

    def clear(self, owner: str = None) -> None:
        """Drop one owner's whole cache, or everything when owner is None."""
        if owner is None:
            self._stores.clear()
            self._total = 0
            return
        store = self._stores.pop(owner, None)
        if store:
            self._total -= len(store)

    def size(self, owner: str = None) -> int:
        return self._total if owner is None else len(self._stores.get(owner, ()))

    # ----- internals -------------------------------------------------------------------------

    def _limits(self):
        return self._settings() if self._settings else self._defaults

    def _out(self, value):
        return copy.deepcopy(value) if self._copy_values else value

    @staticmethod
    def _key(namespace: str, id_: str) -> str:
        return f"{namespace}:{id_}"

    def _remove(self, owner: str, key: str) -> None:
        store = self._stores.get(owner)
        if store is None or key not in store:
            return
        del store[key]
        self._total -= 1
        if not store:
            del self._stores[owner]

    def _evict_oldest(self, owner: str) -> None:
        store = self._stores.get(owner)
        if store:
            self._remove(owner, next(iter(store)))

    def _purge_expired(self, now: float) -> None:
        for owner in list(self._stores):
            for key in [k for k, e in self._stores[owner].items() if e[1] <= now]:
                self._remove(owner, key)


def _config_limits():
    c = config.get("CACHE", {})
    return c.get("TTL_SECONDS", 60), c.get("MAX_ENTRIES", 5000), c.get("MAX_ENTRIES_PER_OWNER", 1000)


# The container-wide cache BaseDAO uses; its limits come from config["CACHE"].
default_cache = TTLCache(settings=_config_limits)


def get(owner: str, namespace: str, id_: str):
    return default_cache.get(owner, namespace, id_)


def set(owner: str, namespace: str, id_: str, value, ttl=None) -> None:  # noqa: A001
    default_cache.set(owner, namespace, id_, value, ttl=ttl)


def invalidate(owner: str, namespace: str, id_: str) -> None:
    default_cache.invalidate(owner, namespace, id_)


def invalidate_namespace(owner: str, namespace: str) -> None:
    default_cache.invalidate_namespace(owner, namespace)


def mutate(owner: str, namespace: str, id_: str, change) -> bool:
    return default_cache.mutate(owner, namespace, id_, change)


def clear(owner: str = None) -> None:
    default_cache.clear(owner)


def size(owner: str = None) -> int:
    return default_cache.size(owner)
