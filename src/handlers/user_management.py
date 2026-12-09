"""
User (staff account) routes.

Phase 4 step 4.1 (docs/multi-tenancy/PHASE_04_STAFF_AUTH_SHARED_CONSOLE.md):
every route accepts only an explicit list of payload fields (a payload can no
longer set a role, a password hash, a one-time code or a user ID it must not
set), creation is a conditional write (it can't replace an existing user), the
password routes no longer reveal whether an email exists, and every response
uses success_response / error_response. Roles, sessions and rank guards come in
the later Phase 4 steps.
"""
import logging
import secrets
from datetime import datetime
from urllib.parse import urlencode

from quart import Blueprint, request
from werkzeug.security import check_password_hash, generate_password_hash

from src.config.config import config
from src.config.tenant_settings import current_settings
from src.dao.user_dao import UserDAO
from src.models.user import User, UserMFA, UserRole, UserStatus
from src.services.email_service import EmailService
from src.utils.payload_fields import split_fields
from src.utils.response import error_response, success_response
from src.utils.utils import build_pagination, parse_pagination_params, timebased_uuid

logger = logging.getLogger(__name__)

user_management = Blueprint("user_management", __name__)

# Fields each kind of request may set. Anything else is never copied onto a user.
PROFILE_FIELDS = ("firstname", "lastname", "first_name", "last_name", "email", "phone")
CREATE_FIELDS = PROFILE_FIELDS + ("username", "role", "status", "mfa", "client_id")
BULK_UPDATE_FIELDS = PROFILE_FIELDS + ("role", "status", "mfa")
FIELD_ALIASES = {"first_name": "firstname", "last_name": "lastname"}

GENERIC_LOGIN_ERROR = "Invalid username or password"
GENERIC_RESET_ERROR = "Invalid or expired reset code"
FORGOT_PASSWORD_MESSAGE = "If that email is registered, a reset code has been sent"

# Hash checked when the username doesn't exist, so an unknown username costs
# the same time as a wrong password.
_DUMMY_PASSWORD_HASH = generate_password_hash(secrets.token_urlsafe(16))


async def _json_object():
    """The JSON body if it is an object, else None."""
    data = await request.get_json(silent=True)
    return data if isinstance(data, dict) else None


def _normalize(fields):
    """Map the API's first_name / last_name spellings onto the model's firstname / lastname."""
    return {FIELD_ALIASES.get(k, k): v for k, v in fields.items()}


def _validate_fields(fields):
    """An error message for the first invalid value in `fields`, or None."""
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


def _unknown_fields_error(rejected, hint=""):
    return f"Field(s) not accepted by this route: {', '.join(rejected)}.{(' ' + hint) if hint else ''}"


def _email_in_use(email, exclude_user_id=None):
    users = UserDAO.get_by_secondary_key("EmailIndex", "email", email)
    return any(u.status != UserStatus.DELETED and u.user_id != exclude_user_id for u in users or [])


def _username_in_use(username, exclude_user_id=None):
    users = UserDAO.get_by_secondary_key("UsernameIndex", "username", username)
    return any(u.user_id != exclude_user_id for u in users or [])


def _user_by_email(email):
    """The non-deleted user with this email, or None."""
    if not email:
        return None
    users = UserDAO.get_by_secondary_key("EmailIndex", "email", email)
    return next((u for u in users or [] if u.status != UserStatus.DELETED), None)


def _send_set_password_email(user, reset_code):
    """Welcome / reactivation email with the set-password link. Failure is logged, never raised."""
    from src.email_template.password_reset_link import generate_password_reset_link_email

    try:
        reset_link = f"{config['ADMIN_URL'].rstrip('/')}?{urlencode({'email': user.email, 'reset_code': reset_code})}"
        plain_text, html = generate_password_reset_link_email({
            "reset_link": reset_link,
            "first_name": user.firstname,
            "timestamp": datetime.now().isoformat(),
        })
        EmailService().send_email(
            to_address=user.email,
            subject=f"Set your {current_settings().store.name} password",
            body_text=plain_text,
            body_html=html,
        )
    except Exception as e:
        logger.error(f"Failed to send set-password email to user {user.user_id}: {e}")


def _send_otp_email(user, otp):
    from src.email_template.OTP import generate_otp_email

    otp_text, otp_html = generate_otp_email({
        "otp": otp,
        "first_name": user.firstname,
        "timestamp": datetime.now().isoformat(),
    })
    EmailService().send_email(
        to_address=user.email,
        subject="Your OTP Code",
        body_text=otp_text,
        body_html=otp_html,
    )


