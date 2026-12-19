"""
Staff users of a tenant: `/api/users` (docs/multi-tenancy/PHASE_04_STAFF_AUTH_SHARED_CONSOLE.md).

One `BaseHandler` serves the user records (list, get, create, update, soft delete, bulk create and update) plus the
account actions (status, MFA, role, grant/revoke admin, unlock, end sessions). The sign-in and session routes of the same
URL prefix are the `AuthEndpoints` mixin (user_auth.py): a manifest prefix belongs to exactly one blueprint.

What this handler does *not* use of BaseHandler is deliberate, and every rule is in `src/business_logic/tenant/user_logic.py`:
- no standard audit event: user_logic writes its own (USER_CREATED, ROLE_CHANGED, ...) in the same transaction as the
  change, with the claim rows that keep email and username unique;
- create, update and delete go through user_logic (rank rules, last-admin rule, email-or-username claims, ending the
  sessions of a user whose role, status or MFA changed), never `dao.save` directly;
- no ETag: a user's answer is `to_public_dict()`, which never carries a password hash, code or session.

Roles: list is ADMIN; get and update are VIEWER because a user reads and edits their own account (user_logic's
`check_self_or_admin` / `check_can_act_on` decide below ADMIN); everything that creates, deletes or changes access is ADMIN.
"""
from quart import g

from src.business_logic.tenant.user_logic import Actor
from src.core.api.request_schema import parse_body
from src.core.api.response import created, ok
from src.core.api.schema import Enum, Raw, Schema, Str
from src.core.base_handler import DEFAULT_PATHS, BaseHandler, endpoint
from src.dao.tenant.staff_session_dao import StaffSessionDAO
from src.dao.tenant.user_dao import UserDAO
from src.exceptions import AuthError, NotFound, ValidationFailed
from src.handlers.tenant.user_auth import AuthEndpoints
from src.models.constants import UserMFA, UserRole, UserStatus
from src.models.tenant.user import User
from src.services import audit, staff_email
from src.services.audit import AuditType
from src.utils.tenant_context import get_current_tenant
from src.business_logic.tenant.user_logic import UserLogic


class UserProfile(Schema):
    """What a user may change about themself. `first_name` / `last_name` are the same fields as the model's."""
    firstname = Str(max_length=100)
    lastname = Str(max_length=100)
    first_name = Str(max_length=100)
    last_name = Str(max_length=100)
    email = Str(max_length=254)
    phone = Str(max_length=40)


class UserCreate(UserProfile):
    """No password and no user id: a set-password link is emailed and the id is generated. A field that is not
    declared (user_id, password_hash, otp, tenant_id, ...) is dropped, never copied onto the user, as create always did."""
    ignore_unknown = True
    username = Str(required=True, allow_blank=False)           # the 3 to 64 character rule is user_logic's, with its own message
    email = Str(required=True, allow_blank=False, max_length=254)
    role = Enum(UserRole.ALL)
    status = Enum(UserStatus.ALL)
    mfa = Enum(UserMFA.ALL)
    client_id = Str(max_length=100)


class UserBulkUpdate(UserProfile):
    user_id = Str()
    role = Enum(UserRole.ALL)
    status = Enum(UserStatus.ALL)
    mfa = Enum(UserMFA.ALL)


class UserStatusChange(Schema):
    status = Enum(UserStatus.ALL, required=True)


class UserMfaChange(Schema):
    mfa = Enum(UserMFA.ALL, required=True)


class UserRoleChange(Schema):
    role = Enum(UserRole.ALL, required=True)


class UserOut(Schema):
    """A user as the API shows it: `User.to_public_dict()` (no hash, code or session), plus `locked`."""
    user_id = Str()
    tenant_id = Str()
    username = Str()
    email = Str()
    phone = Str()
    firstname = Str()
    lastname = Str()
    client_id = Str()
    role = Str()
    status = Str()
    mfa = Str()
    created_at = Raw()
    updated_at = Raw()
    otp_expiry = Raw()
    last_login_at = Raw()
    last_failed_login_at = Raw()
    failed_login_count = Raw()
    locked_until = Raw()
    locked = Raw()

    @classmethod
    def dump(cls, user):
        return user.to_public_dict()


def _actor():
    return Actor.from_request(g)


def _create_user(data, actor):
    """
    Create one user (or reactivate a deleted account) and email the set-password link. Only the schema's fields are
    read: the user ID is always generated, and the password, one-time codes and tenant never come from the payload.
    Returns (user, created); raises UserRuleError.
    """
    user, created_new, reset_code = UserLogic.create_user(dict(data), actor)
    staff_email.send_set_password_email(user, reset_code, get_current_tenant().slug)
    return user, created_new


