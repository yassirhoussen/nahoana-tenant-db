"""
Staff authentication (Phase 4 steps 4.2-4.4): tenant resolution from the slug,
login with lockout and rate limits, OTP challenge, opaque access tokens that
are re-checked on every call, refresh and logout.

Every failure on the unauthenticated routes is deliberately generic (unknown
slug, suspended tenant, unknown user, wrong password and a locked account all
look the same), and unknown usernames only count toward the per-IP limit.
"""
import hashlib
import logging
import secrets
from datetime import datetime, timedelta

from werkzeug.security import check_password_hash, generate_password_hash

from src.business_logic import user_logic
from src.config.config import config
from src.dao.auth_attempt_dao import AuthAttemptDAO
from src.services.active_sessions import ActiveSessions
from src.dao.staff_session_dao import StaffSessionDAO
from src.dao.tenant_dao import TenantDAO
from src.dao.tenant_slug_dao import TenantSlugDAO
from src.dao.user_dao import UserDAO
from src.exceptions import AuthError
from src.models.constants import ErrorCode
from src.models.staff_session import SessionKind, StaffSession
from src.models.user import UserMFA, UserRole
from src.services import staff_email
from src.services.dynamodb_service import update_item
from src.services.dynamodb_service import transact_write
from src.services import audit
from src.services.audit import AuditType, Outcome
from src.core.security.password_rules import REASON_SAME_AS_CURRENT
from src.utils.tenant_context import set_current_tenant

logger = logging.getLogger(__name__)

GENERIC_LOGIN_ERROR = "Invalid username or password"
GENERIC_RESET_ERROR = "Invalid or expired reset code"
INVALID_CHALLENGE = "Invalid or expired challenge, please log in again"

# Checked when the username doesn't exist, so an unknown username costs the
# same time as a wrong password.
_DUMMY_PASSWORD_HASH = generate_password_hash(secrets.token_urlsafe(16))


def _cfg():
    return config["STAFF_AUTH"]


def _now():
    return datetime.now()


def _iso(moment):
    return moment.isoformat(timespec="seconds")


# --- tenant + rate limits ------------------------------------------------------------


def resolve_tenant(slug):
    """
    The active tenant for a slug, set as the request's tenant, or None
    (unknown and suspended look the same). Fresh read, never the cache.
    """
    if not slug or not isinstance(slug, str):
        return None
    claim = TenantSlugDAO.get(slug.strip().lower())
    tenant = TenantDAO.get_fresh(claim.tenant_id) if claim else None
    if tenant is None or not tenant.is_active:
        return None
    set_current_tenant(tenant)
    return tenant


def rate_limit(scope, subject, limit, window_minutes):
    """Count one attempt; raise 429 RATE_LIMITED once over `limit` in the window."""
    window_seconds = window_minutes * 60
    if AuthAttemptDAO.hit(scope, subject, window_seconds) > limit:
        retry = AuthAttemptDAO.retry_after(window_seconds)
        raise AuthError("Too many attempts, try again later", 429, ErrorCode.RATE_LIMITED, retry_after=retry)


def limit_ip(ip):
    cfg = _cfg()
    rate_limit("ip", ip or "unknown", cfg["IP_LIMIT"], cfg["IP_WINDOW_MINUTES"])


def limit_username(slug, username):
    """Per workspace + username limit for forgot / reset. Counts every request by what the caller
    typed (not on whether the workspace or account exists), so hitting the limit reveals nothing.
    The subject is stored hashed: a typed username may really be a password."""
    cfg = _cfg()
    typed = f"{(slug or '').strip().lower()}#{(username or '').strip().lower()}"
    subject = hashlib.sha256(typed.encode()).hexdigest()
    rate_limit("reset", subject, cfg["RESET_LIMIT"], cfg["IP_WINDOW_MINUTES"])


def _audit_refusal(event_type, tenant, slug, username, reason, user=None):
    """Audit a refused attempt (never raises). A known workspace gets a tenant event; an unknown or
    suspended one a platform event, so guessing is visible either way."""
    try:
        if tenant is not None:
            event = audit.build(event_type, Outcome.FAILURE, reason, actor=user, attempted_username=username,
                                attempted_workspace=slug, target_type="user" if user else None,
                                target_id=user.user_id if user else None)
        else:
            event = audit.build_platform(event_type, Outcome.FAILURE, reason, username, slug)
        audit.record_quietly(event)
    except Exception:  # noqa: BLE001
        logger.critical("[audit_build_failed] type=%s", event_type, exc_info=True)


