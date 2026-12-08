from datetime import datetime, timedelta
from quart import Blueprint, request, jsonify
from src.dao.user_dao import UserDAO
from src.models.user import User, UserRole, UserStatus, UserMFA
from werkzeug.security import generate_password_hash, check_password_hash
from src.utils.response import success_response, error_response
from src.utils.utils import parse_pagination_params, build_pagination
from src.services.email_service import EmailService
from src.config.config import config
from src.config.tenant_settings import current_settings
import uuid
import secrets
from urllib.parse import urlencode
import json

from src.utils.utils import timebased_uuid
import logging
logger = logging.getLogger(__name__)

user_management = Blueprint("user_management", __name__)

# @user_management.before_request
# async def before_request():
#     """
#     This function runs before each request to the user management endpoints.
#     You can use it to set up things like database connections, user sessions, etc.
#     """
#     # Example: Initialize database connection or check user session
#     if 'user' not in session:
#         session['user'] = None


# User Login
# This endpoint handles user login, checking credentials and managing MFA.
# It returns a message indicating success or failure, and if MFA is required.
@user_management.route("/login", methods=["POST"])
async def login():
    data = await request.get_json()
    logger.debug(f"Login data: {data}")
    # Search user by username 0 ==- return a list of Users
    users = UserDAO.get_by_secondary_key(
        "UsernameIndex", "username", data.get("username")
    )
    user = users[0] if users else None
    if not user:
        return jsonify({"error": "Invalid username or password"}), 401
    # Check if user is active
    if not user.is_active:
        return jsonify({"error": "Invalid username or password"}), 401
    else:
        if not user or not check_password_hash(
            user.password_hash, data.get("password")
        ):
            return jsonify({"error": "Invalid username or password"}), 401
        # MFA check
        if user.mfa != UserMFA.NONE:
            otp = f"{secrets.randbelow(1_000_000):06d}"
            user.set_otp(otp)  # Store OTP and set expiry_date for it in user record
            UserDAO.save(user)
            logger.debug(f"Sending OTP to user: {user.user_id}")
            # In production, send OTP via email/SMS
            from src.email_template.OTP import generate_otp_email

            otp_text, otp_html = generate_otp_email(
                {
                    "otp": otp,
                    "first_name": getattr(user, "first_name", "") or "",
                    "timestamp": datetime.now().isoformat(),
                }
            )
            EmailService().send_email(
                to_address=user.email,
                subject="Your OTP Code",
                body_text=otp_text,
                body_html=otp_html,
            )
            # set_session_user(user.user_id)  # Start session here
            # return jsonify({"mfa_required": True, "mfa_type": user.mfa, "redirect": "/mfa-challenge", "user_id": user.user_id})
            return await success_response(
                None,
                {
                    "mfa_required": True,
                    "mfa_type": user.mfa,
                    "user_id": user.user_id,
                    "role": user.role,
                },
            )

        # return await render_template("core/index.html", user=user)
        return await success_response("Login successful", user.to_public_dict())


# MFA Verification
# This endpoint is called after the user has received the OTP and entered it in the frontend.
# It verifies the OTP and completes the login process.
@user_management.route("/verify-otp", methods=["POST"])
async def verify_otp():
    data = await request.get_json()
    logger.debug(f"Verify OTP for user: {(data or {}).get('user_id')}")
    error_message = ""
    success_message = ""
    if not data.get("user_id") or not data.get("otp"):
        error_message = "Missing user_id or otp in request data"
        logger.error(f"Error: {error_message}")
        return jsonify({"error": error_message}), 400
    # Search user by user_id
    user = UserDAO.get({"user_id": data.get("user_id")})
    if not user or not hasattr(user, "otp"):
        error_message = "User not found or OTP not set"
        logger.error(f"Error: {error_message}")
        return jsonify({"error": error_message}), 404
    # OTP is valid, remove it
    if user.is_otp_valid(data.get("otp")):
        user.clear_otp()
        UserDAO.save(user)
        # start_session(user) # Start session with user data
        return jsonify(
            {
                "message": "OTP challenge passed",
                "redirect": "/dashboard",
                "user": user.to_public_dict(),
            }
        )
    else:
        return (
            jsonify(
                {
                    "error": "OTP challenge - Invalid or expired OTP - please request new token"
                }
            ),
            400,
        )


