"""
How the audit log is read (the tenant's `GET /api/audit/events[/export]` and the platform's
`GET /api/platform/audit/events`): the time window and filters of a request, the shape of an event as the API
shows it, and the CSV export rules. No request or response objects here: the handlers pass the query arguments in and
get an `NhBaseException` (a 400) back for a bad window.

`from` and `to` are required (ISO 8601, UTC when no offset is given) and may span at most
config["AUDIT"]["MAX_WINDOW_DAYS"] days.
"""
import csv
import io
from datetime import datetime, timedelta, timezone

from src.config.config import config
from src.exceptions import ValidationFailed
from src.models.constants import ErrorCode, UserRole
from src.services import audit
from src.services.audit import AuditType, Outcome
from src.core.base_logic import BaseLogic
from src.business_logic.tenant.user_logic import UserLogic
from src.business_logic.constants import CSV_COLUMNS, FILTER_NAMES


class AuditView(BaseLogic):
    """How the audit log is read (the tenant's `GET /api/audit/events[/export]` and the platform's `GET /api/platform/audit/events`)."""

    @classmethod
    def _parse_time(cls, text):
        moment = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
        return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)

    @classmethod
    def window(cls, args):
        """(start, end, filters) from the query arguments, UTC. Raises ValidationFailed for a bad or too large window."""
        if not args.get("from") or not args.get("to"):
            raise ValidationFailed("from and to are required (ISO 8601)")
        try:
            start, end = cls._parse_time(args["from"]), cls._parse_time(args["to"])
        except ValueError:
            raise ValidationFailed("from and to must be ISO 8601 timestamps") from None
        if end < start:
            raise ValidationFailed("to must not be before from")
        filters = {name: args[name] for name in FILTER_NAMES if args.get(name)}
        if args.get("platform_staff") not in (None, ""):
            filters["platform_staff"] = args["platform_staff"].strip().lower() in ("1", "true", "yes")
        if "event_type" in filters and filters["event_type"] not in AuditType.ALL:
            raise ValidationFailed("unknown event_type")
        if "outcome" in filters and filters["outcome"] not in Outcome.ALL:
            raise ValidationFailed("unknown outcome")
        start, end = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
        if end - start > timedelta(days=config["AUDIT"]["MAX_WINDOW_DAYS"]):
            raise ValidationFailed(f"The window may not exceed {config['AUDIT']['MAX_WINDOW_DAYS']} days",
                                   error_code=ErrorCode.WINDOW_TOO_LARGE)
        return start, end, filters

    # What a tenant ADMIN may read of the log: account and sign-in events only (R5), never money, orders or settings.
    USER_EVENT_TYPES = (
        AuditType.LOGIN_SUCCESS, AuditType.LOGIN_FAILURE, AuditType.ACCOUNT_LOCKED, AuditType.ACCOUNT_UNLOCKED,
        AuditType.LOGOUT, AuditType.SESSION_REVOKED, AuditType.PASSWORD_RESET, AuditType.PASSWORD_CHANGED,
        AuditType.USER_CREATED, AuditType.USER_UPDATED, AuditType.USER_ROLE_CHANGED, AuditType.USER_STATUS_CHANGED,
        AuditType.USER_MFA_CHANGED, AuditType.USER_SESSIONS_REVOKED, AuditType.USER_DELETED,
    )

    @classmethod
    def user_window(cls, args):
        """(start, end, filters) as `window`, limited to the user-management event types. A named event_type outside
        that set is refused; none named means all of the set."""
        start, end, filters = cls.window(args)
        if "event_type" in filters:
            if filters["event_type"] not in cls.USER_EVENT_TYPES:
                raise ValidationFailed("event_type is not a user-management event")
        else:
            filters["event_type"] = list(cls.USER_EVENT_TYPES)
        return start, end, filters

    @classmethod
    def is_admin(cls, user):
        """A signed-in ADMIN or above: a tenant API key has no user and never reads the log."""
        return user is not None and UserLogic.rank(user.role) >= UserLogic.rank(UserRole.ADMIN)

    @classmethod
    def is_super_admin(cls, user):
        """Only a signed-in SUPER_ADMIN: a tenant admin key has no user and never reads the log."""
        return user is not None and UserLogic.rank(user.role) >= UserLogic.rank(UserRole.SUPER_ADMIN)

    @classmethod
    def read_event(cls, kind, start, end, filters, rows=None):
        """The audit event that records a read or an export of the log (written before any data is returned)."""
        changes = [audit.change("from", None, start.isoformat()), audit.change("to", None, end.isoformat())]
        changes += [audit.change(k, None, ",".join(v) if isinstance(v, list) else v) for k, v in filters.items()]
        if rows is not None:
            changes.append(audit.change("rows", None, rows))
        return audit.build(kind, target_type="audit", changes=changes)

    @classmethod
    def public(cls, event):
        """An event as the API shows it: no storage keys."""
        out = event.to_dict()
        out.pop("ttl", None)
        out.pop("day", None)
        return out

    @classmethod
    def csv_safe(cls, value):
        """Keep a spreadsheet from running a typed value as a formula (typed usernames are untrusted)."""
        text = "" if value is None else str(value)
        return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text

    @classmethod
    def to_csv(cls, events):
        """The events as CSV text, one row per event, `changes` flattened to `field: old -> new; ...`."""
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for event in events:
            row = cls.public(event)
            row["changes"] = "; ".join(f"{c['field']}: {c['old']} -> {c['new']}" for c in row["changes"])
            writer.writerow({k: cls.csv_safe(row.get(k)) for k in CSV_COLUMNS})
        return buffer.getvalue()