# --- lockout (atomic counters on the user row) -----------------------------------------


def record_login_failure(user):
    """
    Count a wrong password: 5 in a 15-minute window lock the login for 15
    minutes. Atomic UpdateItem (reset-if-the-window-is-stale, else ADD), so
    concurrent attempts can't undercount. Mirrors the result onto `user`.
    """
    cfg = _cfg()
    now = _now()
    now_s = _iso(now)
    cutoff = _iso(now - timedelta(minutes=cfg["LOGIN_WINDOW_MINUTES"]))
    key = {"user_id": user.user_id}
    attrs = update_item(
        UserDAO.model_cls, key,
        "SET failed_login_count = :one, failed_window_start = :now, last_failed_login_at = :now",
        values={":one": 1, ":now": now_s, ":cutoff": cutoff, ":null": "NULL"},
        condition="attribute_not_exists(failed_window_start) OR attribute_type(failed_window_start, :null) "
                  "OR failed_window_start < :cutoff",
        return_values="UPDATED_NEW",
    )
    if attrs is None:  # window still open: just add one
        attrs = update_item(
            UserDAO.model_cls, key,
            "ADD failed_login_count :one SET last_failed_login_at = :now",
            values={":one": 1, ":now": now_s}, return_values="UPDATED_NEW",
        )
    count = int(attrs["failed_login_count"])
    user.failed_login_count, user.last_failed_login_at = count, now_s
    if count >= cfg["LOGIN_MAX_FAILURES"]:
        locked_until = _iso(now + timedelta(minutes=cfg["LOGIN_LOCK_MINUTES"]))
        update_item(UserDAO.model_cls, key, "SET locked_until = :until", values={":until": locked_until})
        user.locked_until = locked_until
        logger.warning("[login_locked] tenant=%s user=%s", user.tenant_id, user.user_id)


def reset_login_failures(user, logged_in=False):
    """Clear the counters and any lock; stamp last_login_at on a real login."""
    sets, values = ["failed_login_count = :zero"], {":zero": 0}
    if logged_in:
        sets.append("last_login_at = :now")
        values[":now"] = _iso(_now())
    update_item(
        UserDAO.model_cls, {"user_id": user.user_id},
        "SET " + ", ".join(sets) + " REMOVE failed_window_start, locked_until", values=values,
    )
    user.failed_login_count, user.failed_window_start, user.locked_until = 0, None, None
    if logged_in:
        user.last_login_at = values[":now"]


# --- tokens -----------------------------------------------------------------------------


def _issue(user, kind, minutes, login_at=None, audit_event=None):
    """Create a token; with `audit_event`, the session and its audit record are one transaction."""
    plaintext = StaffSession.new_token()
    login_at = login_at or _now()
    session = StaffSession(
        token_hash=StaffSession.hash_token(plaintext),
        tenant_id=user.tenant_id, user_id=user.user_id, kind=kind,
        login_at=_iso(login_at), expires_at=_iso(_now() + timedelta(minutes=minutes)),
    )
    if audit_event is None:
        StaffSessionDAO.create(session)
    else:
        reasons = transact_write([("put", StaffSession, session, None), audit.op(audit_event)])
        if reasons is not None:
            raise RuntimeError(f"Session transaction cancelled: {reasons}")
    return plaintext, session


def _access_payload(user, tenant, plaintext, session):
    return {
        "mfa_required": False,
        "access_token": plaintext,
        "expires_at": session.expires_at,
        "user": user.to_public_dict(),
        "tenant": {"tenant_id": tenant.tenant_id, "slug": tenant.slug, "config_version": tenant.config_version},
    }


def _finish_login(user, tenant):
    reset_login_failures(user, logged_in=True)
    event = audit.build(AuditType.LOGIN_SUCCESS, actor=user, target_type="user", target_id=user.user_id)
    plaintext, session = _issue(user, SessionKind.ACCESS, _cfg()["SESSION_MINUTES"], audit_event=event)
    return _access_payload(user, tenant, plaintext, session)


