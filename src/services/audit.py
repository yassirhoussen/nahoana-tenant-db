"""
Audit log helpers (Phase 4B). The backend writes every record itself; the console never reports one.

    event = audit.build(AuditType.USER_CREATED, target_type="user", target_id=user.user_id, changes=[...])
    ops = [("put", User, user, cond), audit.op(event)]      # same transaction as the action
    audit.record(event)                                       # no state change to be atomic with
    audit.record_quietly(event)                               # same, but never raises (refusals)

Never put a password, OTP, reset code, token or gateway secret in any field: `change()` refuses fields
whose name looks like one, and an unknown username is stored only if it looks like a username.
"""
import hashlib
import logging
import re
from datetime import datetime, timedelta, timezone

from src.config.config import config
from src.models.tenant.audit_event import AuditChange, AuditEvent, PlatformAuditEvent
from src.models.constants import UserRole

logger = logging.getLogger(__name__)

USERNAME_LIKE = re.compile(r"^[A-Za-z0-9._-]{3,64}$")
SECRET_NAME = re.compile(r"password|otp|reset|token|secret|hash|code|key", re.IGNORECASE)
MAX_VALUE_LENGTH = 200


class AuditType:
    # Authentication
    LOGIN_SUCCESS = "login_success"
    LOGIN_FAILURE = "login_failure"
    OTP_SENT = "otp_sent"
    OTP_FAILED = "otp_failed"
    OTP_PASSED = "otp_passed"
    ACCOUNT_LOCKED = "account_locked"
    ACCOUNT_UNLOCKED = "account_unlocked"
    LOGOUT = "logout"
    SESSION_REVOKED = "session_revoked"
    SESSION_EXPIRED_CAP = "session_expired_cap"
    # Passwords
    PASSWORD_FORGOT_REQUESTED = "password_forgot_requested"
    PASSWORD_RESET = "password_reset"
    PASSWORD_CHANGED = "password_changed"
    # Users
    USER_CREATED = "user_created"
    USER_UPDATED = "user_updated"
    USER_ROLE_CHANGED = "user_role_changed"
    USER_STATUS_CHANGED = "user_status_changed"
    USER_MFA_CHANGED = "user_mfa_changed"
    USER_SESSIONS_REVOKED = "user_sessions_revoked"
    USER_DELETED = "user_deleted"
    # Money
    PAYMENT_ADDED = "payment_added"
    REFUND = "refund"
    CLIENT_MERGED = "client_merged"
    STORE_CREDIT_ISSUED = "store_credit_issued"
    STORE_CREDIT_REDEEMED = "store_credit_redeemed"
    INVOICE_STATUS_CHANGED = "invoice_status_changed"
    INVOICE_RECONCILED = "invoice_reconciled"
    INVOICE_EMAILED = "invoice_emailed"                   # staff sent the invoice (or its receipt) to the customer
    BALANCE_REMINDER_SENT = "balance_reminder_sent"       # staff sent a balance reminder with a pay link
    # Orders
    ORDER_CANCELED = "order_canceled"
    ORDER_STATUS_ADVANCED = "order_status_advanced"
    ORDER_EDITED = "order_edited"
    PARTIAL_PAYMENT_CHANGED = "partial_payment_changed"
    ORDER_PREP_STATUS_CHANGED = "order_prep_status_changed"   # the kitchen moved an order along pending / in_prep / ready
    # Stock
    STOCK_COUNT_RECORDED = "stock_count_recorded"   # a physical stock count was entered (who counted, when, how many lines differ)
    STOCK_COUNT_RESOLVED = "stock_count_resolved"   # a discrepancy was signed off with a decision
    # Records
    RECORD_CREATED = "record_created"    # a BaseHandler create (and a create the handlers write by hand)
    RECORD_UPDATED = "record_updated"    # a BaseHandler update, with what changed
    RECORD_DELETED = "record_deleted"    # a BaseHandler soft delete
    RECORD_PURGED = "record_purged"      # a hard delete through a BaseHandler `purge` route
    # Access
    AUDIT_READ = "audit_read"
    AUDIT_EXPORT = "audit_export"
    # Tenant
    TENANT_SETTINGS_CHANGED = "tenant_settings_changed"
    TENANT_SUSPENDED = "tenant_suspended"
    TENANT_REACTIVATED = "tenant_reactivated"
    TENANT_KEY_ISSUED = "tenant_key_issued"      # platform key: a tenant API key was issued (never the key itself)
    TENANT_KEY_REVOKED = "tenant_key_revoked"
    TENANT_EXPORTED = "tenant_exported"          # the tenant's records were written to the offboarding bucket
    TENANT_OFFBOARDING = "tenant_offboarding"    # offboarding started (export done, tenant stopped, retention running)
    TENANT_DELETED = "tenant_deleted"            # the tenant's records and keys were deleted after retention
    PLATFORM_OPERATOR_ENTERED = "platform_operator_entered"   # a Nahoana operator opened a session in the tenant
    PLATFORM_READ = "platform_read"              # the platform key read tenant data or the platform audit log

    ALL = tuple(v for k, v in vars().items() if k.isupper() and isinstance(v, str))


