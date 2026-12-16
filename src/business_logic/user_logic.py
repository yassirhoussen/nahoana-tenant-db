"""
User-management rules (Phase 4 steps 4.3-4.5).

Uniqueness: an email and a username are unique inside a tenant, enforced by
UserClaim rows written in the same transaction as the user (a GSI cannot
enforce it). Email is trimmed and lowercased; username match ignores case and
is stored as typed. A deleted user keeps its claims (reactivation only).

Guards (apply when the caller is a staff member; a tenant admin key is a
script credential and bypasses them): no granting a role above one's own, no
acting on a user ranked above oneself, no changing one's own role or status,
a tenant always keeps one active ADMIN. A staff member below ADMIN can only
read or edit their own profile.
"""
import logging
import re
from datetime import datetime

from werkzeug.security import generate_password_hash

from src.config.config import config
from src.dao.staff_session_dao import StaffSessionDAO
from src.dao.user_claim_dao import UserClaimDAO
from src.dao.user_dao import UserDAO
from src.exceptions import UserRuleError
from src.models import constants
from src.models.constants import ErrorCode
from src.models.user import User, UserMFA, UserRole, UserStatus
from src.models.user_claim import UserClaim
from src.services.dynamodb_service import transact_write
from src.services import audit
from src.services.audit import AuditType
from src.utils.tenant_context import get_current_tenant_or_none
from src.utils.utils import timebased_uuid

logger = logging.getLogger(__name__)

ROLE_RANK = {UserRole.VIEWER: 0, UserRole.MANAGER: 1, UserRole.ADMIN: 2, UserRole.SUPER_ADMIN: 3}

FIELD_ALIASES = {"first_name": "firstname", "last_name": "lastname"}


def rank(role):
    return ROLE_RANK.get(role, -1)


class Actor:
    """The staff member making a request (from their session). None = a tenant API key / script."""

    def __init__(self, user_id, role):
        self.user_id = user_id
        self.role = role

    @property
    def rank(self):
        return rank(self.role)

    @classmethod
    def from_request(cls, g):
        """Actor for a staff-session request, else None (a tenant API key / script: guards don't apply)."""
        if g.get("user") is None:
            return None
        return cls(g.user.user_id, g.user.role)


def _forbidden(message):
    return UserRuleError(message, 403, ErrorCode.ROLE_FORBIDDEN)


# --- normalising -----------------------------------------------------------------


def normalize_fields(fields):
    """Map first_name/last_name onto the model's names; trim + lowercase email; trim username."""
    out = {FIELD_ALIASES.get(k, k): v for k, v in fields.items()}
    if isinstance(out.get("email"), str):
        out["email"] = out["email"].strip().lower()
    if isinstance(out.get("username"), str):
        out["username"] = out["username"].strip()
    return out


USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9._-]{3,64}$")
USERNAME_RULE = "username must be 3 to 64 characters: letters, digits, '.', '_' or '-' (no spaces or '@')"


def validate_fields(fields):
    """An error message for the first invalid value, or None."""
    if isinstance(fields.get("username"), str) and not USERNAME_PATTERN.match(fields["username"]):
        return USERNAME_RULE
    for name in ("email", "username"):
        if name in fields and not (isinstance(fields[name], str) and fields[name].strip()):
            return f"{name} must be a non-empty string"
    for name in ("firstname", "lastname", "phone", "client_id"):
        if name in fields and fields[name] is not None and not isinstance(fields[name], str):
            return f"{name} must be a string"
    for name, allowed in (("role", UserRole.ALL), ("status", UserStatus.ALL), ("mfa", UserMFA.ALL)):
        if name in fields and fields[name] not in allowed:
            return f"Invalid {name}. Must be one of: {', '.join(allowed)}"
    return None


# --- lookups ---------------------------------------------------------------------


def _user_from_claim(claim_key):
    claim = UserClaimDAO.get_claim(claim_key)
    return UserDAO.get({"user_id": claim.user_id}) if claim else None