def otp_required(user):
    """MFA is on, or the account is a SUPER_ADMIN (always, email as the fallback)."""
    return user.mfa != UserMFA.NONE or user.role == UserRole.SUPER_ADMIN


def _new_otp():
    return f"{secrets.randbelow(1_000_000):06d}"


# --- login / OTP ---------------------------------------------------------------------------


def login(slug, username, password, ip):
    """
    Password step. Returns the access payload, or {"mfa_required": True,
    "challenge_token", "mfa_type", "expires_at"} when an OTP is needed.
    Raises AuthError (generic 401, or 429).
    """
    limit_ip(ip)
    generic = AuthError(GENERIC_LOGIN_ERROR, 401)
    tenant = resolve_tenant(slug)
    if tenant is None:
        check_password_hash(_DUMMY_PASSWORD_HASH, str(password))
        _audit_refusal(AuditType.LOGIN_FAILURE, None, slug, username, "unknown_or_unavailable_workspace")
        raise generic
    user = user_logic.user_by_username(username)
    if user is None:
        check_password_hash(_DUMMY_PASSWORD_HASH, str(password))
        _audit_refusal(AuditType.LOGIN_FAILURE, tenant, slug, username, "unknown_user")
        raise generic
    if user.is_locked():
        check_password_hash(_DUMMY_PASSWORD_HASH, str(password))
        _audit_refusal(AuditType.LOGIN_FAILURE, tenant, slug, username, "locked", user)
        raise generic
    if not check_password_hash(user.password_hash, str(password)):
        was_locked = False
        if user.is_active:
            record_login_failure(user)
            was_locked = user.is_locked()
        _audit_refusal(AuditType.LOGIN_FAILURE, tenant, slug, username, "wrong_password", user)
        if was_locked:
            _audit_refusal(AuditType.ACCOUNT_LOCKED, tenant, slug, username, "too_many_failures", user)
        raise generic
    if not user.is_active:
        _audit_refusal(AuditType.LOGIN_FAILURE, tenant, slug, username, "inactive_user", user)
        raise generic

    if otp_required(user):
        otp = _new_otp()
        user.set_otp(otp)
        UserDAO.save(user)
        staff_email.send_otp_email(user, otp)
        sent = audit.build(AuditType.OTP_SENT, actor=user, target_type="user", target_id=user.user_id)
        plaintext, session = _issue(user, SessionKind.CHALLENGE, _cfg()["CHALLENGE_MINUTES"], audit_event=sent)
        return {
            "mfa_required": True,
            "mfa_type": user.mfa if user.mfa != UserMFA.NONE else UserMFA.EMAIL,
            "challenge_token": plaintext,
            "expires_at": session.expires_at,
        }
    return _finish_login(user, tenant)


def _challenge(token, ip):
    """(session, tenant, user) for a live challenge token; sets the tenant. Raises the generic error otherwise."""
    limit_ip(ip)
    bad = AuthError(INVALID_CHALLENGE, 401, ErrorCode.SESSION_EXPIRED)
    session = StaffSessionDAO.find(token)
    if session is None or session.kind != SessionKind.CHALLENGE or session.is_revoked or session.is_expired():
        raise bad
    tenant = TenantDAO.get_fresh(session.tenant_id)
    if tenant is None or not tenant.is_active:
        raise bad
    set_current_tenant(tenant)
    user = UserDAO.get({"user_id": session.user_id})
    if user is None or not user.is_active or user.is_locked():
        raise bad
    return session, tenant, user


def verify_otp(challenge_token, otp, ip):
    """OTP step: on success the challenge is spent and an access token is issued."""
    session, tenant, user = _challenge(challenge_token, ip)
    if StaffSessionDAO.bump(session.token_hash, "attempts") > _cfg()["OTP_MAX_ATTEMPTS"]:
        StaffSessionDAO.revoke(session)
        _audit_refusal(AuditType.OTP_FAILED, tenant, None, None, "too_many_attempts", user)
        raise AuthError(INVALID_CHALLENGE, 401, ErrorCode.SESSION_EXPIRED)
    if not user.is_otp_valid(str(otp)):
        _audit_refusal(AuditType.OTP_FAILED, tenant, None, None, "wrong_or_expired_code", user)
        raise AuthError("Invalid or expired OTP", 400)
    user.clear_otp()
    UserDAO.save_with(user, audit.op(audit.build(AuditType.OTP_PASSED, actor=user, target_type="user", target_id=user.user_id)))
    StaffSessionDAO.revoke(session)
    return _finish_login(user, tenant)


