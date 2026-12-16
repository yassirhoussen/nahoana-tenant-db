"""
Audit log API (Phase 4B). Read-only: no route edits or deletes a record.

    GET /api/audit/events          SUPER_ADMIN staff session only, the session's tenant
    GET /api/audit/events/export   same filters, whole window as CSV
    GET /api/platform/audit/events platform key only, events with no tenant (unknown workspace logins)

`from` and `to` are required (ISO 8601, UTC when no offset is given) and may span at most
config["AUDIT"]["MAX_WINDOW_DAYS"] days. Reading or exporting is itself an audit event, written before
any data is returned: if that write fails, nothing is returned.
"""
import csv
import io
import logging
from datetime import datetime, timedelta, timezone

from quart import Blueprint, Response, g, request

from src.business_logic.user_logic import rank
from src.config.config import config
from src.dao.audit_log_dao import AuditLog, PlatformAuditLog
from src.models.constants import ErrorCode, UserRole
from src.services import audit
from src.services.audit import AuditType, Outcome
from src.core.api.response import error_response, success_response
from src.utils.utils import build_pagination, parse_pagination_params
from src.utils.tenant_context import get_current_tenant

logger = logging.getLogger(__name__)

audit_management = Blueprint("audit_management", __name__)
platform_audit = Blueprint("platform_audit", __name__)

CSV_COLUMNS = (
    "event_id", "occurred_at", "event_type", "outcome", "failure_reason", "actor_user_id", "actor_username",
    "actor_role", "actor_kind", "operator", "platform_staff", "target_type", "target_id", "attempted_username", "attempted_workspace",
    "changes", "client_ip", "user_agent", "request_id",
)


def _parse_time(text):
    moment = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _window():
    """(start, end, filters) from the query string, or (None, None, error response)."""
    args = request.args
    if not args.get("from") or not args.get("to"):
        return None, None, "from and to are required (ISO 8601)"
    try:
        start, end = _parse_time(args["from"]), _parse_time(args["to"])
    except ValueError:
        return None, None, "from and to must be ISO 8601 timestamps"
    if end < start:
        return None, None, "to must not be before from"
    filters = {}
    for name in ("event_type", "actor_user_id", "target_id", "outcome", "actor_kind", "operator"):
        if args.get(name):
            filters[name] = args[name]
    if args.get("platform_staff") not in (None, ""):
        filters["platform_staff"] = args["platform_staff"].strip().lower() in ("1", "true", "yes")
    if "event_type" in filters and filters["event_type"] not in AuditType.ALL:
        return None, None, "unknown event_type"
    if "outcome" in filters and filters["outcome"] not in Outcome.ALL:
        return None, None, "unknown outcome"
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc), filters


def _too_large(start, end):
    return end - start > timedelta(days=config["AUDIT"]["MAX_WINDOW_DAYS"])


def _is_super_admin():
    """Only a signed-in SUPER_ADMIN: a tenant admin key has no user and never reads the log."""
    user = g.get("user")
    return user is not None and rank(user.role) >= rank(UserRole.SUPER_ADMIN)


def _read_event(kind, start, end, filters, rows=None):
    changes = [audit.change("from", None, start.isoformat()), audit.change("to", None, end.isoformat())]
    changes += [audit.change(k, None, v) for k, v in filters.items()]
    if rows is not None:
        changes.append(audit.change("rows", None, rows))
    return audit.build(kind, target_type="audit", changes=changes)


def _public(event):
    out = event.to_dict()
    out.pop("ttl", None)
    out.pop("day", None)
    return out


async def _checked_window():
    start, end, extra = _window()
    if start is None:
        return None, None, None, await error_response(extra, 400)
    if _too_large(start, end):
        return None, None, None, await error_response(
            f"The window may not exceed {config['AUDIT']['MAX_WINDOW_DAYS']} days", 400,
            error_code=ErrorCode.WINDOW_TOO_LARGE)
    return start, end, extra, None


@audit_management.route("/events", methods=["GET"])
async def list_events():
    if not _is_super_admin():
        return await error_response("Forbidden", 403, error_code=ErrorCode.ROLE_FORBIDDEN)
    start, end, filters, refused = await _checked_window()
    if refused is not None:
        return refused
    limit, cursor = parse_pagination_params(request.args)
    audit.record(_read_event(AuditType.AUDIT_READ, start, end, filters))
    events, next_cursor = AuditLog.window(start, end, filters, limit=limit, cursor=cursor)
    return await success_response(
        "Audit events", [_public(e) for e in events], pagination=build_pagination(limit, cursor, next_cursor))


@audit_management.route("/events/export", methods=["GET"])
async def export_events():
    if not _is_super_admin():
        return await error_response("Forbidden", 403, error_code=ErrorCode.ROLE_FORBIDDEN)
    start, end, filters, refused = await _checked_window()
    if refused is not None:
        return refused
    events = AuditLog.all_in_window(start, end, filters, max_rows=config["AUDIT"]["EXPORT_MAX_ROWS"])
    if events is None:
        return await error_response("Too many events in this window; narrow it", 413)
    audit.record(_read_event(AuditType.AUDIT_EXPORT, start, end, filters, rows=len(events)))
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS)
    writer.writeheader()
    for event in events:
        row = _public(event)
        row["changes"] = "; ".join(f"{c['field']}: {c['old']} -> {c['new']}" for c in row["changes"])
        writer.writerow({k: _csv_safe(row.get(k)) for k in CSV_COLUMNS})
    slug = get_current_tenant().slug
    return Response(buffer.getvalue(), mimetype="text/csv", headers={
        "Content-Disposition": f'attachment; filename="audit-{slug}-{start:%Y%m%d}-{end:%Y%m%d}.csv"'})


def _csv_safe(value):
    """Keep a spreadsheet from running a typed value as a formula (typed usernames are untrusted)."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


@platform_audit.route("/events", methods=["GET"])
async def list_platform_events():
    """Events with no tenant (platform key only; the key check is in check_api_key)."""
    start, end, filters, refused = await _checked_window()
    if refused is not None:
        return refused
    limit, cursor = parse_pagination_params(request.args)
    audit.record_quietly(audit.build_platform(AuditType.PLATFORM_READ, outcome=Outcome.SUCCESS,
                                              target_type="platform_audit"))
    events, next_cursor = PlatformAuditLog.window(start, end, filters, limit=limit, cursor=cursor)
    return await success_response(
        "Platform audit events", [_public(e) for e in events], pagination=build_pagination(limit, cursor, next_cursor))