def _create_user(data, taken_usernames=(), taken_emails=()):
    """
    Create one user from a payload, or reactivate a deleted account that has
    the same email. Only CREATE_FIELDS are read: the user ID is always
    generated, and the password, one-time codes and tenant are never taken
    from the payload.

    Returns (user, created, error): `created` is False for a reactivation.
    taken_usernames / taken_emails are values already used earlier in the same
    bulk request (an index lookup can miss a record written a moment ago).
    """
    fields, _ignored = split_fields(data, CREATE_FIELDS)
    fields = _normalize(fields)
    if not fields.get("email") or not fields.get("username"):
        return None, False, "email and username are required"
    error = _validate_fields(fields)
    if error:
        return None, False, error
    fields.setdefault("role", UserRole.VIEWER)
    fields.setdefault("status", UserStatus.ACTIVE)
    fields.setdefault("mfa", UserMFA.EMAIL)

    same_email = UserDAO.get_by_secondary_key("EmailIndex", "email", fields["email"]) or []
    deleted = next((u for u in same_email if u.status == UserStatus.DELETED), None)
    if fields["username"] in taken_usernames or _username_in_use(
        fields["username"], exclude_user_id=deleted.user_id if deleted else None
    ):
        return None, False, "Username already exists"
    if fields["email"] in taken_emails or any(u.status != UserStatus.DELETED for u in same_email):
        return None, False, "Email already exists"

    reset_code = timebased_uuid()
    placeholder_hash = generate_password_hash(timebased_uuid(64))  # replaced through the set-password link
    if deleted is not None:
        user, created = deleted, False
        for name, value in fields.items():
            setattr(user, name, value)
        user.password_hash = placeholder_hash
        user.clear_otp()
        user.updated_at = datetime.now()
    else:
        user, created = User(password_hash=placeholder_hash, **fields), True
    user.set_reset_code(reset_code)

    if created:
        if not UserDAO.create_if_absent(user, "attribute_not_exists(user_id)"):
            return None, False, "Could not create the user, please retry"
    else:
        UserDAO.save(user)
    _send_set_password_email(user, reset_code)
    return user, created, None


def _apply_update(user, fields):
    """Set validated `fields` on a user and save. Returns an error message, or None."""
    fields = _normalize(fields)
    error = _validate_fields(fields)
    if error:
        return error
    if "email" in fields and fields["email"] != user.email and _email_in_use(fields["email"], user.user_id):
        return "Email already exists"
    for name, value in fields.items():
        setattr(user, name, value)
    UserDAO.save(user)
    return None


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
    error = _apply_update(user, fields)
    if error:
        return await error_response(error, 400)
    return await success_response("User updated", user.to_public_dict())


# --- authentication ---------------------------------------------------------


@user_management.route("/login", methods=["POST"])
async def login():
    data = await _json_object()
    if not data or not data.get("username") or not data.get("password"):
        return await error_response("username and password are required", 400)
    users = UserDAO.get_by_secondary_key("UsernameIndex", "username", data["username"])
    user = users[0] if users else None
    if not user:
        check_password_hash(_DUMMY_PASSWORD_HASH, str(data["password"]))
        return await error_response(GENERIC_LOGIN_ERROR, 401)
    if not user.is_active or not check_password_hash(user.password_hash, str(data["password"])):
        return await error_response(GENERIC_LOGIN_ERROR, 401)

    if user.mfa != UserMFA.NONE:
        otp = f"{secrets.randbelow(1_000_000):06d}"
        user.set_otp(otp)
        UserDAO.save(user)
        _send_otp_email(user, otp)
        return await success_response(
            None,
            {"mfa_required": True, "mfa_type": user.mfa, "user_id": user.user_id, "role": user.role},
        )
    return await success_response("Login successful", user.to_public_dict())


@user_management.route("/verify-otp", methods=["POST"])
async def verify_otp():
    data = await _json_object()
    if not data or not data.get("user_id") or not data.get("otp"):
        return await error_response("Missing user_id or otp in request data", 400)
    user = UserDAO.get({"user_id": data["user_id"]})
    if not user or not user.otp:
        return await error_response("User not found or OTP not set", 404)
    if not user.is_otp_valid(str(data["otp"])):
        return await error_response("OTP challenge - Invalid or expired OTP - please request new token", 400)
    user.clear_otp()
    UserDAO.save(user)
    return await success_response("OTP challenge passed", {"redirect": "/dashboard", "user": user.to_public_dict()})


@user_management.route("/resend-otp/<user_id>", methods=["GET"])
async def resend_otp(user_id):
    user = UserDAO.get({"user_id": user_id})
    if not user or user.status == UserStatus.DELETED:
        return await error_response("User not found", 404)
    otp = f"{secrets.randbelow(1_000_000):06d}"
    user.set_otp(otp)
    UserDAO.save(user)
    _send_otp_email(user, otp)
    return await success_response("A new OTP has been sent to the email on file", {"user_id": user.user_id})


@user_management.route("/forgot-password", methods=["POST"])
async def forgot_password():
    data = await _json_object()
    if not data or not data.get("email"):
        return await error_response("Email is required", 400)
    user = _user_by_email(data["email"])
    if user:
        reset_code = timebased_uuid()
        user.clear_otp()
        user.clear_reset_code()
        user.set_reset_code(reset_code)
        UserDAO.save(user)
        from src.email_template.password_reset import generate_password_reset_email

        reset_text, reset_html = generate_password_reset_email({
            "reset_code": reset_code,
            "first_name": user.firstname,
            "timestamp": datetime.now().isoformat(),
        })
        EmailService().send_email(
            to_address=user.email,
            subject="Your Password Reset Code",
            body_text=reset_text,
            body_html=reset_html,
        )
    # Same answer whether or not the email is registered, and no user ID.
    return await success_response(FORGOT_PASSWORD_MESSAGE, None)