def resend_otp(challenge_token, ip):
    session, _tenant, user = _challenge(challenge_token, ip)
    if StaffSessionDAO.bump(session.token_hash, "resends") > _cfg()["OTP_MAX_RESENDS"]:
        raise AuthError("Too many codes requested, please log in again", 429, ErrorCode.RATE_LIMITED)
    otp = _new_otp()
    user.set_otp(otp)
    UserDAO.save_with(user, audit.op(audit.build(AuditType.OTP_SENT, actor=user, target_type="user", target_id=user.user_id)))
    staff_email.send_otp_email(user, otp)


# --- access tokens ---------------------------------------------------------------------------


def validate_access_token(token):
    """
    Check a bearer token on every call: session, tenant and user are all read
    fresh (never cached), so a revocation, suspension or disable applies at
    once. Sets the tenant context. Returns (session, user, tenant).
    """
    if not token:
        raise AuthError("A session is required", 401, ErrorCode.SESSION_REQUIRED)
    session = StaffSessionDAO.find(token)
    if session is None or session.kind != SessionKind.ACCESS:
        raise AuthError("Session expired", 401, ErrorCode.SESSION_EXPIRED)
    if session.is_revoked:
        ActiveSessions.forget(session.tenant_id, session.token_hash)
        raise AuthError("Session ended", 401, ErrorCode.SESSION_REVOKED)
    if session.is_expired():
        ActiveSessions.forget(session.tenant_id, session.token_hash)
        raise AuthError("Session expired", 401, ErrorCode.SESSION_EXPIRED)
    if session.operator:  # a Nahoana operator who entered this tenant: checked against the operator and the tenant
        from src.business_logic import platform_access
        user, tenant, read_only = platform_access.validate_entered_session(session)
        session.read_only = read_only   # not stored: the tenant's status now decides it
        return session, user, tenant
    tenant = TenantDAO.get_fresh(session.tenant_id)
    if tenant is None or not tenant.is_active:
        ActiveSessions.forget(session.tenant_id, session.token_hash)
        raise AuthError("Workspace unavailable", 401, ErrorCode.TENANT_SUSPENDED)
    set_current_tenant(tenant)
    user = UserDAO.get({"user_id": session.user_id}, consistent=True)
    if user is None or not user.is_active:
        ActiveSessions.forget(session.tenant_id, session.token_hash)
        raise AuthError("Session ended", 401, ErrorCode.SESSION_REVOKED)
    ActiveSessions.note(session.tenant_id, session)   # this tenant has a live session (read caches key off it)
    return session, user, tenant


def refresh(session):
    """
    Extend the token by SESSION_MINUTES when within REFRESH_THRESHOLD of its
    expiry, never beyond ABSOLUTE_MAX from login. Returns the session (unchanged
    when it is not yet near expiry).
    """
    cfg = _cfg()
    now = _now()
    expires = datetime.fromisoformat(session.expires_at)
    if expires - now > timedelta(minutes=cfg["REFRESH_THRESHOLD_MINUTES"]):
        return session
    ceiling = datetime.fromisoformat(session.login_at) + timedelta(minutes=cfg["ABSOLUTE_MAX_MINUTES"])
    new_expiry = min(now + timedelta(minutes=cfg["SESSION_MINUTES"]), ceiling)
    if new_expiry > expires:
        session.expires_at = _iso(new_expiry)
        session.ttl = int(new_expiry.timestamp()) + 86400
        StaffSessionDAO.save(session)
    return session


# --- password reset ------------------------------------------------------------------------------


