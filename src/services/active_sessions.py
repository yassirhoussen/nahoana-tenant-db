"""
Which tenants have a live staff session, as this Lambda container has seen it.

A route the manifest marks `cacheable` (src/config/route_manifest.json) is served from the tenant's read
cache only while that tenant has at least one active staff session: a tenant nobody is working in holds
no cache and gets fresh reads, and the cache is dropped when the last session ends.

    ActiveSessions.note(tenant_id, session)     # a staff request just validated this session
    ActiveSessions.forget(tenant_id, token_hash)  # it was revoked, expired or logged out
    ActiveSessions.has_active(tenant_id)        # True while any noted session has not reached expires_at

It is a per-container view, like every other cache here: a session used only on another warm container is
not seen here, and a session revoked on another one is still counted until its `expires_at`. Both only
make the cache less (or briefly more) eager; the cache TTL still bounds how stale a read can be.
Memory is bounded: sessions are pruned as they expire and a tenant with none is dropped.
"""
from datetime import datetime
from typing import Callable


class ActiveSessions:
    # tenant_id -> {token_hash: expires_at (datetime)}
    _sessions: dict = {}
    # injectable for tests
    now: Callable[[], datetime] = staticmethod(datetime.now)
    # dropped when a tenant's last session goes: callables taking tenant_id (set by whoever owns a cache)
    on_idle: list = []

    @classmethod
    def note(cls, tenant_id: str, session) -> None:
        """Record a validated access session. Called on every staff request, so it also refreshes `expires_at`."""
        cls._sessions.setdefault(tenant_id, {})[session.token_hash] = datetime.fromisoformat(session.expires_at)
        cls._prune(tenant_id)

    @classmethod
    def forget(cls, tenant_id: str, token_hash: str) -> None:
        sessions = cls._sessions.get(tenant_id)
        if sessions is not None:
            sessions.pop(token_hash, None)
        cls._prune(tenant_id)

    @classmethod
    def has_active(cls, tenant_id: str) -> bool:
        cls._prune(tenant_id)
        return bool(cls._sessions.get(tenant_id))

    @classmethod
    def count(cls, tenant_id: str) -> int:
        cls._prune(tenant_id)
        return len(cls._sessions.get(tenant_id, ()))

    @classmethod
    def clear(cls) -> None:
        cls._sessions.clear()

    @classmethod
    def _prune(cls, tenant_id: str) -> None:
        sessions = cls._sessions.get(tenant_id)
        if sessions is None:
            return
        now = cls.now()
        for token_hash in [t for t, expires in sessions.items() if expires <= now]:
            del sessions[token_hash]
        if not sessions:
            del cls._sessions[tenant_id]
            for callback in cls.on_idle:     # the last session is gone: whoever caches for this tenant lets go
                callback(tenant_id)
