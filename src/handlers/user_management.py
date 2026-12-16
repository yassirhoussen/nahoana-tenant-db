"""
User (staff account) routes.

Phase 4 (docs/multi-tenancy/PHASE_04_STAFF_AUTH_SHARED_CONSOLE.md):
- the public auth routes (login, verify-otp, resend-otp, forgot-password,
  reset-password) take the console key alone and resolve the tenant from
  `tenant_slug`; login hands out a challenge token (OTP) or an opaque staff
  access token that every other call presents as `Authorization: Bearer`;
- every route accepts only an explicit list of payload fields;
- uniqueness of email and username, the role guards, last-admin rule and session
  ending live in src/business_logic/user_logic.py; sessions, lockout and rate
  limits in src/business_logic/auth_logic.py.
"""
import asyncio
import logging
import time

from quart import Blueprint, g, request

from src.business_logic import auth_logic, user_logic
from src.business_logic.user_logic import Actor
from src.config.config import config
from src.dao.staff_session_dao import StaffSessionDAO
from src.dao.user_dao import UserDAO
from src.exceptions import AuthError
from src.models.user import UserRole, UserStatus
from src.services import staff_email
from src.services import audit
from src.services.audit import AuditType
from src.core.model_helpers.payload_fields import split_fields
from src.core.api.response import auth_error_response, error_response, success_response
from src.utils.tenant_context import get_current_tenant
from src.utils.utils import build_pagination, parse_pagination_params

logger = logging.getLogger(__name__)

user_management = Blueprint("user_management", __name__)

# Fields each kind of request may set. Anything else is never copied onto a user.
PROFILE_FIELDS = ("firstname", "lastname", "first_name", "last_name", "email", "phone")
CREATE_FIELDS = PROFILE_FIELDS + ("username", "role", "status", "mfa", "client_id")
BULK_UPDATE_FIELDS = PROFILE_FIELDS + ("role", "status", "mfa")

FORGOT_PASSWORD_MESSAGE = "If that account exists, a reset code has been sent to its email"


async def _json_object():
    """The JSON body if it is an object, else None."""
    data = await request.get_json(silent=True)
    return data if isinstance(data, dict) else None


def _client_ip():
    """The caller's IP as forwarded by the console (X-Client-IP is trusted, Phase 4 record 4.14)."""
    return (request.headers.get("X-Client-IP") or request.remote_addr or "unknown").strip()


def _unknown_fields_error(rejected, hint=""):
    return f"Field(s) not accepted by this route: {', '.join(rejected)}.{(' ' + hint) if hint else ''}"


def _actor():
    return Actor.from_request(g)


def _create_user(data, actor):
    """
    Create one user (or reactivate a deleted account) from a payload and email
    the set-password link. Only CREATE_FIELDS are read: the user ID is always
    generated, and the password, one-time codes and tenant are never taken from
    the payload. Returns (user, created); raises UserRuleError.
    """
    fields, _ignored = split_fields(data, CREATE_FIELDS)
    user, created, reset_code = user_logic.create_user(fields, actor)
    staff_email.send_set_password_email(user, reset_code, get_current_tenant().slug)
    return user, created


async def _update_route(user_id, allowed, required=None, hint=""):
    """Shared body of the single-user update routes: one allowed field set, nothing else."""
    data = await _json_object()
    if not data:
        return await error_response("payload is required", 400)
    fields, rejected = split_fields(data, allowed)
    if rejected:
        return await error_response(_unknown_fields_error(rejected, hint), 400)
    if required and required not in fields:
        return await error_response(f"{required} is required", 400)
    user = UserDAO.get({"user_id": user_id})
    if not user:
        return await error_response("User not found with that Id", 404)
    try:
        user_logic.apply_update(user, fields, _actor())
    except AuthError as e:
        return await auth_error_response(e)
    return await success_response("User updated", user.to_public_dict())


# --- authentication: console key alone ------------------------------------------------


@user_management.route("/login", methods=["POST"])
async def login():
    data = await _json_object()
    if not data or not data.get("tenant_slug") or not data.get("username") or not data.get("password"):
        return await error_response("tenant_slug, username and password are required", 400)
    try:
        result = auth_logic.login(data["tenant_slug"], data["username"], data["password"], _client_ip())
    except AuthError as e:
        return await auth_error_response(e)
    return await success_response("Login successful" if not result["mfa_required"] else "OTP required", result)