def forgot_password(slug, username, ip):
    """Email a reset code to the account with this workspace + username, if it is active and has
    an email. Always the same outcome to the caller (the handler also evens out the timing)."""
    limit_ip(ip)
    limit_username(slug, username)
    tenant = resolve_tenant(slug)
    if tenant is None:
        _audit_refusal(AuditType.PASSWORD_FORGOT_REQUESTED, None, slug, username, "unknown_or_unavailable_workspace")
        return
    user = user_logic.user_by_username(username)
    if user is None or not user.is_active or not user.email:
        reason = "unknown_user" if user is None else ("inactive_user" if not user.is_active else "no_email")
        _audit_refusal(AuditType.PASSWORD_FORGOT_REQUESTED, tenant, slug, username, reason, user)
        return
    from src.utils.utils import timebased_uuid

    code = timebased_uuid()
    user.clear_otp()
    user.set_reset_code(code, _cfg()["RESET_CODE_MINUTES"])
    event = audit.build(AuditType.PASSWORD_FORGOT_REQUESTED, actor=user, target_type="user", target_id=user.user_id)
    UserDAO.save_with(user, audit.op(event))  # a new code replaces any earlier one
    staff_email.send_reset_code_email(user, code)


def reset_password(slug, username, code, new_password, ip):
    """Set a new password from a reset code. Generic 400 for any wrong code / username / slug.
    Never re-enables a disabled or deleted account; a locked one may reset (and is unlocked)."""
    from src.core.security.password_rules import check_password

    limit_ip(ip)
    generic = AuthError(GENERIC_RESET_ERROR, 400)
    limit_username(slug, username)
    tenant = resolve_tenant(slug)
    if tenant is None:
        _audit_refusal(AuditType.PASSWORD_RESET, None, slug, username, "unknown_or_unavailable_workspace")
        raise generic
    user = user_logic.user_by_username(username)
    if user is None or not user.is_active:
        _audit_refusal(AuditType.PASSWORD_RESET, tenant, slug, username,
                       "unknown_user" if user is None else "inactive_user", user)
        raise generic
    if not user.is_reset_code_valid(str(code)):
        _audit_refusal(AuditType.PASSWORD_RESET, tenant, slug, username, "invalid_or_expired_code", user)
        if user.reset_code:  # too many wrong codes kill the live code
            cfg = _cfg()
            window = cfg["IP_WINDOW_MINUTES"] * 60
            if AuthAttemptDAO.hit("resetcode", user.user_id, window) >= cfg["RESET_CODE_MAX_FAILURES"]:
                user.clear_reset_code()
                UserDAO.save(user)
        raise generic
    reasons = check_password(new_password, user.username, user.email)
    if reasons:
        raise AuthError("Password does not meet the rules", 400, ErrorCode.PASSWORD_TOO_WEAK, data={"reasons": reasons})
    user.password_hash = generate_password_hash(new_password)
    user.clear_reset_code()
    user.clear_otp()
    event = audit.build(AuditType.PASSWORD_RESET, actor=user, target_type="user", target_id=user.user_id)
    UserDAO.save_with(user, audit.op(event))
    reset_login_failures(user)
    StaffSessionDAO.revoke_all_for_user(user.tenant_id, user.user_id)
    staff_email.send_password_changed_email(user)


def change_password(user, session, current_password, new_password):
    """Signed-in password change. Ends the user's other sessions, keeps this one."""
    from src.core.security.password_rules import check_password

    if not check_password_hash(user.password_hash, str(current_password)):
        raise AuthError("Invalid current password", 400)
    if str(new_password) == str(current_password):
        raise AuthError("Password does not meet the rules", 400, ErrorCode.PASSWORD_TOO_WEAK,
                        data={"reasons": [REASON_SAME_AS_CURRENT]})
    reasons = check_password(new_password, user.username, user.email)
    if reasons:
        raise AuthError("Password does not meet the rules", 400, ErrorCode.PASSWORD_TOO_WEAK, data={"reasons": reasons})
    user.password_hash = generate_password_hash(new_password)
    event = audit.build(AuditType.PASSWORD_CHANGED, actor=user, target_type="user", target_id=user.user_id)
    UserDAO.save_with(user, audit.op(event))
    for other in StaffSessionDAO.list_for_user(user.tenant_id, user.user_id):
        if other.token_hash != session.token_hash:
            StaffSessionDAO.revoke(other)
