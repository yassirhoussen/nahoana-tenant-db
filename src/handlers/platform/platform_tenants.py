"""
Tenant lifecycle and operator entry, for Nahoana operators only (Phase 7, docs/multi-tenancy/TENANT_LIFECYCLE_DESIGN.md):

    GET  /api/platform/tenants                              every tenant, with its keys (?rotation_due=true: only those with a key due)
    GET  /api/platform/tenants/<tenant_id>                  one tenant, with its keys (never a key's secret)
    POST /api/platform/tenants/<tenant_id>/enter            body {"entry": "nahoana-support"} (optional): a staff session in the
                                                            tenant, as that support entry, SUPER_ADMIN; read-only unless active
    POST /api/platform/tenants/<tenant_id>/suspend          body {"reason": "..."} (optional)
    POST /api/platform/tenants/<tenant_id>/reactivate       from suspended or offboarding (not once deleted)
    POST /api/platform/tenants/<tenant_id>/keys             body {"scope": "admin"|"ecom", "label": "..."}:
                                                            the new key is in the answer once and never again
    POST /api/platform/tenants/<tenant_id>/keys/<key_id>/revoke   body {"allow_last": true} (optional)
    POST /api/platform/tenants/<tenant_id>/export           write the tenant's records to the offboarding bucket
    POST /api/platform/tenants/<tenant_id>/offboard         export, then stop the tenant; delete allowed after 90 days
    POST /api/platform/tenants/<tenant_id>/delete           body {"confirm": "<tenant_id>"}: after retention only

Who may call: a signed-in Nahoana operator (a SUPER_ADMIN user of the operator tenant), proven by their bearer token
(check_api_key). `list`, `get` and `enter` may come through the console (console key); everything else needs the
platform key as well. The operator's username is recorded on every call, read or change, with the caller kind, client
IP, user agent and request id: changes in the tenant's own audit log (until the tenant is deleted) and in the platform
audit log (kept), reads in the platform audit log. The operator tenant itself cannot be suspended, offboarded or deleted.

Timing: a suspension, an offboarding and a revocation apply at once in the container that handled the call; another
warm container keeps its cached copy for up to the cache TTL (60 s). Staff calls read the tenant fresh, so they stop
at once.
"""
import logging
from datetime import datetime

from quart import g, request

from src.config.config import config
from src.dao.tenant.tenant_api_key_dao import TenantApiKeyDAO
from src.dao.tenant.tenant_dao import TenantDAO
from src.exceptions import Conflict, NotFound, ValidationFailed
from src.models.constants import ErrorCode
from src.models.tenant.tenant import TenantStatus
from src.models.tenant.tenant_api_key import ApiKeyScope, ApiKeyStatus
from src.models.tenant.tenant_settings import TenantSettings
from src.services import audit
from src.services.audit import AuditType, Outcome
from src.core.api.nh_blueprint import NhBlueprint
from src.core.api.request_schema import parse_body
from src.core.api.response import success_response
from src.core.api.schema import Bool, Enum, Schema, Str
from src.utils.tenant_context import tenant_scope
from src.business_logic.tenant.platform_access import PlatformAccess
from src.business_logic.tenant.tenant_lifecycle import TenantLifecycle

logger = logging.getLogger(__name__)

platform_tenants = NhBlueprint("platform_tenants", __name__)

NOT_FOUND = "Tenant not found"
MAX_REASON_LENGTH = 200


# --- what a call may send (every field optional unless said) -------------------------------


class EnterTenant(Schema):
    entry = Str(max_length=100)             # a support entry id; validated against the configured entries


class WithReason(Schema):
    reason = Str(max_length=2000)           # why; kept to MAX_REASON_LENGTH characters in the audit event


class IssueKey(Schema):
    scope = Enum(ApiKeyScope.ALL, required=True)
    label = Str(max_length=100)             # default: "<scope> key, <date>"