def user_by_email(email):
    """The non-deleted user with this email, or None. Claim first, EmailIndex for unclaimed legacy rows."""
    if not email or not isinstance(email, str):
        return None
    email = email.strip().lower()
    user = _user_from_claim(UserClaim.email_key(email))
    if user is None:
        user = next(
            (u for u in UserDAO.get_by_secondary_key("EmailIndex", "email", email) or []
             if u.status != UserStatus.DELETED),
            None,
        )
    return user if user and user.status != UserStatus.DELETED else None


def user_by_username(username):
    """The user with this username (case-insensitive), deleted ones included, or None."""
    if not username or not isinstance(username, str):
        return None
    user = _user_from_claim(UserClaim.username_key(username))
    if user is None:
        users = UserDAO.get_by_secondary_key("UsernameIndex", "username", username.strip())
        user = users[0] if users else None
    return user


# --- guards ----------------------------------------------------------------------


def check_can_grant(actor, role):
    if actor is not None and rank(role) > actor.rank:
        raise _forbidden("You cannot grant a role above your own")


def check_can_act_on(actor, target):
    if actor is None:
        return
    if rank(target.role) > actor.rank:
        raise _forbidden("You cannot act on a user ranked above you")


def check_self_or_admin(actor, user_id):
    """Below ADMIN a staff member only reaches their own account (profile read / edit)."""
    if actor is not None and actor.rank < rank(UserRole.ADMIN) and actor.user_id != user_id:
        raise _forbidden("You can only access your own account")


def _active_admin_count(excluding_user_id):
    return sum(
        1 for u in UserDAO.scan()
        if u.user_id != excluding_user_id and u.role == UserRole.ADMIN and u.status == UserStatus.ACTIVE
    )


def _check_keeps_an_admin(user, new_role, new_status):
    was_active_admin = user.role == UserRole.ADMIN and user.status == UserStatus.ACTIVE
    stays_active_admin = new_role == UserRole.ADMIN and new_status == UserStatus.ACTIVE
    if was_active_admin and not stays_active_admin and _active_admin_count(user.user_id) == 0:
        raise UserRuleError(
            "A workspace must keep at least one active admin", 409, ErrorCode.LAST_ADMIN
        )
    _check_keeps_an_operator(user, new_role, new_status)


def _check_keeps_an_operator(user, new_role, new_status):
    """The operator tenant must always keep an active SUPER_ADMIN, or nobody can use the platform API."""
    tenant = get_current_tenant_or_none()
    if tenant is None or tenant.tenant_id != constants.OPERATOR_TENANT_ID:
        return
    was_operator = user.role == UserRole.SUPER_ADMIN and user.status == UserStatus.ACTIVE
    stays_operator = new_role == UserRole.SUPER_ADMIN and new_status == UserStatus.ACTIVE
    if was_operator and not stays_operator:
        others = sum(1 for u in UserDAO.scan()
                     if u.user_id != user.user_id and u.role == UserRole.SUPER_ADMIN and u.status == UserStatus.ACTIVE)
        if others == 0:
            raise UserRuleError("The operator tenant must keep at least one active SUPER_ADMIN",
                                409, ErrorCode.LAST_OPERATOR)


# --- claims ----------------------------------------------------------------------


def _claim_error(claim_names, reasons):
    """Turn a cancelled transaction's reasons (one per op) into the matching rule error."""
    for name, reason in zip(claim_names, reasons):
        if reason == "ConditionalCheckFailed":
            if name == "email":
                return UserRuleError("Email already exists", 400, ErrorCode.EMAIL_TAKEN)
            if name == "username":
                return UserRuleError("Username already exists", 400, ErrorCode.USERNAME_TAKEN)
            return UserRuleError("Could not save the user, please retry", 409)
    return UserRuleError("Could not save the user, please retry", 409)


def _write(ops, names):
    reasons = transact_write(ops)
    if reasons is not None:
        raise _claim_error(names, reasons)


# --- create ----------------------------------------------------------------------


