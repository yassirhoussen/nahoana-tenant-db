"""
Audit log records (Phase 4B). Append-only: no update or delete exists anywhere.

AuditEvent       tenant table `AuditEvents` (tenant_id + event_id), one row per event of a tenant.
PlatformAuditEvent  platform table `PlatformAuditEvents` (day + event_id) for events that have no tenant
                 (login attempts against an unknown or suspended workspace). Read only with the platform key.

`event_id` is `<UTC timestamp to the microsecond>Z-<random>`, so ids sort by time and a time window is a
key range (`between`) rather than a scan. Never store a password, OTP, reset code, token or gateway secret
in any field: `changes` goes through `src.services.audit.clean_changes()`.
"""
import secrets
from datetime import datetime, timedelta, timezone

from src.models.base_model import BaseModel

TIME_FORMAT = "%Y%m%dT%H%M%S%f"
DEFAULT_RETENTION_DAYS = 400  # about 13 months; set from config in src.services.audit


def new_event_id(moment=None):
    moment = moment or datetime.now(timezone.utc)
    return f"{moment.strftime(TIME_FORMAT)}Z-{secrets.token_hex(4)}"


def event_id_bound(moment, high=False):
    """The smallest (or, with high, largest) event_id of `moment`, for a key range."""
    return f"{moment.astimezone(timezone.utc).strftime(TIME_FORMAT)}Z-" + ("~" if high else "")


class AuditChange:
    """One changed field: its name and the old and new value (as short text). Never a secret."""

    def __init__(self, field, old=None, new=None):
        self.field = field
        self.old = old
        self.new = new

    def to_dict(self):
        return {"field": self.field, "old": self.old, "new": self.new}

    @classmethod
    def from_dict(cls, data):
        return cls(data.get("field"), data.get("old"), data.get("new"))


class _AuditBase(BaseModel):
    ttl_attribute = "ttl"
    provisioned_throughput = None
    global_secondary_indexes = None

    FIELDS = (
        "event_id", "occurred_at", "event_type", "outcome", "failure_reason",
        "actor_user_id", "actor_username", "actor_role", "platform_staff",
        "target_type", "target_id", "attempted_username", "attempted_workspace",
        "client_ip", "user_agent", "request_id", "ttl",
        "actor_kind", "operator",
    )

    def __init__(self, event_type, outcome="success", failure_reason=None, event_id=None, occurred_at=None,
                 actor_user_id=None, actor_username=None, actor_role=None, platform_staff=False,
                 target_type=None, target_id=None, changes=None, attempted_username=None,
                 attempted_workspace=None, client_ip=None, user_agent=None, request_id=None, ttl=None, actor_kind=None, operator=None):
        now = datetime.now(timezone.utc)
        self.event_id = event_id or new_event_id(now)
        self.occurred_at = occurred_at or now.isoformat(timespec="microseconds")
        self.event_type = event_type
        self.outcome = outcome
        self.failure_reason = failure_reason
        self.actor_user_id = actor_user_id
        self.actor_username = actor_username
        self.actor_role = actor_role
        self.platform_staff = bool(platform_staff)
        self.target_type = target_type
        self.target_id = target_id
        self.changes = [c if isinstance(c, AuditChange) else AuditChange.from_dict(c) for c in (changes or [])]
        self.attempted_username = attempted_username
        self.attempted_workspace = attempted_workspace
        self.client_ip = client_ip
        self.user_agent = user_agent
        self.request_id = request_id
        # Who called, from `Caller` (STAFF, TENANT_ADMIN_KEY, ECOM_KEY, PLATFORM_KEY, CONSOLE_PUBLIC), and, for a
        # platform-key call, the person named in the X-Platform-Operator header (a claim of the key holder, not proof).
        self.actor_kind = actor_kind
        self.operator = operator
        self.ttl = int(ttl) if ttl else int((now + timedelta(days=DEFAULT_RETENTION_DAYS)).timestamp())

    def to_dict(self):
        out = {name: getattr(self, name) for name in self.FIELDS}
        out["changes"] = [c.to_dict() for c in self.changes]
        out["tenant_id"] = getattr(self, "tenant_id", None)
        return out

    @classmethod
    def from_dict(cls, data):
        args = {name: data.get(name) for name in cls.FIELDS}
        args["changes"] = data.get("changes") or []
        args["platform_staff"] = bool(data.get("platform_staff"))
        event = cls(**args)
        if "tenant_id" in data:
            event.tenant_id = data["tenant_id"]
        return event


class AuditEvent(_AuditBase):
    base_table_name = "AuditEvents"
    key_schema = [{"AttributeName": "event_id", "KeyType": "HASH"}]
    attribute_definitions = [{"AttributeName": "event_id", "AttributeType": "S"}]

    def __init__(self, event_type, **kwargs):
        super().__init__(event_type, **kwargs)
        self.tenant_id = self.current_tenant_id()


class PlatformAuditEvent(_AuditBase):
    base_table_name = "PlatformAuditEvents"
    tenant_scoped = False
    key_schema = [{"AttributeName": "day", "KeyType": "HASH"}, {"AttributeName": "event_id", "KeyType": "RANGE"}]
    attribute_definitions = [
        {"AttributeName": "day", "AttributeType": "S"},
        {"AttributeName": "event_id", "AttributeType": "S"},
    ]

    @property
    def day(self):
        return self.event_id[:8]

    def to_dict(self):
        out = super().to_dict()
        out["day"] = self.day
        out.pop("tenant_id", None)
        return out