@user_management.route("/reset-password", methods=["POST"])
async def reset_password():
    data = await _json_object()
    if not data:
        return await error_response("payload is required", 400)
    code = data.get("reset_code")
    new_pwd = data.get("new_password") or data.get("password")
    confirm_pwd = data.get("confirm_password") or data.get("confirmPassword")
    if not code or not new_pwd:
        return await error_response("reset-password - Reset code and new password are required", 400)
    if confirm_pwd and new_pwd != confirm_pwd:
        return await error_response("reset-password - New password and confirmation do not match", 400)
    user = _user_by_email(data.get("email"))
    if not user or not user.is_reset_code_valid(str(code)):
        return await error_response(GENERIC_RESET_ERROR, 400)
    user.password_hash = generate_password_hash(new_pwd)
    user.clear_reset_code()
    user.clear_otp()
    UserDAO.save(user)

    try:
        from src.email_template.password_changed import generate_password_changed_email

        plain_text, html = generate_password_changed_email({
            "first_name": user.firstname,
            "timestamp": datetime.now().isoformat(),
        })
        EmailService().send_email(
            to_address=user.email,
            subject=f"Your {current_settings().store.name} password was changed",
            body_text=plain_text,
            body_html=html,
        )
    except Exception as e:
        logger.error(f"Failed to send password-changed email to user {user.user_id}: {e}")

    return await success_response(
        "Password reset successful, please log in again with new password", {"redirect": "/login"}
    )


@user_management.route("/update-password", methods=["POST"])
async def update_password():
    data = await _json_object()
    if not data or not data.get("user_id") or not data.get("current_password") or not data.get("new_password"):
        return await error_response("user_id, current_password and new_password are required", 400)
    user = UserDAO.get({"user_id": data["user_id"]})
    if not user or not check_password_hash(user.password_hash, str(data["current_password"])):
        return await error_response("Invalid current password", 401)
    user.password_hash = generate_password_hash(data["new_password"])
    UserDAO.save(user)
    return await success_response("Password updated successfully", None)


@user_management.route("/logout", methods=["GET"])
async def logout():
    return await success_response("Logged out successfully", None)


# --- users --------------------------------------------------------------------


@user_management.route("/create", methods=["POST"])
async def create_user():
    """
    Create a user. Only username, email, firstname/first_name,
    lastname/last_name, phone, role, status, mfa and client_id are read; the
    user ID is generated and no password is accepted (a set-password link is
    emailed). An email that belongs to a deleted account reactivates that
    account (200) instead of creating a new one (201). Role defaults to VIEWER.
    """
    try:
        data = await _json_object()
        if not data:
            return await error_response("payload is required", 400)
        user, created, error = _create_user(data)
        if error:
            return await error_response(error, 400)
        return await success_response(
            "User created" if created else "User reactivated", user.to_public_dict(), 201 if created else 200
        )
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
    user.role = UserRole.ADMIN
    UserDAO.save(user)
    return await success_response("User granted admin role", user.to_public_dict())


@user_management.route("/<user_id>/revoke-admin", methods=["PUT"])
async def revoke_admin(user_id):
    user = UserDAO.get({"user_id": user_id})
    if not user:
        return await error_response("User not found", 404)
    if user.role != UserRole.ADMIN:
        return await error_response("User is not an admin", 400)
    user.role = UserRole.VIEWER
    UserDAO.save(user)
    return await success_response("User admin role revoked", user.to_public_dict())


@user_management.route("/<user_id>", methods=["DELETE"])
async def delete_user(user_id):
    user = UserDAO.get({"user_id": user_id})
    if not user:
        return await error_response("User not found", 404)
    user.status = UserStatus.DELETED
    UserDAO.save(user)
    return await success_response("User deleted successfully", {"user_id": user_id})


@user_management.route("/bulk-create", methods=["POST"])
async def bulk_create_users():
    try:
        data = await request.get_json(silent=True)
        if not data:
            return await error_response("No data provided", 400)
        entries = data if isinstance(data, list) else [data]
        created, errors = [], []
        usernames, emails = set(), set()
        for entry in entries:
            if not isinstance(entry, dict):
                errors.append({"error": "each entry must be an object"})
                continue
            user, _created, error = _create_user(entry, usernames, emails)
            if error:
                errors.append({"username": entry.get("username"), "email": entry.get("email"), "error": error})
                continue
            usernames.add(user.username)
            emails.add(user.email)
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
            error = _apply_update(user, fields)
            if error:
                errors.append({"user_id": user_id, "error": error})
                continue
            updated.append(user.to_public_dict())
        result = {"updated": updated}
        if errors:
            result["errors"] = errors
        return await success_response(f"{len(updated)} user(s) updated successfully", result)
    except Exception as e:
        logger.error("Error in bulk_update_users: %s", e, exc_info=True)
        return await error_response("Error bulk updating users", 500)
