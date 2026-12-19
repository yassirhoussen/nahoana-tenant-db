from datetime import datetime

from src.core.base_dao import BaseDAO
from src.models.tenant.staff_session import StaffSession
from src.services.active_sessions import ActiveSessions
from src.services.dynamodb_service import update_item


class StaffSessionDAO(BaseDAO):
    """Staff tokens. Platform table, never cached: every call re-reads it (Phase 4 record 4.16)."""

    model_cls = StaffSession
    requires_tenant = False
    cacheable = False

    @classmethod
    def find(cls, plaintext_token):
        """The session for a presented token (strongly consistent), or None."""
        if not plaintext_token:
            return None
        return cls.get(StaffSession.hash_token(plaintext_token), consistent=True)

    @classmethod
    def list_for_user(cls, tenant_id, user_id):
        return cls.get_by_secondary_key(
            "UserSessionsIndex", "user_key", StaffSession.make_user_key(tenant_id, user_id)
        )

    @classmethod
    def revoke(cls, session):
        """Mark one session revoked (idempotent)."""
        if session.revoked_at:
            return session
        session.revoked_at = datetime.now().isoformat(timespec="seconds")
        cls.save(session)
        ActiveSessions.forget(session.tenant_id, session.token_hash)
        return session

    @classmethod
    def revoke_all_for_user(cls, tenant_id, user_id):
        """End every live session of a user. Returns how many were revoked."""
        count = 0
        for session in cls.list_for_user(tenant_id, user_id):
            if not session.revoked_at:
                cls.revoke(session)
                count += 1
        return count

    @classmethod
    def bump(cls, token_hash, field):
        """Atomically add 1 to `attempts` or `resends`; returns the new value."""
        assert field in ("attempts", "resends")
        attrs = update_item(
            StaffSession, {"token_hash": token_hash}, "ADD #f :one",
            values={":one": 1}, names={"#f": field}, return_values="UPDATED_NEW",
        )
        return int(attrs[field])