# MFA resent
# This endpoint allows the user to request a new OTP if the previous one has expired or was not received.
@user_management.route("/resend-otp/<user_id>", methods=["GET"])
async def resend_otp(user_id):
    user = UserDAO.get({"user_id": user_id})
    if not user or user.status == UserStatus.DELETED:
        return jsonify({"error": "User not found"}), 404
    otp = f"{secrets.randbelow(1_000_000):06d}"
    user.clear_otp()  # Clear any existing OTP
    user.set_otp(otp)  # Store OTP and set expiry_date for it in user record
    logger.debug(f"Sending OTP to user: {user.user_id}")
    UserDAO.save(user)
    # In production, send new OTP via email/SMS
    from src.email_template.OTP import generate_otp_email

    otp_text, otp_html = generate_otp_email(
        {
            "otp": otp,
            "first_name": getattr(user, "first_name", "") or "",
            "timestamp": datetime.now().isoformat(),
        }
    )
    EmailService().send_email(
        to_address=user.email,
        subject="Your OTP Code",
        body_text=otp_text,
        body_html=otp_html,
    )
    return jsonify(
        {
            "message": "New OTP sent as been sent to email on file",
            "user_id": user.user_id,
        }
    )


# Password Reset Request
# This endpoint allows users to request a password reset by providing their email.
# This endpoint is used to initiate a password reset process.
# it update the user record with a temporary password and sets the reset code.
# The reset code is used to verify the user's identity when they attempt to reset their password.
# In production, you would send this code via email.
@user_management.route("/forgot-password", methods=["POST"])
async def forgot_password():
    data = await request.get_json()
    logger.debug(f"Forgot password data: {data}")
    if not data.get("email"):
        return jsonify({"error": "Email is required"}), 400
    users = UserDAO.get_by_secondary_key("EmailIndex", "email", data.get("email"))
    if not users:
        return jsonify({"error": "Email not found"}), 404
    user = users[0]
    if not user or user.status == UserStatus.DELETED:
        return jsonify({"error": "Email not found"}), 404
    reset_code = timebased_uuid()  # Generate a time-based UUID as reset code
    user.clear_otp()  # Clear any existing OTP
    user.clear_reset_code()  # Clear any existing reset code
    user.set_reset_code(
        reset_code
    )  # Store reset code and set expiry_date for it in user record
    user.updated_at = datetime.now()  # Update the timestamp
    logger.debug(f"Sending reset code to user: {user.user_id}")
    UserDAO.save(user)
    logger.debug(f"User {user.to_public_dict()}")
    from src.email_template.password_reset import generate_password_reset_email

    reset_text, reset_html = generate_password_reset_email(
        {
            "reset_code": reset_code,
            "first_name": user.first_name if hasattr(user, "first_name") else "",
            "timestamp": datetime.now().isoformat(),
        }
    )
    EmailService().send_email(
        to_address=user.email,
        subject="Your Password Reset Code",
        body_text=reset_text,
        body_html=reset_html,
    )
    return jsonify({"message": "Password reset code sent", "user_id": user.user_id})


# Password Reset Confirmation
# This endpoint is called to reset the user's password using the reset code.
# It checks the reset code and updates the password if valid.
@user_management.route("/reset-password", methods=["POST"])
async def reset_password():
    data = await request.get_json()
    logger.debug(f"Reset password data: {data}")
    code = data.get("reset_code")
    new_pwd = data.get("new_password") or data.get("password")
    confirm_pwd = data.get("confirm_password") or data.get("confirmPassword")
    if not code or not new_pwd:
        return (
            jsonify(
                {"error": "reset-password - Reset code and new password are required"}
            ),
            400,
        )
    if confirm_pwd and new_pwd != confirm_pwd:
        return (
            jsonify(
                {"error": "reset-password - New password and confirmation do not match"}
            ),
            400,
        )
    users = UserDAO.get_by_secondary_key("EmailIndex", "email", data.get("email"))
    if not users:
        return jsonify({"error": "reset-password - Email not found"}), 404
    user = users[0]
    logger.debug(f"user: {user.to_public_dict()} ")
    if not user or user.status == UserStatus.DELETED:
        return jsonify({"error": "reset-password - User not found"}), 404
    if not user.is_reset_code_valid(code):
        return jsonify({"error": "reset-password - Invalid or expired reset code"}), 400
    user.password_hash = generate_password_hash(new_pwd)
    user.clear_reset_code()  # Clear the reset code after successful reset
    user.updated_at = datetime.now()  # Update the timestamp
    logger.debug(f"Password reset successful for user: {user.user_id}, email: {user.email}")
    UserDAO.save(user)

    try:
        from src.email_template.password_changed import generate_password_changed_email

        plain_text, html = generate_password_changed_email(
            {
                "first_name": user.first_name if hasattr(user, "first_name") else "",
                "timestamp": datetime.now().isoformat(),
            }
        )
        EmailService().send_email(
            to_address=user.email,
            subject=f"Your {current_settings().store.name} password was changed",
            body_text=plain_text,
            body_html=html,
        )
    except Exception as e:
        logger.error(f"Failed to send password-changed email to {user.email}: {e}")

    return (
        jsonify(
            {
                "message": "Password reset successful, please log in again with new password",
                "redirect": "/login",
            }
        ),
        200,
    )


