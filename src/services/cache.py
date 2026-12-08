"""
In-memory TTL read cache, one per Lambda container (used by BaseDAO for DAOs
with cacheable = True).

Multi-tenancy (Phase 1 record, 1.D14):
- Keys are "<physical table name>:<primary key>". Table names carry the
  tenant's prefix, so two tenants never share an entry.
- Every entry belongs to an owner: the tenant_id, or "platform" for the
  platform tables. MAX_ENTRIES_PER_OWNER caps one owner, so a tenant with a
  large catalogue evicts only its own entries; MAX_ENTRIES caps the whole
  cache. Eviction is least-recently-used.
- Expired entries are removed when they're read or when space is needed.
  The TTL is CACHE_TTL_SECONDS unless the caller passes one: BaseDAO passes
  the tenant's settings.cache TTL for its own tables (seconds, 0 = don't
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

# key -> (value, expires_at, owner). Order = least recently used first.
_store: "OrderedDict[str, tuple]" = OrderedDict()
_owner_counts: dict = {}


def _settings():
    c = config.get("CACHE", {})
    return c.get("TTL_SECONDS", 60), c.get("MAX_ENTRIES", 5000), c.get("MAX_ENTRIES_PER_OWNER", 1000)


def _key(namespace: str, id_: str) -> str:
    return f"{namespace}:{id_}"


def _remove(key: str) -> None:
    entry = _store.pop(key, None)
    if entry is not None:
        owner = entry[2]
        _owner_counts[owner] -= 1
        if _owner_counts[owner] <= 0:
            del _owner_counts[owner]


def _evict_oldest(owner=None) -> None:
    """Drop the least recently used entry (of `owner` when given)."""
    for key, entry in _store.items():
        if owner is None or entry[2] == owner:
            _remove(key)
            return


def _purge_expired(now: float) -> None:
    for key in [k for k, e in _store.items() if e[1] <= now]:
        _remove(key)


def get(namespace: str, id_: str):
    """A copy of the cached value, or None if absent or expired."""
    key = _key(namespace, id_)
    entry = _store.get(key)
    if entry is None:
        return None
    if time.monotonic() >= entry[1]:
        _remove(key)
        return None
    _store.move_to_end(key)
    return copy.deepcopy(entry[0])


CONTAINER = "container"  # ttl value: keep until the container is recycled (or evicted)


def set(namespace: str, id_: str, value, owner: str = PLATFORM_OWNER, ttl=None) -> None:
    """ttl: seconds, CONTAINER, or None for CACHE_TTL_SECONDS. 0 stores nothing."""
    default_ttl, max_entries, max_per_owner = _settings()
    ttl = default_ttl if ttl is None else ttl
    if ttl == 0:
        invalidate(namespace, id_)
        return
    now = time.monotonic()
    key = _key(namespace, id_)
    _remove(key)
    if _owner_counts.get(owner, 0) >= max_per_owner:
        _evict_oldest(owner)
    if len(_store) >= max_entries:
        _purge_expired(now)
        while len(_store) >= max_entries:
            _evict_oldest()
    expires = float("inf") if ttl == CONTAINER else now + ttl
    _store[key] = (copy.deepcopy(value), expires, owner)
    _owner_counts[owner] = _owner_counts.get(owner, 0) + 1


def invalidate(namespace: str, id_: str) -> None:
    _remove(_key(namespace, id_))


def clear() -> None:
    _store.clear()
    _owner_counts.clear()


def size(owner=None) -> int:
    return len(_store) if owner is None else _owner_counts.get(owner, 0)