def create_user(fields, actor=None):
    """
    Create a user, or reactivate a deleted account with the same email.
    `fields` are already restricted to the create allowlist. Returns
    (user, created, reset_code); the caller emails the set-password link.
    Raises UserRuleError.
    """
    fields = normalize_fields(fields)
    if not fields.get("email") or not fields.get("username"):
        raise UserRuleError("email and username are required")
    error = validate_fields(fields)
    if error:
        raise UserRuleError(error)
    fields.setdefault("role", UserRole.VIEWER)
    fields.setdefault("status", UserStatus.ACTIVE)
    fields.setdefault("mfa", UserMFA.EMAIL)
    check_can_grant(actor, fields["role"])

    email_claim = UserClaimDAO.get_claim(UserClaim.email_key(fields["email"]))
    existing = UserDAO.get({"user_id": email_claim.user_id}) if email_claim else None
    if email_claim and (existing is None or existing.status != UserStatus.DELETED):
        raise UserRuleError("Email already exists", 400, ErrorCode.EMAIL_TAKEN)
    if existing is None and user_by_email(fields["email"]) is not None:  # unclaimed legacy row
        raise UserRuleError("Email already exists", 400, ErrorCode.EMAIL_TAKEN)

    reset_code = timebased_uuid()
    placeholder_hash = generate_password_hash(timebased_uuid(64))  # replaced through the set-password link

    if existing is not None:
        return _reactivate(existing, fields, placeholder_hash, reset_code, actor), False, reset_code

    user = User(password_hash=placeholder_hash, **fields)
    user.set_reset_code(reset_code, config["STAFF_AUTH"]["SET_PASSWORD_LINK_MINUTES"])
    created = audit.build(AuditType.USER_CREATED, target_type="user", target_id=user.user_id,
                          changes=audit.diff({}, user.to_dict(), AUDIT_USER_FIELDS))
    _write(
        [
            ("put", User, user, "attribute_not_exists(user_id)"),
            audit.op(created),
            ("put", UserClaim, UserClaim(UserClaim.email_key(user.email), user.user_id), "attribute_not_exists(claim_key)"),
            ("put", UserClaim, UserClaim(UserClaim.username_key(user.username), user.user_id), "attribute_not_exists(claim_key)"),
        ],
        ["user", "audit", "email", "username"],
    )
    return user, True, reset_code


def _reactivate(deleted, fields, placeholder_hash, reset_code, actor):
    check_can_act_on(actor, deleted)
    old_username_key = UserClaim.username_key(deleted.username)
    before = {name: getattr(deleted, name, None) for name in AUDIT_USER_FIELDS}
    for name, value in fields.items():
        setattr(deleted, name, value)
    deleted.password_hash = placeholder_hash
    deleted.clear_otp()
    deleted.set_reset_code(reset_code, config["STAFF_AUTH"]["SET_PASSWORD_LINK_MINUTES"])
    deleted.failed_login_count, deleted.failed_window_start, deleted.locked_until = 0, None, None
    deleted.updated_at = datetime.now()
    changes = [audit.change("reactivated", "deleted", "active")] + audit.diff(before, deleted.to_dict(), AUDIT_USER_FIELDS)
    created = audit.build(AuditType.USER_CREATED, target_type="user", target_id=deleted.user_id, changes=changes)
    ops, names = [("put", User, deleted, None), audit.op(created)], ["user", "audit"]
    new_username_key = UserClaim.username_key(deleted.username)
    if new_username_key != old_username_key:
        ops += [
            ("put", UserClaim, UserClaim(new_username_key, deleted.user_id), "attribute_not_exists(claim_key)"),
            ("delete", UserClaim, {"claim_key": old_username_key}, None),
        ]
        names += ["username", "release"]
    _write(ops, names)
    StaffSessionDAO.revoke_all_for_user(deleted.tenant_id, deleted.user_id)
    return deleted


# --- update ----------------------------------------------------------------------

