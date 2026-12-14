"""
TTLCache (src/services/cache.py): the in-memory cache every part of the app can reuse.

Offline. Run directly:

    python3 tests/test_cache.py

Covers: expiry, CONTAINER and zero TTLs, the instance default, per-owner isolation
and eviction, global eviction by least recently used owner, copy-on-read (and
copy_values=False), get_or_load, and the module-level default instance BaseDAO uses.
"""
import os
import sys

sys.path.insert(0, ".")
os.environ.update(ENVIRONMENT="production", AWS_REGION="ca-central-1", AWS_DEFAULT_REGION="ca-central-1", TABLE_PREFIX="nh_test_")

from src.services import cache as module_cache  # noqa: E402
from src.services.cache import CONTAINER, PLATFORM_OWNER, TTLCache  # noqa: E402


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def make(**kw):
    clock = Clock()
    return TTLCache(clock=clock, **kw), clock


def check_expiry_and_ttls():
    c, clock = make(default_ttl=10)
    c.set("a", "ns", "1", {"x": 1})
    assert c.get("a", "ns", "1") == {"x": 1}
    clock.now += 9.9
    assert c.get("a", "ns", "1") == {"x": 1}, "still live just before the TTL"
    clock.now += 0.2
    assert c.get("a", "ns", "1") is None and c.size() == 0, "expired entry is gone"

    c.set("a", "ns", "2", "v", ttl=2)                      # per-call TTL beats the default
    clock.now += 3
    assert c.get("a", "ns", "2") is None
    c.set("a", "ns", "3", "v", ttl=0)                      # 0 stores nothing
    assert c.get("a", "ns", "3") is None and c.size() == 0
    c.set("a", "ns", "4", "v", ttl=CONTAINER)               # kept until the container goes
    clock.now += 10 ** 9
    assert c.get("a", "ns", "4") == "v"
    forever, clock2 = make(default_ttl=CONTAINER)           # CONTAINER as the instance default
    forever.set("a", "ns", "5", "v")
    clock2.now += 10 ** 9
    assert forever.get("a", "ns", "5") == "v"
    c.set("a", "ns", "1", "old", ttl=5)                     # overwrite, then zero removes it
    c.set("a", "ns", "1", "new", ttl=0)
    assert c.get("a", "ns", "1") is None
    print("PASS expiry, per-call TTL, 0, CONTAINER and a CONTAINER default")


def check_owner_isolation():
    c, _ = make(default_ttl=60)
    c.set("a", "Orders", "1", "tenant a")
    c.set("b", "Orders", "1", "tenant b")
    assert c.get("a", "Orders", "1") == "tenant a" and c.get("b", "Orders", "1") == "tenant b"
    c.invalidate("a", "Orders", "1")
    assert c.get("a", "Orders", "1") is None and c.get("b", "Orders", "1") == "tenant b"
    c.set("a", "Orders", "2", "x")
    assert c.size("a") == 1 and c.size("b") == 1 and c.size() == 2
    c.clear("a")
    assert c.size("a") == 0 and c.get("b", "Orders", "1") == "tenant b", "clearing one owner leaves the other"
    c.clear()
    assert c.size() == 0
    print("PASS owners never collide; invalidate and clear(owner) touch only that owner")


def check_eviction():
    c, clock = make(default_ttl=60, max_entries=100, max_per_owner=3)
    for i in range(5):
        c.set("big", "ns", str(i), i)
    c.set("small", "ns", "0", "kept")
    assert c.size("big") == 3 and c.get("big", "ns", "0") is None and c.get("big", "ns", "4") == 4, "oldest of the owner goes"
    assert c.get("small", "ns", "0") == "kept", "another owner is not evicted"

    c.get("big", "ns", "2")                                  # touching an entry makes it the newest
    c.set("big", "ns", "9", 9)
    assert c.get("big", "ns", "2") == 2 and c.get("big", "ns", "3") is None, "least recently used goes first"

    g, _ = make(default_ttl=60, max_entries=3, max_per_owner=10)
    g.set("a", "ns", "1", 1)
    g.set("b", "ns", "1", 1)
    g.set("c", "ns", "1", 1)
    g.get("a", "ns", "1")                                    # a is now more recent than b
    g.set("d", "ns", "1", 1)
    assert g.size() == 3 and g.get("b", "ns", "1") is None, "the least recently used owner is evicted first"

    e, clk = make(default_ttl=5, max_entries=2, max_per_owner=10)
    e.set("a", "ns", "1", 1)
    e.set("a", "ns", "2", 2)
    clk.now += 6
    e.set("b", "ns", "1", 1)                                 # full: expired entries are purged before evicting live ones
    assert e.size() == 1 and e.get("b", "ns", "1") == 1
    print("PASS per-owner and global least-recently-used eviction, expired entries purged first")


