import time

# TTL in seconds — items/categories rarely change, 60s is safe for warm containers
_TTL = 60
_store: dict = {}


def _key(namespace: str, id_: str) -> str:
    return f"{namespace}:{id_}"


def get(namespace: str, id_: str):
    entry = _store.get(_key(namespace, id_))
    if entry and time.monotonic() < entry[1]:
        return entry[0]
    return None


def set(namespace: str, id_: str, value) -> None:
    _store[_key(namespace, id_)] = (value, time.monotonic() + _TTL)


def invalidate(namespace: str, id_: str) -> None:
    _store.pop(_key(namespace, id_), None)
