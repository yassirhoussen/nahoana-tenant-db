"""
Staff sign-in and session routes under `/api/users` (Phase 4, docs/multi-tenancy/PHASE_04_STAFF_AUTH_SHARED_CONSOLE.md).
They are the second half of the one `/api/users` blueprint (`UserHandler`, user_management.py: a manifest prefix
belongs to exactly one blueprint), kept in their own module because they are flows, not the CRUD of a user record.

Two kinds of caller:
- public routes (login, verify-otp, resend-otp, password-rules, forgot-password, reset-password): the console key
  alone, no staff session. They declare no role (`CONSOLE_PUBLIC_ROUTES` lists them); the tenant comes from
  `tenant_slug`. Login hands out a challenge token (OTP) or an opaque staff access token that every other call
  presents as `Authorization: Bearer`.
- session routes (token/refresh, logout, update-password): a staff session, any role.

Sessions, lockout and rate limits are in src/business_logic/tenant/auth_logic.py; this module only reads the request and
answers. A refusal is an AuthError raised by the logic; the app's error mapper turns it into the response.
"""
import asyncio
import time

from quart import g, request

from src.config.config import config
from src.core.api.request_schema import parse_body
from src.core.api.response import ok
from src.core.api.schema import Schema, Str
from src.core.base_handler import endpoint
from src.dao.tenant.staff_session_dao import StaffSessionDAO
from src.exceptions import ValidationFailed
from src.models.constants import UserRole
from src.services import audit
from src.services.audit import AuditType
from src.business_logic.tenant.auth_logic import AuthLogic

FORGOT_PASSWORD_MESSAGE = "If that account exists, a reset code has been sent to its email"

_SECRET = dict(allow_blank=False, strip=False, max_length=1024)    # a password or a code is taken exactly as typed


class Login(Schema):
    tenant_slug = Str(required=True, allow_blank=False, max_length=100)
    username = Str(required=True, allow_blank=False, max_length=200)
    password = Str(required=True, **_SECRET)


class VerifyOtp(Schema):
    challenge_token = Str(required=True, **_SECRET)
    otp = Str(required=True, **_SECRET)


class ResendOtp(Schema):
    challenge_token = Str(required=True, **_SECRET)


class ForgotPassword(Schema):
    tenant_slug = Str(required=True, allow_blank=False, max_length=100)
    username = Str(required=True, allow_blank=False, max_length=200)


class ResetPassword(Schema):
    tenant_slug = Str(required=True, allow_blank=False, max_length=100)
    username = Str(required=True, allow_blank=False, max_length=200)
    reset_code = Str(required=True, **_SECRET)
    new_password = Str(**_SECRET)
    confirm_password = Str(**_SECRET)
    # older consoles' names for the two passwords: still accepted
    password = Str(**_SECRET)
    confirmPassword = Str(**_SECRET)


class UpdatePassword(Schema):
    current_password = Str(required=True, **_SECRET)
    new_password = Str(required=True, **_SECRET)


def client_ip():
    """The caller's IP as forwarded by the console (X-Client-IP is trusted, Phase 4 record 4.14)."""
    return (request.headers.get("X-Client-IP") or request.remote_addr or "unknown").strip()


class AuthEndpoints:
    """Mixed into UserHandler: the sign-in and session routes. `@endpoint` methods are registered by BaseHandler."""

    # ----- public: the console key alone --------------------------------------------------------

    @endpoint("/login", methods=["POST"], role=None, operation="users.login")
    async def login(self):
        data = await parse_body(Login)
        result = AuthLogic.login(data["tenant_slug"], data["username"], data["password"], client_ip())
        return await ok(result, "OTP required" if result["mfa_required"] else "Login successful")

    @endpoint("/verify-otp", methods=["POST"], role=None, operation="users.verify_otp")
    async def verify_otp(self):
        data = await parse_body(VerifyOtp)
        result = AuthLogic.verify_otp(data["challenge_token"], data["otp"], client_ip())
        result["redirect"] = "/dashboard"
        return await ok(result, "OTP challenge passed")

    @endpoint("/resend-otp", methods=["POST"], role=None, operation="users.resend_otp")
    async def resend_otp(self):
        data = await parse_body(ResendOtp)
        AuthLogic.resend_otp(data["challenge_token"], client_ip())
        return await ok(None, "A new OTP has been sent to the email on file")

    @endpoint("/password-rules", methods=["GET"], role=None, operation="users.password_rules")
    async def password_rules(self):
        """The password rules (lengths and reason codes), so pre-login forms need not copy the numbers."""
        from src.core.security.password_rules import rules

        return await ok(rules(), "Password rules")

    @endpoint("/forgot-password", methods=["POST"], role=None, operation="users.forgot_password")
    async def forgot_password(self):
        data = await parse_body(ForgotPassword)
        started = time.monotonic()
        AuthLogic.forgot_password(data["tenant_slug"], data["username"], client_ip())    # only a rate limit (429) is refused
        # Sending the email takes time the "no such account" case doesn't: answer no faster than a floor.
        remaining = config["STAFF_AUTH"]["FORGOT_MIN_SECONDS"] - (time.monotonic() - started)
        if remaining > 0:
            await asyncio.sleep(remaining)
        # Same answer whether or not the workspace or username exist, and no user ID.
        return await ok(None, FORGOT_PASSWORD_MESSAGE)

    @endpoint("/reset-password", methods=["POST"], role=None, operation="users.reset_password")
    async def reset_password(self):
        data = await parse_body(ResetPassword)
        new_password = data.get("new_password") or data.get("password")
        confirm = data.get("confirm_password") or data.get("confirmPassword")
        if not new_password:
            raise ValidationFailed("reset-password - tenant_slug, username, reset code and new password are required")
        if confirm and new_password != confirm:
            raise ValidationFailed("reset-password - New password and confirmation do not match")
        AuthLogic.reset_password(data["tenant_slug"], data["username"], data["reset_code"], new_password, client_ip())
        return await ok({"redirect": "/login"}, "Password reset successful, please log in again with new password")

    # ----- a staff session (console key + bearer token) ------------------------------------------

    @endpoint("/token/refresh", methods=["POST"], role=UserRole.VIEWER, operation="users.refresh_token")
    async def refresh_token(self):
        """Extend the session when within the refresh window; never past the absolute cap."""
        session = AuthLogic.refresh(g.session)
        return await ok({"expires_at": session.expires_at}, "Session active")

    @endpoint("/logout", methods=["POST"], role=UserRole.VIEWER, operation="users.logout")
    async def logout(self):
        """End this session. Idempotent: a missing, expired or already-ended token still answers 200."""
        if g.get("session") is not None:
            StaffSessionDAO.revoke(g.session)
            if g.get("user") is not None:
                audit.record_quietly(audit.build(AuditType.LOGOUT, target_type="user", target_id=g.user.user_id))
        return await ok(None, "Logged out successfully")

    @endpoint("/update-password", methods=["POST"], role=UserRole.VIEWER, operation="users.update_password")
    async def update_password(self):
        """Change the signed-in user's own password. Their other sessions end."""
        data = await parse_body(UpdatePassword)
        AuthLogic.change_password(g.user, g.session, data["current_password"], data["new_password"])
        return await ok(None, "Password updated successfully")