class Outcome:
    SUCCESS = "success"
    FAILURE = "failure"
    ALL = (SUCCESS, FAILURE)


# --- request hints ----------------------------------------------------------------------


def request_hints():
    """client_ip, user_agent and request_id from the current request (hints only), or {} outside one."""
    try:
        from quart import g, has_request_context, request
    except ImportError:  # pragma: no cover
        return {}
    if not has_request_context():
        return {}
    trusted = g.get("api_scope") == "console_public" or g.get("user") is not None
    ip = (request.headers.get("X-Client-IP") if trusted else None) or request.remote_addr
    return {
        "client_ip": (ip or "").strip()[:64] or None,
        "user_agent": (request.headers.get("User-Agent") or "")[:200] or None,
        "request_id": (g.get("request_id") or request.headers.get("X-Request-Id") or "")[:100] or None,
    }


OPERATOR_LIKE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._@+\-]{1,99}$")
OPERATOR_HEADER = "X-Platform-Operator"


def platform_operator():
    """The person a platform-key caller names in `X-Platform-Operator` (2-100 characters of letters, digits, space
    and `. _ @ + -`), or None when absent or malformed. A claim of whoever holds the platform key, not proof."""
    try:
        from quart import has_request_context, request
    except ImportError:  # pragma: no cover
        return None
    if not has_request_context():
        return None
    value = (request.headers.get(OPERATOR_HEADER) or "").strip()
    return value if OPERATOR_LIKE.match(value) else None


def verified_operator():
    """The Nahoana operator's username when the caller proved it: a platform call carrying an operator's bearer
    token (`g.operator`), or a session an operator opened in a tenant (`g.session.operator`). Else None."""
    try:
        from quart import g, has_request_context
    except ImportError:  # pragma: no cover
        return None
    if not has_request_context():
        return None
    operator = g.get("operator")
    if operator is not None:
        return operator.username
    session = g.get("session")
    return getattr(session, "operator", None) or None


def _caller_fields():
    """`actor_kind` (what Caller says: STAFF, PLATFORM_KEY, ...; `PLATFORM_OPERATOR` inside an entered tenant) and
    `operator`: the verified Nahoana operator, else (platform key, the setup-db bootstrap) the typed header."""
    from src.core.security.caller import Caller, CallerKind
    kind = Caller.current().kind
    if kind == CallerKind.NONE:
        return {}
    operator = verified_operator()
    if kind == CallerKind.STAFF and operator:
        kind = "PLATFORM_OPERATOR"
    if operator is None and kind == CallerKind.PLATFORM_KEY:
        operator = platform_operator()
    return {"actor_kind": kind, "operator": operator}


def _current_user():
    try:
        from quart import g, has_request_context
        return g.get("user") if has_request_context() else None
    except ImportError:  # pragma: no cover
        return None


# --- building ---------------------------------------------------------------------------


def safe_username(text):
    """What to store for a username someone typed that may not exist: as typed if it looks like a
    username, otherwise only a short hash and the length (it may really be a password)."""
    text = (text or "").strip()
    if USERNAME_LIKE.match(text):
        return text
    return f"sha256:{hashlib.sha256(text.encode()).hexdigest()[:12]} (len {len(text)})"


def _short(value):
    if value is None:
        return None
    text = str(value)
    return text if len(text) <= MAX_VALUE_LENGTH else text[:MAX_VALUE_LENGTH] + "..."


def change(field, old=None, new=None):
    """One AuditChange, or None when the field's name looks like a secret."""
    if SECRET_NAME.search(field or ""):
        return None
    return AuditChange(field, _short(old), _short(new))


def diff(before, after, fields):
    """AuditChanges for the `fields` whose value differs between two dicts (secret-looking names skipped)."""
    out = []
    for name in fields:
        if before.get(name) != after.get(name):
            item = change(name, before.get(name), after.get(name))
            if item:
                out.append(item)
    return out