# Fields whose old and new values go into the audit record (never a password or a code).
AUDIT_USER_FIELDS = ("username", "email", "firstname", "lastname", "phone", "role", "status", "mfa", "client_id")
_EVENT_FOR_FIELD = {
    "role": AuditType.USER_ROLE_CHANGED,
    "status": AuditType.USER_STATUS_CHANGED,
    "mfa": AuditType.USER_MFA_CHANGED,
}


def _update_events(user, before):
    """One audit event per kind of change: role, status, MFA, and the rest as user_updated."""
    after = user.to_dict()
    events = []
    for name, event_type in _EVENT_FOR_FIELD.items():
        if before.get(name) != after.get(name):
            if name == "status" and after.get(name) == UserStatus.DELETED:
                event_type = AuditType.USER_DELETED
            events.append(audit.build(event_type, target_type="user", target_id=user.user_id,
                                      changes=audit.diff(before, after, (name,))))
    other = audit.diff(before, after, [n for n in AUDIT_USER_FIELDS if n not in _EVENT_FOR_FIELD])
    if other:
        events.append(audit.build(AuditType.USER_UPDATED, target_type="user", target_id=user.user_id, changes=other))
    return events



def apply_update(user, fields, actor=None):
    """
    Set validated `fields` on a user and save it, moving the email / username
    claim in the same transaction when either changes. Ends the user's
    sessions when role, status or MFA changes. Raises UserRuleError.
    """
    fields = normalize_fields(fields)
    error = validate_fields(fields)
    if error:
        raise UserRuleError(error)

    editing_security = any(k in fields for k in ("role", "status", "mfa"))
    if editing_security:
        # Security fields (role, status, mfa) are ADMIN-only for staff; own profile is not.
        check_can_act_on(actor, user)
        if actor is not None and actor.rank < rank(UserRole.ADMIN):
            raise _forbidden("Only an admin can change role, status or MFA")
    else:
        check_self_or_admin(actor, user.user_id)
        if actor is not None and actor.user_id != user.user_id:
            check_can_act_on(actor, user)

    new_role = fields.get("role", user.role)
    new_status = fields.get("status", user.status)
    if "role" in fields and fields["role"] != user.role:
        check_can_grant(actor, fields["role"])
    if actor is not None and actor.user_id == user.user_id and (
        new_role != user.role or new_status != user.status
    ):
        raise _forbidden("You cannot change your own role or status")
    _check_keeps_an_admin(user, new_role, new_status)

    old_email_key, old_username_key = UserClaim.email_key(user.email), UserClaim.username_key(user.username)
    security_changed = (new_role != user.role) or (new_status != user.status) or (
        "mfa" in fields and fields["mfa"] != user.mfa
    )
    before = {name: getattr(user, name, None) for name in AUDIT_USER_FIELDS}
    for name, value in fields.items():
        setattr(user, name, value)
    user.updated_at = datetime.now()

    ops, names = [("put", User, user, None)], ["user"]
    for event in _update_events(user, before):
        ops.append(audit.op(event))
        names.append("audit")
    for claim_name, old_key, new_key in (
        ("email", old_email_key, UserClaim.email_key(user.email)),
        ("username", old_username_key, UserClaim.username_key(user.username)),
    ):
        if new_key != old_key:
            ops += [
                ("put", UserClaim, UserClaim(new_key, user.user_id), "attribute_not_exists(claim_key)"),
                ("delete", UserClaim, {"claim_key": old_key}, None),
            ]
            names += [claim_name, "release"]
    _write(ops, names)

    if security_changed:
        StaffSessionDAO.revoke_all_for_user(user.tenant_id, user.user_id)
    return user


# --- lockout reset ----------------------------------------------------------------


def unlock(user, actor=None):
    """Clear a user's lockout and failed-login counters (ADMIN+, rank rule)."""
    check_can_act_on(actor, user)
    from src.business_logic.auth_logic import reset_login_failures

    reset_login_failures(user)
    audit.record(audit.build(AuditType.ACCOUNT_UNLOCKED, target_type="user", target_id=user.user_id))
    return user