# Update User Password
# This endpoint allows users to update their password by providing the current password and the new password.
# It checks the current password and updates it if valid.
@user_management.route("/update-password", methods=["POST"])
async def update_password():
    data = await request.get_json()
    user = UserDAO.get({"user_id": data.get("user_id")})
    if not user or not check_password_hash(
        user.password_hash, data.get("current_password")
    ):
        return jsonify({"error": "Invalid current password"}), 401
    user.password_hash = generate_password_hash(data.get("new_password"))
    UserDAO.save(user)
    return jsonify({"message": "Password updated successfully"})


# logout
# This endpoint allows users to log out by clearing the session.
@user_management.route("/logout", methods=["GET"])
async def logout():
    # delete_session_user()
    return jsonify({"message": "Logged out successfully"})


@user_management.route("/create", methods=["POST"])
async def create_user():
    """
    This endpoint creates a new user in the system.
    It expects a JSON payload with user details and returns the created user details.
    If the user is created successfully, it returns a JSON object with user details:
    {
        "user_id": "123",
        "username": "john_doe", 
        "email": "qwerty@qwerty.com",
        ... other user fields
    }
    If there is an error, it returns a JSON object with an error message:
    {
        "error": "Username already exists"
    }
    Args:
        user_id (String): User ID to create.
        username (String): Username for the new user.
        email (String): Email for the new user.
        password (String): Password for the new user.
        role (String): Role for the new user (default is USER).
        status (String): Status for the new user (default is ACTIVE).
        mfa (String): Multi-factor authentication method (default is EMAIL).
        phone (String, optional): Phone number for the new user.
        reset_code (String, optional): Reset code for password reset.
        reset_code_expiry (String, optional): Expiry time for the reset code.
        otp_secret (String, optional): OTP secret for OTP-based MFA.
        otp (String, optional): OTP for MFA.
        otp_expiry (String, optional): Expiry time for the OTP.
        created_at (String, optional): Creation timestamp.
        updated_at (String, optional): Last update timestamp.
        client_id (String, optional): Client ID associated with the user.
    Returns:
        _type_: _description_
    """
    try:
        data = await request.get_json()
        if not data.get("email") or not data.get("username"):
            return jsonify({"error": "Email and username are required"}), 400
        usernames = UserDAO.get_by_secondary_key("UsernameIndex", "username", data["username"])
        if usernames and len(usernames) > 0:
            return jsonify({"error": "Username already exists"}), 400
        emails = UserDAO.get_by_secondary_key("EmailIndex", "email", data["email"])
        if emails and len(emails) > 0:
            if emails[0].status == UserStatus.DELETED:
                # Reuse the existing record for a previously-deleted email
                reset_code = timebased_uuid()
                data["user_id"] = emails[0].user_id
                data["status"] = UserStatus.ACTIVE
                data["password_hash"] = generate_password_hash(timebased_uuid(64))
                data.pop("password", None)
                user = User.from_dict(data)
                user.clear_otp()
                user.clear_reset_code()
                user.set_reset_code(reset_code)
                user.updated_at = datetime.now()
                reset_link = f"{config['ADMIN_URL'].rstrip('/')}?{urlencode({'email': user.email, 'reset_code': reset_code})}"
                logger.debug(f"Sending reset link to user: {user.user_id}, email: {user.email}")
                UserDAO.save(user)
                from src.email_template.password_reset_link import generate_password_reset_link_email
                plain_text, html = generate_password_reset_link_email({
                    "reset_link": reset_link,
                    "first_name": getattr(user, "first_name", ""),
                    "timestamp": datetime.now().isoformat(),
                })
                EmailService().send_email(
                    to_address=user.email,
                    subject=f"Set your {current_settings().store.name} password",
                    body_text=plain_text,
                    body_html=html,
                )
                return jsonify(user.to_public_dict()), 200
            else:
                return jsonify({"error": "Email already exists"}), 400
        if not data.get("role"):
            data["role"] = UserRole.USER
        if not data.get("status"):
            data["status"] = UserStatus.ACTIVE
        if not data.get("mfa"):
            data["mfa"] = UserMFA.EMAIL
        if not data.get("user_id"):
            data["user_id"] = User.generate_object_id()
        reset_code = timebased_uuid()
        data.pop("password", None)
        data["password_hash"] = generate_password_hash(timebased_uuid(64))
        user = User.from_dict(data)
        user.set_reset_code(reset_code)
        UserDAO.save(user)
        reset_link = f"{config['ADMIN_URL'].rstrip('/')}?{urlencode({'email': user.email, 'reset_code': reset_code})}"
        logger.debug(f"Sending reset link to new user: {user.user_id}, email: {user.email}")
        from src.email_template.password_reset_link import generate_password_reset_link_email
        plain_text, html = generate_password_reset_link_email({
            "reset_link": reset_link,
            "first_name": getattr(user, "first_name", ""),
            "timestamp": datetime.now().isoformat(),
        })
        EmailService().send_email(
            to_address=user.email,
            subject=f"Set your {current_settings().store.name} password",
            body_text=plain_text,
            body_html=html,
        )
        return jsonify(user.to_public_dict()), 201
    except Exception as e:
        return jsonify({"error": f"Error creating user: {str(e)}"}), 500
    