class RevokeKey(Schema):
    allow_last = Bool()                     # true: revoke the tenant's last active key of that scope


class DeleteTenant(Schema):
    confirm = Str(required=True, max_length=100)    # must equal the tenant id


# --- views --------------------------------------------------------------------------------


def _age_days(created_at):
    try:
        return max(0, (TenantLifecycle.now() - TenantLifecycle.parse_time(created_at)).days)
    except (TypeError, ValueError):
        return None


def _key_view(record):
    age = _age_days(record.created_at)
    due = record.is_active and age is not None and age >= config["LIFECYCLE"]["KEY_ROTATION_DAYS"]
    return {"key_id": record.key_id, "scope": record.scope, "status": record.status, "label": record.label,
            "created_at": record.created_at, "revoked_at": record.revoked_at, "age_days": age,
            "rotation_due": bool(due)}


def _tenant_view(tenant, keys=None):
    full = tenant.to_dict()
    data = {"tenant_id": tenant.tenant_id, "slug": tenant.slug, "name": tenant.name, "status": tenant.status,
            "config_version": tenant.config_version, "created_at": full["created_at"], "updated_at": full["updated_at"],
            "offboarded_at": full["offboarded_at"], "delete_after": full["delete_after"],
            "export_location": tenant.export_location, "deleted_at": full["deleted_at"]}
    if keys is not None:
        views = [_key_view(k) for k in keys]
        data["keys"] = views
        data["active_keys"] = {scope: sum(1 for k in keys if k.scope == scope and k.is_active) for scope in ApiKeyScope.ALL}
        data["rotation_due"] = [k["key_id"] for k in views if k["rotation_due"]]
    return data


# --- who called ---------------------------------------------------------------------------


def _platform_record(event_type, tenant_id, changes=None, outcome=Outcome.SUCCESS):
    """The platform-log copy of a lifecycle change (the tenant's own log is deleted with the tenant)."""
    audit.record_quietly(audit.build_platform(
        event_type, outcome=outcome, target_type="tenant", target_id=tenant_id, changes=changes))


def _record_read(target_type, target_id=None):
    audit.record_quietly(audit.build_platform(
        AuditType.PLATFORM_READ, outcome=Outcome.SUCCESS, target_type=target_type, target_id=target_id))


def _load(tenant_id):
    tenant = TenantDAO.get_fresh(tenant_id)
    if tenant is None:
        raise NotFound(NOT_FOUND)
    return tenant


def _not_operator_tenant(tenant, action):
    if tenant.tenant_id == PlatformAccess.operator_tenant_id():
        raise Conflict(f"The operator tenant cannot be {action}: every Nahoana operator signs in there",
                       error_code=ErrorCode.TENANT_STATE)


def _not_deleted(tenant, action):
    if tenant.status == TenantStatus.DELETED:
        raise Conflict(f"Tenant is deleted: it cannot be {action}", error_code=ErrorCode.TENANT_STATE)


# --- reads --------------------------------------------------------------------------------


@platform_tenants.route("", methods=["GET"], operation="platform_tenants.list")
async def list_tenants():
    tenants = sorted(TenantDAO.scan(), key=lambda t: t.tenant_id)
    keys = {}
    for record in TenantApiKeyDAO.scan():
        keys.setdefault(record.tenant_id, []).append(record)
    views = [_tenant_view(t, keys.get(t.tenant_id, [])) for t in tenants]
    if (request.args.get("rotation_due") or "").lower() in ("1", "true", "yes"):
        views = [v for v in views if v["rotation_due"]]
    _record_read("tenants")
    return await success_response("Tenants", views)


@platform_tenants.route("/<tenant_id>", methods=["GET"], operation="platform_tenants.get")
async def get_tenant(tenant_id):
    tenant = _load(tenant_id)
    _record_read("tenant", tenant_id)
    return await success_response("Tenant", _tenant_view(tenant, TenantApiKeyDAO.list_for_tenant(tenant_id)))


