"""
The platform's audit log (events with no tenant: a login to an unknown or suspended workspace), for Nahoana operators.

    GET /api/platform/audit/events    platform key + a signed-in operator's bearer token (checked in check_api_key)

The tenant's own log is `src/handlers/tenant/audit_management.py`; window, filters and the event shape are shared in
`src/business_logic/tenant/audit_view.py`.
"""
from quart import request

from src.core.api.nh_blueprint import NhBlueprint
from src.core.api.response import ok
from src.dao.tenant.audit_log_dao import PlatformAuditLog
from src.services import audit
from src.services.audit import AuditType, Outcome
from src.utils.utils import build_pagination, parse_pagination_params
from src.business_logic.tenant.audit_view import AuditView

platform_audit = NhBlueprint("platform_audit", __name__)


@platform_audit.route("/events", methods=["GET"], operation="platform_audit.events")
async def list_platform_events():
    """Events with no tenant (platform key only; the key check is in check_api_key)."""
    start, end, filters = AuditView.window(request.args)
    limit, cursor = parse_pagination_params(request.args)
    audit.record_quietly(audit.build_platform(AuditType.PLATFORM_READ, outcome=Outcome.SUCCESS,
                                              target_type="platform_audit"))
    events, next_cursor = PlatformAuditLog.window(start, end, filters, limit=limit, cursor=cursor)
    return await ok([AuditView.public(e) for e in events], "Platform audit events",
                    pagination=build_pagination(limit, cursor, next_cursor))