@user_management.route("/list", methods=["GET"])
async def list_users():
    import base64 as _b64
    import json as _json
    try:
        limit, cursor = parse_pagination_params(request.args)
        q = (request.args.get("q") or "").strip().lower()
        status_filter = (request.args.get("status") or "").strip()
        role_filter   = (request.args.get("role") or "").strip()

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
        page = all_users[start : start + limit]
        next_cursor = None
        if start + limit < len(all_users):
            next_cursor = _b64.b64encode(_json.dumps({"offset": start + limit}).encode()).decode()

        return await success_response(
            "Users retrieved successfully",
            [u.to_public_dict() for u in page],
            pagination=build_pagination(limit, cursor, next_cursor),
        )
    except Exception as e:
        return await error_response(f"Error retrieving users: {str(e)}", 500)


@user_management.route("/id/<user_id>", methods=["GET"])
async def get_by_id(user_id):
    user = UserDAO().get({"user_id": user_id})
    if not user:
        return await error_response("User not found", 404)
    else:
        return await success_response("User found", user.to_public_dict())


# will only update the lastname, firstname, email, phone number for the user
@user_management.route("/update/<user_id>", methods=["PUT"])
async def update_user(user_id):
    try:
        data = await request.get_json()
        if not data:
            return await error_response("payload is required", 400)
        return await _update_user_by(user_id, data)
    except Exception as e:
        logger.error("Error in update_invoice_status: %s", e)
        return await error_response(str(e), 500)


@user_management.route("/<user_id>/status", methods=["PUT"])
async def update_user_status(user_id):
    try:
        data = await request.get_json()
        if not data:
            return await error_response("payload is required", 400)
        if "status" in data:
            valid_status = [
                UserStatus.ACTIVE,
                UserStatus.INACTIVE,
                UserStatus.SUSPENDED,
                UserStatus.DELETED,
            ]
            if data["status"] not in valid_status:
                return await error_response(
                    f"Invalid status. Must be one of: {', '.join(valid_status)}", 400
                )
            return await _update_user_by(user_id, data)
        return await error_response("status is required", 400)
    except Exception as e:
        logger.error("Error in update_user_status: %s", e, exc_info=True)
        return await error_response(str(e), 500)


# payload like { user_id: id, mfa:  email }
@user_management.route("/<user_id>/mfa", methods=["PUT"])
async def update_user_mfa(user_id):
    try:
        data = await request.get_json()
        if not data:
            return await error_response("payload is required", 400)
        if "mfa" in data:
            valid_mfa = [
                UserMFA.NONE,
                UserMFA.EMAIL,
                UserMFA.SMS,
                UserMFA.PUSH,
                UserMFA.OTP,
            ]
            if data["mfa"] not in valid_mfa:
                return await error_response(
                    f"Invalid mfa. Must be one of: {', '.join(valid_mfa)}", 400
                )
            return await _update_user_by(user_id, data)
    except Exception as e:
        logger.error("Error in update_invoice_status: %s", e)
        return await error_response(str(e), 500)