# --- enter ----------------------------------------------------------------------------------


@platform_tenants.route("/<tenant_id>/enter", methods=["POST"], operation="platform_tenants.enter")
async def enter(tenant_id):
    """Open a staff session in the tenant for the signed-in operator, as a support entry with role SUPER_ADMIN.
    The tenant gets no user record. A tenant that is suspended or offboarding can be entered, read-only."""
    tenant = _load(tenant_id)
    if tenant.tenant_id == PlatformAccess.operator_tenant_id():
        raise ValidationFailed("This is the operator tenant: sign in to it normally")
    _not_deleted(tenant, "entered")
    entry_id = (await parse_body(EnterTenant, optional=True)).get("entry")
    if PlatformAccess.support_entry(entry_id) is None:
        raise ValidationFailed("entry must be one of: " + ", ".join(e["id"] for e in PlatformAccess.support_entries()))
    token, session, read_only = PlatformAccess.enter_tenant(g.operator, tenant, entry_id)
    changes = [audit.change("entry", None, session.entry), audit.change("read_only", None, str(read_only).lower())]
    with tenant_scope(tenant):
        audit.record(audit.build(AuditType.PLATFORM_OPERATOR_ENTERED, target_type="tenant", target_id=tenant_id,
                                 changes=changes))
        user = PlatformAccess.entered_user(session, tenant).to_public_dict()
    _platform_record(AuditType.PLATFORM_OPERATOR_ENTERED, tenant_id, changes)
    return await success_response("Entered tenant", {
        "mfa_required": False, "access_token": token, "expires_at": session.expires_at, "read_only": read_only,
        "user": user,
        "tenant": {"tenant_id": tenant.tenant_id, "slug": tenant.slug, "status": tenant.status,
                   "config_version": tenant.config_version},
    })


# --- suspend, reactivate ------------------------------------------------------------------


async def _reason():
    """The optional `reason` of a suspend or offboard call, trimmed to what the audit event keeps."""
    body = await parse_body(WithReason, optional=True)
    return str(body.get("reason") or "").strip()[:MAX_REASON_LENGTH]


async def _set_status(tenant_id, status, event_type):
    tenant = _load(tenant_id)
    _not_deleted(tenant, "suspended" if status == TenantStatus.SUSPENDED else "reactivated")
    if status == TenantStatus.SUSPENDED:
        _not_operator_tenant(tenant, "suspended")
    if tenant.status == status:  # idempotent: nothing to write, nothing to audit
        return await success_response(f"Tenant already {status}", {**_tenant_view(tenant), "changed": False})
    if status == TenantStatus.SUSPENDED and tenant.status == TenantStatus.OFFBOARDING:
        raise Conflict("Tenant is offboarding: reactivate it first, or delete it after retention",
                       error_code=ErrorCode.TENANT_STATE)
    reason = (await _reason())
    before = tenant.status
    tenant.status = status
    if status == TenantStatus.ACTIVE:  # leaving offboarding cancels it
        tenant.offboarded_at = tenant.delete_after = None
    changes = [audit.change("status", before, status)]
    if reason:
        changes.append(audit.change("reason", None, reason))
    with tenant_scope(tenant):
        audit.save(TenantDAO, tenant, event_type, "tenant", tenant.tenant_id, changes)
    _platform_record(event_type, tenant_id, changes)
    logger.warning("[tenant_%s] tenant=%s reason=%s", status, tenant_id, reason or "-")
    return await success_response(f"Tenant {status}", {**_tenant_view(tenant), "changed": True})


@platform_tenants.route("/<tenant_id>/suspend", methods=["POST"], operation="platform_tenants.suspend")
async def suspend(tenant_id):
    return await _set_status(tenant_id, TenantStatus.SUSPENDED, AuditType.TENANT_SUSPENDED)