def _actor_fields(actor):
    if actor is None:
        return {}
    return {
        "actor_user_id": actor.user_id,
        "actor_username": actor.username,
        "actor_role": actor.role,
        "platform_staff": actor.role == UserRole.SUPER_ADMIN,
    }


def _prepare(model_cls, event_type, outcome, failure_reason, actor, target_type, target_id, changes, extra):
    if event_type not in AuditType.ALL:
        raise ValueError(f"unknown audit event type {event_type!r}")
    if outcome not in Outcome.ALL:
        raise ValueError(f"unknown audit outcome {outcome!r}")
    if actor is None:
        actor = _current_user()
    ttl = int((datetime.now(timezone.utc) + timedelta(days=config["AUDIT"]["RETENTION_DAYS"])).timestamp())
    return model_cls(
        event_type, outcome=outcome, failure_reason=failure_reason, target_type=target_type, target_id=target_id,
        changes=[c for c in (changes or []) if c is not None], ttl=ttl,
        **_actor_fields(actor), **request_hints(), **_caller_fields(), **extra,
    )


def build(event_type, outcome=Outcome.SUCCESS, failure_reason=None, actor=None, target_type=None, target_id=None,
          changes=None, attempted_username=None, attempted_workspace=None):
    """A tenant AuditEvent for the current tenant. The actor defaults to the signed-in staff user."""
    extra = {}
    if attempted_username is not None:
        extra["attempted_username"] = safe_username(attempted_username)
    if attempted_workspace is not None:
        extra["attempted_workspace"] = _short(attempted_workspace)
    return _prepare(AuditEvent, event_type, outcome, failure_reason, actor, target_type, target_id, changes, extra)


def build_platform(event_type, outcome=Outcome.FAILURE, failure_reason=None, attempted_username=None,
                   attempted_workspace=None, target_type=None, target_id=None, changes=None):
    """A PlatformAuditEvent: no tenant (unknown or suspended workspace), or a platform-key action on a tenant
    (`target_id` is then its tenant_id) that has to outlive the tenant's own log."""
    extra = {"attempted_username": safe_username(attempted_username) if attempted_username is not None else None,
             "attempted_workspace": _short(attempted_workspace)}
    return _prepare(PlatformAuditEvent, event_type, outcome, failure_reason, None, target_type, target_id, changes,
                    extra)


# --- writing ----------------------------------------------------------------------------


def op(event):
    """The transaction op that writes `event` together with the action (see transact_write)."""
    return ("put", type(event), event, None)


def save(dao, obj, event_type, target_type, target_id, changes=None):
    """`dao.save_with(obj, event)`: the record and the audit event of the action, one transaction. For code that
    writes its own events (an order cancel, a store credit issue); a BaseHandler uses `save_audited` instead."""
    event = build(event_type, target_type=target_type, target_id=target_id, changes=changes)
    return dao.save_with(obj, op(event))


def snapshot(obj, skip=("created_at", "updated_at", "tenant_id")) -> dict:
    """A record's top-level fields as text, for `save_changed` to compare (nested values are compared as text and
    stored cut to MAX_VALUE_LENGTH). Secret-looking names are dropped when the event is built."""
    return {k: str(v) for k, v in obj.to_dict().items() if k not in skip and v is not None}


def save_changed(dao, obj, before, target_type, target_id, event_type=None):
    """`dao.save_with(obj, event)` where the event lists the fields of `obj` that differ from `before` (a `snapshot`).
    Writes the record without an event when nothing changed. For multi-step edits (an item's options, an inquiry's status)."""
    after = snapshot(obj)
    changes = [change(name, before.get(name), after.get(name)) for name in sorted(set(before) | set(after))
               if before.get(name) != after.get(name)]
    if not changes:
        return dao.save(obj)
    return save(dao, obj, event_type or AuditType.RECORD_UPDATED, target_type, target_id, changes)


def record(event):
    """Write one event on its own (an action with no state change to be atomic with). Raises on failure."""
    from src.services.dynamodb_service import put_item
    put_item(type(event), event)


def record_quietly(event):
    """record(), but a failure is logged at critical level and swallowed: used where the caller must keep
    giving the same generic answer (a refused login)."""
    try:
        record(event)
    except Exception:  # noqa: BLE001
        logger.critical("[audit_write_failed] type=%s outcome=%s", event.event_type, event.outcome, exc_info=True)