@user_management.route("/verify-otp", methods=["POST"])
async def verify_otp():
    data = await _json_object()
    if not data or not data.get("challenge_token") or not data.get("otp"):
        return await error_response("challenge_token and otp are required", 400)
    try:
        result = auth_logic.verify_otp(data["challenge_token"], data["otp"], _client_ip())
    except AuthError as e:
        return await auth_error_response(e)
    result["redirect"] = "/dashboard"
    return await success_response("OTP challenge passed", result)


@user_management.route("/resend-otp", methods=["POST"])
async def resend_otp():
    data = await _json_object()
    if not data or not data.get("challenge_token"):
        return await error_response("challenge_token is required", 400)
    try:
        auth_logic.resend_otp(data["challenge_token"], _client_ip())
    except AuthError as e:
        return await auth_error_response(e)
    return await success_response("A new OTP has been sent to the email on file", None)


@user_management.route("/password-rules", methods=["GET"])
async def password_rules():
    """The password rules (lengths and reason codes), so pre-login forms need not copy the numbers."""
    from src.core.security.password_rules import rules

    return await success_response("Password rules", rules())


@user_management.route("/forgot-password", methods=["POST"])
async def forgot_password():
    data = await _json_object()
    if not data or not data.get("username") or not data.get("tenant_slug"):
        return await error_response("tenant_slug and username are required", 400)
    started = time.monotonic()
    try:
        auth_logic.forgot_password(data["tenant_slug"], str(data["username"]), _client_ip())
    except AuthError as e:
        if e.status == 429:
            return await auth_error_response(e)
        raise
    # Sending the email takes time the "no such account" case doesn't: answer no faster than a floor.
    remaining = config["STAFF_AUTH"]["FORGOT_MIN_SECONDS"] - (time.monotonic() - started)
    if remaining > 0:
        await asyncio.sleep(remaining)
    # Same answer whether or not the workspace or username exist, and no user ID.
    return await success_response(FORGOT_PASSWORD_MESSAGE, None)


@user_management.route("/reset-password", methods=["POST"])
async def reset_password():
    data = await _json_object()
    if not data:
        return await error_response("payload is required", 400)
    code = data.get("reset_code")
    new_pwd = data.get("new_password") or data.get("password")
    confirm_pwd = data.get("confirm_password") or data.get("confirmPassword")
    if not code or not new_pwd or not data.get("tenant_slug") or not data.get("username"):
        return await error_response("reset-password - tenant_slug, username, reset code and new password are required", 400)
    if confirm_pwd and new_pwd != confirm_pwd:
        return await error_response("reset-password - New password and confirmation do not match", 400)
    try:
        auth_logic.reset_password(data["tenant_slug"], str(data["username"]), code, new_pwd, _client_ip())
    except AuthError as e:
        return await auth_error_response(e)
    return await success_response(
        "Password reset successful, please log in again with new password", {"redirect": "/login"}
    )


# --- authentication: console key + staff token ------------------------------------------


@user_management.route("/token/refresh", methods=["POST"])
async def refresh_token():
    """Extend the session when within the refresh window; never past the absolute cap."""
    session = auth_logic.refresh(g.session)
    return await success_response("Session active", {"expires_at": session.expires_at})


@user_management.route("/logout", methods=["POST"])
async def logout():
    """End this session. Idempotent: a missing, expired or already-ended token still answers 200."""
    if g.get("session") is not None:
        StaffSessionDAO.revoke(g.session)
        if g.get("user") is not None:
            audit.record_quietly(audit.build(AuditType.LOGOUT, target_type="user", target_id=g.user.user_id))
    return await success_response("Logged out successfully", None)


@user_management.route("/update-password", methods=["POST"])
async def update_password():
    """Change the signed-in user's own password. Their other sessions end."""
    data = await _json_object()
    if not data or not data.get("current_password") or not data.get("new_password"):
        return await error_response("current_password and new_password are required", 400)
    try:
        auth_logic.change_password(g.user, g.session, data["current_password"], data["new_password"])
    except AuthError as e:
        return await auth_error_response(e)
    return await success_response("Password updated successfully", None)


# --- users --------------------------------------------------------------------