@platform_tenants.route("/<tenant_id>/reactivate", methods=["POST"], operation="platform_tenants.reactivate")
async def reactivate(tenant_id):
    return await _set_status(tenant_id, TenantStatus.ACTIVE, AuditType.TENANT_REACTIVATED)


# --- keys ---------------------------------------------------------------------------------


@platform_tenants.route("/<tenant_id>/keys", methods=["POST"], operation="platform_tenants.issue_key")
async def issue_key(tenant_id):
    tenant = _load(tenant_id)
    _not_deleted(tenant, "given a key")
    body = await parse_body(IssueKey)
    scope = body["scope"]
    label = str(body.get("label") or f"{scope} key, {datetime.now().date().isoformat()}").strip()[:100]
    plaintext, record = TenantApiKeyDAO.new_key(tenant_id, scope, label)
    TenantApiKeyDAO.create(record)
    changes = [audit.change("scope", None, scope), audit.change("label", None, label)]
    with tenant_scope(tenant):
        audit.record(audit.build(AuditType.TENANT_KEY_ISSUED, target_type="tenant_key", target_id=record.key_id,
                                 changes=changes))
    _platform_record(AuditType.TENANT_KEY_ISSUED, tenant_id, [audit.change("key_id", None, record.key_id), *changes])
    # The plaintext is shown here once: only its hash is stored.
    return await success_response("Key issued: store it now, it is not shown again",
                                  {**_key_view(record), "api_key": plaintext}, 201)


@platform_tenants.route("/<tenant_id>/keys/<key_id>/revoke", methods=["POST"], operation="platform_tenants.revoke_key")
async def revoke_key(tenant_id, key_id):
    tenant = _load(tenant_id)
    keys = TenantApiKeyDAO.list_for_tenant(tenant_id)
    matches = [k for k in keys if len(key_id) >= 8 and k.key_id.startswith(key_id[:12])]
    if len(matches) != 1:
        raise NotFound("Key not found")
    record = matches[0]
    if record.status == ApiKeyStatus.REVOKED:
        return await success_response("Key already revoked", {**_key_view(record), "changed": False})
    others = [k for k in keys if k.scope == record.scope and k.is_active and k.key_hash != record.key_hash]
    if not others and (await parse_body(RevokeKey, optional=True)).get("allow_last") is not True:
        raise Conflict(f"That is the last active {record.scope} key: revoking it cuts that consumer off. "
                       "Issue its replacement first, or send allow_last: true.")
    TenantApiKeyDAO.revoke(record)
    changes = [audit.change("scope", record.scope, None)]
    with tenant_scope(tenant):
        audit.record(audit.build(AuditType.TENANT_KEY_REVOKED, target_type="tenant_key", target_id=record.key_id,
                                 changes=changes))
    _platform_record(AuditType.TENANT_KEY_REVOKED, tenant_id, [audit.change("key_id", None, record.key_id), *changes])
    return await success_response("Key revoked", {**_key_view(record), "changed": True})


# --- offboarding --------------------------------------------------------------------------


def _export_changes(result):
    return [audit.change("export_location", None, result["location"]),
            audit.change("items", None, sum(t["items"] for t in result["tables"]))]


@platform_tenants.route("/<tenant_id>/export", methods=["POST"], operation="platform_tenants.export")
async def export(tenant_id):
    """A copy of the tenant's records in the offboarding bucket; the tenant keeps running."""
    tenant = _load(tenant_id)
    _not_deleted(tenant, "exported")
    result = TenantLifecycle.export_tenant(tenant)
    with tenant_scope(tenant):
        audit.record(audit.build(AuditType.TENANT_EXPORTED, target_type="tenant", target_id=tenant_id,
                                 changes=_export_changes(result)))
    _platform_record(AuditType.TENANT_EXPORTED, tenant_id, _export_changes(result))
    return await success_response("Tenant exported", {"location": result["location"], "tables": result["tables"]})


