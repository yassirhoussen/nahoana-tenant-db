"""
In-memory TTL read cache, one per Lambda container (used by BaseDAO for DAOs
with cacheable = True).

Multi-tenancy (Phase 1 record 1.D14; Phase 3 record P5):
- One dictionary per owner: `{owner: {"<table>:<id>": entry}}`. The owner is
  the tenant_id, or PLATFORM_OWNER for the platform tables. Two tenants'
  records with the same table and ID (or the same discount code, SKU, ...)
  live in different dictionaries, so they can never collide or evict each
  other, and one owner's whole cache can be dropped at once (clear(owner)).
- MAX_ENTRIES_PER_OWNER caps one owner: a tenant with a large catalogue
  evicts only its own entries. MAX_ENTRIES caps the whole cache: when it's
  reached, the least recently used owner's oldest entries go first.
  Eviction is least-recently-used at both levels.
- Expired entries are removed when they're read or when space is needed.
  The TTL is CACHE_TTL_SECONDS unless the caller passes one: BaseDAO passes
  the tenant's settings.cache TTL for tenant tables (seconds, 0 = don't
  cache, or CONTAINER = until the container is recycled or the entry is
  evicted). Platform tables always use CACHE_TTL_SECONDS.
- Values are copied on the way in and on the way out: a caller that changes
  a returned model without saving it can't change what the next request
  (in this container) gets.

A write through the DAO invalidates its entry in this container only; other
warm containers keep their copy until it expires (TTL_SECONDS, default 60 s).
"""
import copy
import time
from collections import OrderedDict

from src.config.config import config

PLATFORM_OWNER = "platform"
CONTAINER = "container"  # ttl value: keep until the container is recycled (or evicted)

# owner -> OrderedDict(key -> (value, expires_at)). Both levels are ordered
# least recently used first.
_stores: "OrderedDict[str, OrderedDict]" = OrderedDict()
_total = 0


def _settings():
    c = config.get("CACHE", {})
    return c.get("TTL_SECONDS", 60), c.get("MAX_ENTRIES", 5000), c.get("MAX_ENTRIES_PER_OWNER", 1000)


def _key(namespace: str, id_: str) -> str:
    return f"{namespace}:{id_}"


def _remove(owner: str, key: str) -> None:
    global _total
    store = _stores.get(owner)
    if store is None or key not in store:
        return
    del store[key]
    _total -= 1
    if not store:
        del _stores[owner]


def _evict_oldest(owner: str) -> None:
    store = _stores.get(owner)
    if store:
        _remove(owner, next(iter(store)))


def _purge_expired(now: float) -> None:
    for owner in list(_stores):
        for key in [k for k, e in _stores[owner].items() if e[1] <= now]:
            _remove(owner, key)


def get(owner: str, namespace: str, id_: str):
    """A copy of the owner's cached value, or None if absent or expired."""
    store = _stores.get(owner)
    if store is None:
        return None
    key = _key(namespace, id_)
    entry = store.get(key)
    if entry is None:
        return None
    if time.monotonic() >= entry[1]:
        _remove(owner, key)
        return None
    store.move_to_end(key)
    _stores.move_to_end(owner)
    return copy.deepcopy(entry[0])


def set(owner: str, namespace: str, id_: str, value, ttl=None) -> None:
    """ttl: seconds, CONTAINER, or None for CACHE_TTL_SECONDS. 0 stores nothing."""
    global _total
    default_ttl, max_entries, max_per_owner = _settings()
    ttl = default_ttl if ttl is None else ttl
    key = _key(namespace, id_)
    _remove(owner, key)
    if ttl == 0:
        return
    now = time.monotonic()
    if len(_stores.get(owner, ())) >= max_per_owner:
        _evict_oldest(owner)
    if _total >= max_entries:
        _purge_expired(now)
        while _total >= max_entries and _stores:
            _evict_oldest(next(iter(_stores)))  # least recently used owner
    store = _stores.setdefault(owner, OrderedDict())
    _stores.move_to_end(owner)
    expires = float("inf") if ttl == CONTAINER else now + ttl
    store[key] = (copy.deepcopy(value), expires)
    _total += 1


def invalidate(owner: str, namespace: str, id_: str) -> None:
    _remove(owner, _key(namespace, id_))


def clear(owner: str = None) -> None:
    """Drop one owner's whole cache, or everything when owner is None."""
    global _total
    if owner is None:
        _stores.clear()
        _total = 0
        return
    store = _stores.pop(owner, None)
    if store:
        _total -= len(store)


def size(owner: str = None) -> int:
    return _total if owner is None else len(_stores.get(owner, ()))