def check_copies():
    c, _ = make(default_ttl=60)
    original = {"items": [1, 2]}
    c.set("a", "ns", "1", original)
    original["items"].append(99)                             # changing the caller's object after the fact
    got = c.get("a", "ns", "1")
    assert got == {"items": [1, 2]}
    got["items"].append(7)                                    # changing a returned value
    assert c.get("a", "ns", "1") == {"items": [1, 2]}, "a returned value is a copy"

    shared, _ = make(default_ttl=60, copy_values=False)
    frozen = ("immutable", 1)
    shared.set("a", "ns", "1", frozen)
    assert shared.get("a", "ns", "1") is frozen, "copy_values=False hands out the same object"
    print("PASS values are copied in and out; copy_values=False shares the object")


def check_get_or_load():
    c, clock = make(default_ttl=10)
    calls = []

    def loader():
        calls.append(1)
        return {"loaded": len(calls)}

    assert c.get_or_load("a", "ns", "k", loader) == {"loaded": 1}
    assert c.get_or_load("a", "ns", "k", loader) == {"loaded": 1} and len(calls) == 1, "second call is a hit"
    clock.now += 11
    assert c.get_or_load("a", "ns", "k", loader) == {"loaded": 2} and len(calls) == 2, "reloaded after expiry"
    none_calls = []
    assert c.get_or_load("a", "ns", "none", lambda: none_calls.append(1)) is None
    assert c.get_or_load("a", "ns", "none", lambda: none_calls.append(1)) is None and len(none_calls) == 2, "None is not cached"
    c.get_or_load("a", "ns", "zero", loader, ttl=0)
    assert c.size("a") == 1 + 0, "ttl=0 through get_or_load stores nothing"
    print("PASS get_or_load loads once, reloads after expiry, never caches None")


def check_settings_follow_config():
    limits = [60, 100, 100]
    c, _ = make(settings=lambda: tuple(limits))
    c.set("a", "ns", "1", 1)
    limits[2] = 1                                            # the callable is read on every set
    c.set("a", "ns", "2", 2)
    assert c.size("a") == 1 and c.get("a", "ns", "2") == 2
    print("PASS limits from a settings callable are read on every use")


def check_module_default_instance():
    module_cache.clear()
    module_cache.set("t1", "Items", "1", {"v": 1})
    assert module_cache.get("t1", "Items", "1") == {"v": 1}
    assert module_cache.default_cache.get("t1", "Items", "1") == {"v": 1}, "functions use default_cache"
    assert module_cache.size("t1") == 1 and module_cache.size() >= 1
    module_cache.invalidate("t1", "Items", "1")
    assert module_cache.get("t1", "Items", "1") is None
    module_cache.set("t1", "Items", "2", 2)
    module_cache.set("t2", "Items", "2", 2)
    module_cache.clear("t1")
    assert module_cache.size("t1") == 0 and module_cache.size("t2") == 1
    module_cache.clear()
    assert module_cache.size() == 0 and PLATFORM_OWNER == "platform"
    print("PASS the module-level functions are the default instance (what BaseDAO uses)")


if __name__ == "__main__":
    check_expiry_and_ttls()
    check_owner_isolation()
    check_eviction()
    check_copies()
    check_get_or_load()
    check_settings_follow_config()
    check_module_default_instance()
    print("\nAll cache checks passed.")
