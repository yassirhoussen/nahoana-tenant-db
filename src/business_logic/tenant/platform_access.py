"""
Nahoana operators (docs/multi-tenancy/TENANT_LIFECYCLE_DESIGN.md, Option B).

An **operator** is an ordinary SUPER_ADMIN user of one designated tenant, the *operator tenant*
(the constant `OPERATOR_TENANT_ID` in `src/models/constants.py`, `nahoana`). They sign in with the normal staff login (password,
emailed code, lockout, session revocation), so no new credential system exists. Their access token then:

  - authorizes platform API calls (together with the platform key) and the console's tenant picker
    (`validate_operator`), and
  - lets them **enter any tenant**: `enter_tenant` issues a staff session in that tenant, as a *support entry*
    (a name from `config["PLATFORM"]["SUPPORT_ENTRIES"]`, "Nahoana Support" by default) with role SUPER_ADMIN. No user
    record is created in the tenant, so there is nothing to forget, delete or attack there: the session's user is built
    in memory on each call (`entered_user`).

An entered session is re-checked on every call against both ends: the target tenant (any state but `deleted`; read-only
unless it is `active`) and the operator (still an active SUPER_ADMIN of an active operator tenant), so disabling an
operator ends every session they have opened, in every tenant, at once.
"""
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from src.config.config import config
from src.dao.tenant.staff_session_dao import StaffSessionDAO
from src.dao.tenant.tenant_dao import TenantDAO
from src.dao.tenant.user_dao import UserDAO
from src.exceptions import AuthError
from src.models import constants
from src.models.constants import ErrorCode
from src.models.tenant.staff_session import SessionKind, StaffSession
from src.models.tenant.tenant import TenantStatus
from src.models.tenant.user import User, UserMFA, UserRole
from src.utils.tenant_context import clear_current_tenant, set_current_tenant, tenant_scope
from src.core.base_logic import BaseLogic
from src.business_logic.constants import ENTRY_USER_PREFIX

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Operator:
    username: str
    user_id: str


class PlatformAccess(BaseLogic):
    """Nahoana operators (docs/multi-tenancy/TENANT_LIFECYCLE_DESIGN.md, Option B)."""

    @classmethod
    def operator_tenant_id(cls):
        return constants.OPERATOR_TENANT_ID

    @classmethod
    def support_entries(cls):
        return [dict(e) for e in config["PLATFORM"]["SUPPORT_ENTRIES"]]

    @classmethod
    def support_entry(cls, entry_id=None):
        """The configured entry named `entry_id` (the first one when None), or None."""
        entries = cls.support_entries()
        if entry_id is None:
            return entries[0]
        return next((e for e in entries if e["id"] == entry_id), None)

    @classmethod
    def _operator_user(cls, tenant_id, user_id):
        """The operator's user record, fresh, if they are an active SUPER_ADMIN of an active operator tenant; else None."""
        tenant = TenantDAO.get_fresh(tenant_id)
        if tenant is None or not tenant.is_active:
            return None
        with tenant_scope(tenant):
            user = UserDAO.get({"user_id": user_id}, consistent=True)
        if user is None or not user.is_active or user.role != UserRole.SUPER_ADMIN:
            return None
        return user

    @classmethod
    def validate_operator(cls, token):
        """The Operator behind a bearer token, or an AuthError (401 for a bad session, 403 for a valid one that is not a
        Nahoana operator). Leaves no tenant context set: platform calls have none."""

        try:
            from src.business_logic.tenant.auth_logic import AuthLogic    # here, not at the top: AuthLogic imports this module
            session, user, tenant = AuthLogic.validate_access_token(token)
        finally:
            clear_current_tenant()
        if session.operator or tenant.tenant_id != cls.operator_tenant_id() or user.role != UserRole.SUPER_ADMIN:
            raise AuthError("Not a Nahoana operator", 403, ErrorCode.OPERATOR_FORBIDDEN)
        return Operator(user.username, user.user_id)

    @classmethod
    def entered_user(cls, session, tenant):
        """The in-memory SUPER_ADMIN user of an entered session. Never saved. Needs `tenant` as the current tenant."""
        entry = cls.support_entry(session.entry)
        name = entry["name"] if entry else "Nahoana Support"
        return User(
            username=session.entry, email="", password_hash=None, firstname=name, lastname="",
            user_id=session.user_id, role=UserRole.SUPER_ADMIN, mfa=UserMFA.NONE,
        )

    @classmethod
    def validate_entered_session(cls, session):
        """Re-check an entered session on a call. Returns (user, tenant, read_only) and sets the target tenant as current."""
        from src.services.active_sessions import ActiveSessions

        def end(code, message="Session ended"):
            ActiveSessions.forget(session.tenant_id, session.token_hash)
            raise AuthError(message, 401, code)

        tenant = TenantDAO.get_fresh(session.tenant_id)
        if tenant is None or tenant.status == TenantStatus.DELETED:
            end(ErrorCode.TENANT_SUSPENDED, "Workspace unavailable")
        if cls._operator_user(cls.operator_tenant_id(), session.operator_user_id) is None:
            end(ErrorCode.SESSION_REVOKED)
        if cls.support_entry(session.entry) is None:
            end(ErrorCode.SESSION_REVOKED)
        set_current_tenant(tenant)
        ActiveSessions.note(session.tenant_id, session)
        return cls.entered_user(session, tenant), tenant, tenant.status != TenantStatus.ACTIVE

    @classmethod
    def enter_tenant(cls, operator, tenant, entry_id=None):
        """Open a session in `tenant` for `operator` as a support entry. Returns (plaintext token, session, read_only).
        Raises ValueError for an unknown entry."""

        entry = cls.support_entry(entry_id)
        if entry is None:
            raise ValueError(f"Unknown support entry {entry_id!r}")
        cfg = config["STAFF_AUTH"]
        now = datetime.now()
        plaintext = StaffSession.new_token()
        session = StaffSession(
            token_hash=StaffSession.hash_token(plaintext), tenant_id=tenant.tenant_id,
            user_id=f"{ENTRY_USER_PREFIX}{entry['id']}", kind=SessionKind.ACCESS,
            login_at=now.isoformat(timespec="seconds"),
            expires_at=(now + timedelta(minutes=cfg["SESSION_MINUTES"])).isoformat(timespec="seconds"),
            operator=operator.username, operator_user_id=operator.user_id, entry=entry["id"],
        )
        StaffSessionDAO.create(session)
        return plaintext, session, tenant.status != TenantStatus.ACTIVE