# paylaod looks like this: { role: 'SUPER_ADMIN' }
@user_management.route("/<user_id>/role", methods=["PUT"])
async def update_user_role(user_id):
    try:
        data = await request.get_json()
        if not data:
            return await error_response("payload is required", 400)
        if "role" in data:
            valid_roles = [
                UserRole.SUPER_ADMIN,
                UserRole.ADMIN,
                UserRole.MANAGER,
                UserRole.VIEWER,
            ]
            if data["role"] not in valid_roles:
                return await error_response(
                    f"Invalid role. Must be one of: {', '.join(valid_roles)}", 400
                )
            return await _update_user_by(user_id, data)

    except Exception as e:
        logger.error("Error in update_invoice_status: %s", e)
        return await error_response(str(e), 500)


async def _update_user_by(user_id, data):
    try:
        if user_id:
            user = UserDAO().get({"user_id": user_id})
            if not user:
                return await error_response("User not found with that Id", 404)
            else:
                for key, value in data.items():
                    setattr(user, key, value)
                UserDAO().save(user)
                return await success_response("User updated", user.to_public_dict())
        else:
            return await error_response("User Id is required", 404)
    except Exception as e:
        logger.error("Error in update_invoice_status: %s", e)
        return await error_response(str(e), 500)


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
    user.role = UserRole.USER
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
        data = await request.get_json()
        if not data:
            return await error_response("No data provided", 400)
        entries = data if isinstance(data, list) else [data]
        if not entries:
            return await error_response("No users provided", 400)
        from src.email_template.password_reset_link import generate_password_reset_link_email
        created = []
        errors = []
        for entry in entries:
            if not entry.get("email") or not entry.get("username"):
                errors.append({"entry": entry, "error": "email and username are required"})
                continue
            usernames = UserDAO.get_by_secondary_key("UsernameIndex", "username", entry["username"])
            if usernames:
                errors.append({"username": entry["username"], "error": "Username already exists"})
                continue
            emails = UserDAO.get_by_secondary_key("EmailIndex", "email", entry["email"])
            if emails and emails[0].status != UserStatus.DELETED:
                errors.append({"email": entry["email"], "error": "Email already exists"})
                continue
            if not entry.get("role"):
                entry["role"] = UserRole.USER
            if not entry.get("status"):
                entry["status"] = UserStatus.ACTIVE
            if not entry.get("mfa"):
                entry["mfa"] = UserMFA.EMAIL
            if not entry.get("user_id"):
                entry["user_id"] = User.generate_object_id()
            reset_code = timebased_uuid()
            entry.pop("password", None)
            entry["password_hash"] = generate_password_hash(timebased_uuid(64))
            user = User.from_dict(entry)
            user.set_reset_code(reset_code)
            UserDAO.save(user)
            reset_link = f"{config['ADMIN_URL'].rstrip('/')}?{urlencode({'email': user.email, 'reset_code': reset_code})}"
            try:
                plain_text, html = generate_password_reset_link_email({
                    "reset_link": reset_link,
                    "first_name": getattr(user, "first_name", ""),
                    "timestamp": datetime.now().isoformat(),
                })
                EmailService().send_email(
                    to_address=user.email,
                    subject=f"Set your {current_settings().store.name} password",
                    body_text=plain_text,
                    body_html=html,
                )
            except Exception as email_err:
                logger.error(f"Failed to send welcome email to {user.email}: {email_err}")
            created.append(user.to_public_dict())
        return await success_response(f"{len(created)} user(s) created successfully", {"created": created, "errors": errors}, 201)
    except Exception as e:
        logger.error("Error in bulk_create_users: %s", e)
        return await error_response(f"Error bulk creating users: {str(e)}", 500)


@user_management.route("/bulk-update", methods=["PUT"])
async def bulk_update_users():
    try:
        data = await request.get_json()
        if not data:
            return await error_response("No data provided", 400)
        entries = data if isinstance(data, list) else [data]
        if not entries:
            return await error_response("No users provided", 400)
        updated = []
        errors = []
        for entry in entries:
            user_id = entry.get("user_id")
            if not user_id:
                errors.append({"entry": entry, "error": "user_id is required"})
                continue
            user = UserDAO().get({"user_id": user_id})
            if not user:
                errors.append({"user_id": user_id, "error": "User not found"})
                continue
            for key, value in entry.items():
                if key != "user_id":
                    setattr(user, key, value)
            UserDAO().save(user)
            updated.append(user.to_public_dict())
        result = {"updated": updated}
        if errors:
            result["errors"] = errors
        return await success_response(f"{len(updated)} user(s) updated successfully", result)
    except Exception as e:
        logger.error("Error in bulk_update_users: %s", e)
        return await error_response(f"Error bulk updating users: {str(e)}", 500)

