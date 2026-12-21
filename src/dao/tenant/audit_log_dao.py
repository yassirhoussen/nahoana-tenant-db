"""
Read access to the audit log (Phase 4B). Deliberately not a BaseDAO: there is no save, update or delete
here, because the log is append-only; records are written only through src.services.audit.

AuditLog          the current tenant's events (`AuditEvents`).
PlatformAuditLog  events with no tenant (`PlatformAuditEvents`), read only with the platform key.
"""
from datetime import timedelta

from boto3.dynamodb.conditions import Attr

from src.models.tenant.audit_event import AuditEvent, PlatformAuditEvent, event_id_bound
from src.services.dynamodb_service import _decode_cursor, _encode_cursor, query_key_range

FILTER_FIELDS = ("event_type", "actor_user_id", "target_id", "outcome", "platform_staff", "actor_kind", "operator")


def _filter(filters):
    expr = None
    for name in FILTER_FIELDS:
        value = (filters or {}).get(name)
        if value is None:
            continue
        part = Attr(name).is_in(list(value)) if isinstance(value, (list, tuple, set)) else Attr(name).eq(value)
        expr = part if expr is None else expr & part
    return expr


class AuditLog:
    model_cls = AuditEvent

    @classmethod
    def window(cls, start, end, filters=None, limit=50, cursor=None):
        """Events of the current tenant with start <= occurred_at <= end, newest first.
        Returns (events, next_cursor). A filtered page is filled by reading on until `limit` events
        match or the window ends, so a page is short only at the end."""
        low, high = event_id_bound(start), event_id_bound(end, high=True)
        filt = _filter(filters)
        start_key = _decode_cursor(cursor)
        if start_key:
            start_key["tenant_id"] = cls._tenant_id()
        events = []
        while True:
            page, last_key = query_key_range(
                cls.model_cls, "event_id", low, high, start_key=start_key, limit=limit, filter_expression=filt)
            events.extend(page)
            if len(events) >= limit:
                kept = events[:limit]
                more = len(events) > limit or last_key is not None
                next_key = {"tenant_id": cls._tenant_id(), "event_id": kept[-1].event_id} if more else None
                return kept, _encode_cursor(next_key)
            if not last_key:
                return events, None
            start_key = last_key

    @classmethod
    def all_in_window(cls, start, end, filters=None, max_rows=50000):
        """Every matching event (for an export), or None when there are more than `max_rows`."""
        out, cursor = [], None
        while True:
            page, cursor = cls.window(start, end, filters, limit=500, cursor=cursor)
            out.extend(page)
            if len(out) > max_rows:
                return None
            if not cursor:
                return out

    @staticmethod
    def _tenant_id():
        from src.utils.tenant_context import get_current_tenant
        return get_current_tenant().tenant_id


class PlatformAuditLog:
    model_cls = PlatformAuditEvent

    @classmethod
    def window(cls, start, end, filters=None, limit=50, cursor=None):
        """Platform events in the window, newest first. The cursor is the last event_id returned."""
        low, high = event_id_bound(start), event_id_bound(end, high=True)
        if cursor:
            high = min(high, cursor)
        filt = _filter(filters)
        events = []
        day = end.date()
        first_day = start.date()
        while day >= first_day and len(events) <= limit:
            day_key = day.strftime("%Y%m%d")
            start_key = None
            while True:
                page, last_key = query_key_range(
                    cls.model_cls, "event_id", low, high, partition=day_key, start_key=start_key,
                    limit=limit + 1, filter_expression=filt)
                events.extend(e for e in page if not cursor or e.event_id != cursor)
                if len(events) > limit or not last_key:
                    break
                start_key = last_key
            day -= timedelta(days=1)
        kept = events[:limit]
        return kept, (kept[-1].event_id if len(events) > limit else None)