@platform_tenants.route("/<tenant_id>/offboard", methods=["POST"], operation="platform_tenants.offboard")
async def offboard(tenant_id):
    """Export, then stop the tenant (its keys and staff sessions stop) and start the retention period."""
    tenant = _load(tenant_id)
    _not_deleted(tenant, "offboarded")
    _not_operator_tenant(tenant, "offboarded")
    if tenant.status == TenantStatus.OFFBOARDING:
        return await success_response("Tenant already offboarding", {**_tenant_view(tenant), "changed": False})
    reason = await _reason()
    result = TenantLifecycle.export_tenant(tenant)  # raises, and changes nothing, if it cannot be written
    started = TenantLifecycle.now()
    before = tenant.status
    tenant.status = TenantStatus.OFFBOARDING
    tenant.offboarded_at = started.isoformat(timespec="seconds")
    tenant.delete_after = TenantLifecycle.retention_deadline(started).isoformat(timespec="seconds")
    tenant.export_location = result["location"]
    changes = [audit.change("status", before, tenant.status), audit.change("delete_after", None, tenant.delete_after),
               *_export_changes(result)]
    if reason:
        changes.append(audit.change("reason", None, reason))
    with tenant_scope(tenant):
        audit.save(TenantDAO, tenant, AuditType.TENANT_OFFBOARDING, "tenant", tenant_id, changes)
    _platform_record(AuditType.TENANT_OFFBOARDING, tenant_id, changes)
    logger.warning("[tenant_offboarding] tenant=%s delete_after=%s export=%s", tenant_id, tenant.delete_after,
                   result["location"])
    return await success_response("Tenant offboarding", {**_tenant_view(tenant), "changed": True})


@platform_tenants.route("/<tenant_id>/delete", methods=["POST"], operation="platform_tenants.delete")
async def delete(tenant_id):
    """Delete an offboarded tenant's records and keys once the retention period has ended and its export is
    still in the bucket. The registry row stays, as `deleted`, with its settings cleared."""
    tenant = _load(tenant_id)
    _not_operator_tenant(tenant, "deleted")
    if tenant.status == TenantStatus.DELETED:
        return await success_response("Tenant already deleted", {**_tenant_view(tenant), "changed": False})
    if (await parse_body(DeleteTenant)).get("confirm") != tenant_id:
        raise ValidationFailed("Send {\"confirm\": \"<tenant_id>\"} to delete this tenant's records")
    if tenant.status != TenantStatus.OFFBOARDING:
        raise Conflict("Only an offboarding tenant can be deleted: offboard it first", error_code=ErrorCode.TENANT_STATE)
    deadline = TenantLifecycle.parse_time(tenant.delete_after)
    if TenantLifecycle.now() < deadline:
        raise Conflict(f"Retention runs until {deadline.isoformat(timespec='seconds')}: nothing is deleted before then",
                       error_code=ErrorCode.RETENTION_NOT_REACHED, delete_after=deadline.isoformat(timespec="seconds"))
    if not TenantLifecycle.export_exists(tenant.export_location):
        raise Conflict("The export is not in the offboarding bucket: export the tenant again before deleting",
                       error_code=ErrorCode.EXPORT_FAILED)
    counts = TenantLifecycle.delete_tenant_data(tenant)
    tenant.status = TenantStatus.DELETED
    tenant.deleted_at = TenantLifecycle.now().isoformat(timespec="seconds")
    tenant.settings = TenantSettings()   # contact details and branding are personal data: gone with the records
    TenantDAO.save(tenant)
    changes = [audit.change("status", TenantStatus.OFFBOARDING, TenantStatus.DELETED),
               audit.change("export_location", None, tenant.export_location),
               audit.change("items", None, sum(counts.values()))]
    _platform_record(AuditType.TENANT_DELETED, tenant_id, changes)   # the tenant's own log is deleted with it
    logger.warning("[tenant_deleted] tenant=%s counts=%s", tenant_id, counts)
    return await success_response("Tenant deleted", {**_tenant_view(tenant), "changed": True, "deleted": counts})