class UserHandler(AuthEndpoints, BaseHandler):
    blueprint_name = "user_management"
    model = User
    dao = UserDAO
    response_schema = UserOut
    create_schema = UserCreate
    update_schema = UserProfile
    bulk_update_schema = UserBulkUpdate
    exposes = ("list", "get", "create", "update", "delete", "bulk_create", "bulk_update")
    paths = {**DEFAULT_PATHS,
             "update": ("PUT", "/update/<{id}>"),
             "delete": ("DELETE", "/<{id}>"),
             "bulk_update": ("PUT", "/bulk-update")}
    read_role = UserRole.VIEWER
    write_role = UserRole.ADMIN
    verb_roles = {"list": UserRole.ADMIN, "update": UserRole.VIEWER}
    audit_verbs = ()                                   # user_logic writes the user events itself
    searchable = ("username", "email", "firstname", "lastname")
    filters = ("status", "role")
    label = "User"
    resource = "users"

    # ----- the standard verbs, through user_logic -------------------------------------------------

    async def find_records(self, field, value, query, exact):
        if field == self.id_field:
            UserLogic.check_self_or_admin(_actor(), value)      # before the lookup: a refusal never says whether it exists
        return await super().find_records(field, value, query, exact)

    async def create_record(self, data):
        user, created_new = _create_user(data, _actor())
        if created_new:
            return await created(user.to_public_dict(), "User created")
        return await ok(user.to_public_dict(), "User reactivated")      # a deleted account with that email came back

    def update_one(self, user_id, data, expected=None):
        user = self.dao.get({self.id_field: user_id})
        if not user:
            return None
        UserLogic.apply_update(user, data, _actor())
        return user

    async def update_record(self, user_id, data, expected=None):
        user = self.update_one(user_id, data)
        if user is None:
            return await self._not_found()
        return await ok(user.to_public_dict(), "User updated")

    async def delete_record(self, user_id):
        user = self.dao.get({self.id_field: user_id})
        if not user:
            return await self._not_found()
        UserLogic.apply_update(user, {"status": UserStatus.DELETED}, _actor())
        return await ok({"user_id": user_id}, "User deleted successfully")

    async def bulk_create_records(self, entries, schema=None):
        """Partial success: an entry that user_logic refuses (taken email, rank) is reported in `errors`."""
        actor = _actor()
        done, errors = [], []
        for entry, parsed in self._parse_all(entries, schema or self.create_schema):
            if not parsed.ok:
                errors.append(self._problem(entry, parsed))
                continue
            try:
                user, _created = _create_user(parsed.data, actor)
            except AuthError as e:
                errors.append({"username": entry.get("username"), "email": entry.get("email"),
                               "error": e.message, "error_code": e.error_code})
                continue
            done.append(user)
        return done, errors

    # ----- account actions ------------------------------------------------------------------------

    def _load(self, user_id):
        user = self.dao.get({self.id_field: user_id})
        if not user:
            raise NotFound("User not found")
        return user

    async def _set(self, user_id, fields, message="User updated"):
        user = self._load(user_id)
        UserLogic.apply_update(user, fields, _actor())
        return await ok(user.to_public_dict(), message)

    @endpoint("/<user_id>/status", methods=["PUT"], operation="users.set_status")
    async def set_status(self, user_id):
        return await self._set(user_id, await parse_body(UserStatusChange))

    @endpoint("/<user_id>/mfa", methods=["PUT"], operation="users.set_mfa")
    async def set_mfa(self, user_id):
        return await self._set(user_id, await parse_body(UserMfaChange))

    @endpoint("/<user_id>/role", methods=["PUT"], operation="users.set_role")
    async def set_role(self, user_id):
        return await self._set(user_id, await parse_body(UserRoleChange))

    @endpoint("/<user_id>/grant-admin", methods=["PUT"], operation="users.grant_admin")
    async def grant_admin(self, user_id):
        return await self._set(user_id, {"role": UserRole.ADMIN}, "User granted admin role")

    @endpoint("/<user_id>/revoke-admin", methods=["PUT"], operation="users.revoke_admin")
    async def revoke_admin(self, user_id):
        user = self._load(user_id)
        if user.role != UserRole.ADMIN:
            raise ValidationFailed("User is not an admin")
        UserLogic.apply_update(user, {"role": UserRole.VIEWER}, _actor())
        return await ok(user.to_public_dict(), "User admin role revoked")

    @endpoint("/<user_id>/unlock", methods=["POST"], operation="users.unlock")
    async def unlock(self, user_id):
        """Clear a locked-out user's login lock and failed-login counters (ADMIN+, rank rule)."""
        user = self._load(user_id)
        UserLogic.unlock(user, _actor())
        return await ok(user.to_public_dict(), "User unlocked")

    @endpoint("/<user_id>/revoke-sessions", methods=["POST"], operation="users.revoke_sessions")
    async def revoke_sessions(self, user_id):
        """End every live session of a user (ADMIN+, rank rule)."""
        user = self._load(user_id)
        UserLogic.check_can_act_on(_actor(), user)
        count = StaffSessionDAO.revoke_all_for_user(user.tenant_id, user.user_id)
        audit.record(audit.build(AuditType.USER_SESSIONS_REVOKED, target_type="user", target_id=user.user_id,
                                 changes=[audit.change("sessions_revoked", None, count)]))
        return await ok({"user_id": user_id, "revoked": count}, "Sessions ended")


user_management = UserHandler()