@user_management.route("/create", methods=["POST"])
async def create_user():
    """
    Create a user. Only username, email, firstname/first_name,
    lastname/last_name, phone, role, status, mfa and client_id are read; the
    user ID is generated and no password is accepted (a set-password link is
    emailed). An email that belongs to a deleted account reactivates that
    account (200) instead of creating a new one (201). Role defaults to VIEWER.
    Email and username are unique inside the tenant (EMAIL_TAKEN / USERNAME_TAKEN).
    """
    try:
        data = await _json_object()
        if not data:
            return await error_response("payload is required", 400)
        user, created = _create_user(data, _actor())
        return await success_response(
            "User created" if created else "User reactivated", user.to_public_dict(), 201 if created else 200
        )
    except AuthError as e:
        return await auth_error_response(e)
    except Exception as e:
        logger.error("Error creating user: %s", e, exc_info=True)
        return await error_response("Error creating user", 500)


@user_management.route("/list", methods=["GET"])
async def list_users():
    import base64 as _b64
    import json as _json

    try:
        limit, cursor = parse_pagination_params(request.args)
        q = (request.args.get("q") or "").strip().lower()
        status_filter = (request.args.get("status") or "").strip()
        role_filter = (request.args.get("role") or "").strip()

        if not q and not status_filter and not role_filter:
            users, next_cursor = UserDAO.list_page(limit=limit, cursor=cursor)
            return await success_response(
                "Users retrieved successfully",
                [user.to_public_dict() for user in users],
                pagination=build_pagination(limit, cursor, next_cursor),
            )

        all_users = UserDAO.scan()
        if status_filter:
            all_users = [u for u in all_users if (getattr(u, "status", "") or "") == status_filter]
        if role_filter:
            all_users = [u for u in all_users if (getattr(u, "role", "") or "") == role_filter]
        if q:
            all_users = [
                u for u in all_users
                if q in (getattr(u, "username", "") or "").lower()
                or q in (getattr(u, "email", "") or "").lower()
                or q in (getattr(u, "firstname", "") or "").lower()
                or q in (getattr(u, "lastname", "") or "").lower()
            ]

        start = 0
        if cursor:
            try:
                start = int(_json.loads(_b64.b64decode(cursor).decode()).get("offset", 0))
            except Exception:
                start = 0
        page = all_users[start: start + limit]
        next_cursor = None
        if start + limit < len(all_users):
            next_cursor = _b64.b64encode(_json.dumps({"offset": start + limit}).encode()).decode()

        return await success_response(
            "Users retrieved successfully",
            [u.to_public_dict() for u in page],
            pagination=build_pagination(limit, cursor, next_cursor),
        )
    except Exception as e:
        logger.error("Error listing users: %s", e, exc_info=True)
        return await error_response("Error retrieving users", 500)


@user_management.route("/id/<user_id>", methods=["GET"])
async def get_by_id(user_id):
    try:
        user_logic.check_self_or_admin(_actor(), user_id)
    except AuthError as e:
        return await auth_error_response(e)
    user = UserDAO.get({"user_id": user_id})
    if not user:
        return await error_response("User not found", 404)
    return await success_response("User found", user.to_public_dict())


@user_management.route("/update/<user_id>", methods=["PUT"])
async def update_user(user_id):
    """Profile fields only: first_name/firstname, last_name/lastname, email, phone."""
    try:
        return await _update_route(
            user_id, PROFILE_FIELDS,
            hint="Role, status and MFA have their own routes.",
        )
    except Exception as e:
        logger.error("Error updating user: %s", e, exc_info=True)
        return await error_response("Error updating user", 500)


@user_management.route("/<user_id>/status", methods=["PUT"])
async def update_user_status(user_id):
    try:
        return await _update_route(user_id, ("status",), required="status")
    except Exception as e:
        logger.error("Error updating user status: %s", e, exc_info=True)
        return await error_response("Error updating user status", 500)


@user_management.route("/<user_id>/mfa", methods=["PUT"])
async def update_user_mfa(user_id):
    try:
        return await _update_route(user_id, ("mfa",), required="mfa")
    except Exception as e:
        logger.error("Error updating user MFA: %s", e, exc_info=True)
        return await error_response("Error updating user MFA", 500)


@user_management.route("/<user_id>/role", methods=["PUT"])
async def update_user_role(user_id):
    try:
        return await _update_route(user_id, ("role",), required="role")
    except Exception as e:
        logger.error("Error updating user role: %s", e, exc_info=True)
        return await error_response("Error updating user role", 500)


@user_management.route("/<user_id>/grant-admin", methods=["PUT"])
async def grant_admin(user_id):
    user = UserDAO.get({"user_id": user_id})
    if not user:
        return await error_response("User not found", 404)
    try:
        user_logic.apply_update(user, {"role": UserRole.ADMIN}, _actor())
    except AuthError as e:
        return await auth_error_response(e)
    return await success_response("User granted admin role", user.to_public_dict())


