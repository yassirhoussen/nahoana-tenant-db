"""
Audit log API (Phase 4B), the tenant's own log. Read-only: no route edits or deletes a record.

    GET /api/audit/events          SUPER_ADMIN staff session only, the session's tenant
    GET /api/audit/events/export   same filters, whole window as CSV
    GET /api/audit/user-events     ADMIN staff session: only account and sign-in events (R5), same window and filters

The platform's log (events with no tenant) is `src/handlers/platform/platform_audit.py`. Window, filters and the
CSV rules live in `src/business_logic/tenant/audit_view.py`. Reading or exporting is itself an audit event, written before
any data is returned: if that write fails, nothing is returned.
"""
from quart import Response, g, request

from src.config.config import config
from src.core.api.nh_blueprint import NhBlueprint
from src.core.api.response import error_response, ok
from src.dao.tenant.audit_log_dao import AuditLog
from src.exceptions import Forbidden
from src.models.constants import ErrorCode, UserRole
from src.services import audit
from src.services.audit import AuditType
from src.utils.tenant_context import get_current_tenant
from src.utils.utils import build_pagination, parse_pagination_params
from src.business_logic.tenant.audit_view import AuditView

audit_management = NhBlueprint("audit_management", __name__)


def _require_super_admin():
    """A tenant admin key has no user and never reads the log: only a signed-in SUPER_ADMIN does."""
    if not AuditView.is_super_admin(g.get("user")):
        raise Forbidden("Forbidden", error_code=ErrorCode.ROLE_FORBIDDEN)


@audit_management.route("/events", methods=["GET"], role=UserRole.SUPER_ADMIN, operation="audit.events")
async def list_events():
    _require_super_admin()
    start, end, filters = AuditView.window(request.args)
    limit, cursor = parse_pagination_params(request.args)
    audit.record(AuditView.read_event(AuditType.AUDIT_READ, start, end, filters))
    events, next_cursor = AuditLog.window(start, end, filters, limit=limit, cursor=cursor)
    return await ok([AuditView.public(e) for e in events], "Audit events",
                    pagination=build_pagination(limit, cursor, next_cursor))


@audit_management.route("/user-events", methods=["GET"], role=UserRole.ADMIN, operation="audit.user_events")
async def list_user_events():
    if not AuditView.is_admin(g.get("user")):
        raise Forbidden("Forbidden", error_code=ErrorCode.ROLE_FORBIDDEN)
    start, end, filters = AuditView.user_window(request.args)
    limit, cursor = parse_pagination_params(request.args)
    audit.record(AuditView.read_event(AuditType.AUDIT_READ, start, end, filters))
    events, next_cursor = AuditLog.window(start, end, filters, limit=limit, cursor=cursor)
    return await ok([AuditView.public(e) for e in events], "User-management audit events",
                    pagination=build_pagination(limit, cursor, next_cursor))


@audit_management.route("/events/export", methods=["GET"], role=UserRole.SUPER_ADMIN, operation="audit.export")
async def export_events():
    _require_super_admin()
    start, end, filters = AuditView.window(request.args)
    events = AuditLog.all_in_window(start, end, filters, max_rows=config["AUDIT"]["EXPORT_MAX_ROWS"])
    if events is None:
        return await error_response("Too many events in this window; narrow it", 413)
    audit.record(AuditView.read_event(AuditType.AUDIT_EXPORT, start, end, filters, rows=len(events)))
    slug = get_current_tenant().slug
    return Response(AuditView.to_csv(events), mimetype="text/csv", headers={
        "Content-Disposition": f'attachment; filename="audit-{slug}-{start:%Y%m%d}-{end:%Y%m%d}.csv"'})