@user_management.route("/<user_id>/revoke-admin", methods=["PUT"])
async def revoke_admin(user_id):
    user = UserDAO.get({"user_id": user_id})
    if not user:
        return await error_response("User not found", 404)
    if user.role != UserRole.ADMIN:
        return await error_response("User is not an admin", 400)
    try:
        user_logic.apply_update(user, {"role": UserRole.VIEWER}, _actor())
    except AuthError as e:
        return await auth_error_response(e)
    return await success_response("User admin role revoked", user.to_public_dict())


@user_management.route("/<user_id>", methods=["DELETE"])
async def delete_user(user_id):
    user = UserDAO.get({"user_id": user_id})
    if not user:
        return await error_response("User not found", 404)
    try:
        user_logic.apply_update(user, {"status": UserStatus.DELETED}, _actor())
    except AuthError as e:
        return await auth_error_response(e)
    return await success_response("User deleted successfully", {"user_id": user_id})


@user_management.route("/<user_id>/unlock", methods=["POST"])
async def unlock_user(user_id):
    """Clear a locked-out user's login lock and failed-login counters (ADMIN+, rank rule)."""
    user = UserDAO.get({"user_id": user_id})
    if not user:
        return await error_response("User not found", 404)
    try:
        user_logic.unlock(user, _actor())
    except AuthError as e:
        return await auth_error_response(e)
    return await success_response("User unlocked", user.to_public_dict())


@user_management.route("/<user_id>/revoke-sessions", methods=["POST"])
async def revoke_user_sessions(user_id):
    """End every live session of a user (ADMIN+, rank rule)."""
    user = UserDAO.get({"user_id": user_id})
    if not user:
        return await error_response("User not found", 404)
    try:
        user_logic.check_can_act_on(_actor(), user)
    except AuthError as e:
        return await auth_error_response(e)
    count = StaffSessionDAO.revoke_all_for_user(user.tenant_id, user.user_id)
    audit.record(audit.build(AuditType.USER_SESSIONS_REVOKED, target_type="user", target_id=user.user_id,
                             changes=[audit.change("sessions_revoked", None, count)]))
    return await success_response("Sessions ended", {"user_id": user_id, "revoked": count})


@user_management.route("/bulk-create", methods=["POST"])
async def bulk_create_users():
    try:
        data = await request.get_json(silent=True)
        if not data:
            return await error_response("No data provided", 400)
        entries = data if isinstance(data, list) else [data]
        actor = _actor()
        created, errors = [], []
        for entry in entries:
            if not isinstance(entry, dict):
                errors.append({"error": "each entry must be an object"})
                continue
            try:
                user, _created = _create_user(entry, actor)
            except AuthError as e:
                errors.append({"username": entry.get("username"), "email": entry.get("email"),
                               "error": e.message, "error_code": e.error_code})
                continue
            created.append(user.to_public_dict())
        return await success_response(
            f"{len(created)} user(s) created successfully", {"created": created, "errors": errors}, 201
        )
    except Exception as e:
        logger.error("Error in bulk_create_users: %s", e, exc_info=True)
        return await error_response("Error bulk creating users", 500)


@user_management.route("/bulk-update", methods=["PUT"])
async def bulk_update_users():
    try:
        data = await request.get_json(silent=True)
        if not data:
            return await error_response("No data provided", 400)
        entries = data if isinstance(data, list) else [data]
        actor = _actor()
        updated, errors = [], []
        for entry in entries:
            if not isinstance(entry, dict) or not entry.get("user_id"):
                errors.append({"error": "user_id is required"})
                continue
            user_id = entry["user_id"]
            fields, rejected = split_fields({k: v for k, v in entry.items() if k != "user_id"}, BULK_UPDATE_FIELDS)
            if rejected:
                errors.append({"user_id": user_id, "error": _unknown_fields_error(rejected)})
                continue
            user = UserDAO.get({"user_id": user_id})
            if not user:
                errors.append({"user_id": user_id, "error": "User not found"})
                continue
            try:
                user_logic.apply_update(user, fields, actor)
            except AuthError as e:
                errors.append({"user_id": user_id, "error": e.message, "error_code": e.error_code})
                continue
            updated.append(user.to_public_dict())
        result = {"updated": updated}
        if errors:
            result["errors"] = errors
        return await success_response(f"{len(updated)} user(s) updated successfully", result)
    except Exception as e:
        logger.error("Error in bulk_update_users: %s", e, exc_info=True)
        return await error_response("Error bulk updating users", 500)
