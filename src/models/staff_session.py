import hashlib
import secrets
from datetime import datetime

from src.models.base_model import BaseModel


class SessionKind:
    CHALLENGE = "challenge"  # issued after the password step, usable only to finish OTP
    ACCESS = "access"        # the bearer token for console calls
    ALL = (CHALLENGE, ACCESS)


class StaffSession(BaseModel):
    """
    One staff token (challenge or access). Only the SHA-256 of the token is
    stored, as with API keys and order tokens. Platform table: the token is
    read before the tenant is known (the tenant comes from this record).
    `ttl` is an epoch-seconds attribute DynamoDB's TTL feature deletes after;
    validity is still checked against `expires_at` on every read.
    """

    base_table_name = "StaffSessions"
    tenant_scoped = False
    key_schema = [{"AttributeName": "token_hash", "KeyType": "HASH"}]
    attribute_definitions = [
        {"AttributeName": "token_hash", "AttributeType": "S"},
        {"AttributeName": "user_key", "AttributeType": "S"},
    ]
    global_secondary_indexes = [
        {
            "IndexName": "UserSessionsIndex",
            "KeySchema": [{"AttributeName": "user_key", "KeyType": "HASH"}],
            "Projection": {"ProjectionType": "ALL"},
        }
    ]
    provisioned_throughput = None
    ttl_attribute = "ttl"

    def __init__(self, token_hash, tenant_id, user_id, kind, login_at, expires_at, revoked_at=None,
                 attempts=0, resends=0, user_key=None, ttl=None,
                 operator=None, operator_user_id=None, entry=None):
        self.token_hash = token_hash
        self.tenant_id = tenant_id
        self.user_id = user_id
        self.kind = kind
        self.login_at = login_at
        self.expires_at = expires_at
        self.revoked_at = revoked_at
        self.attempts = int(attempts or 0)
        self.resends = int(resends or 0)
        # A Nahoana operator who entered this tenant (docs/multi-tenancy/TENANT_LIFECYCLE_DESIGN.md): the operator's
        # username and user id in the operator tenant, and the support entry they act as. user_id is then
        # "platform:<entry>", a name with no record in this tenant.
        self.operator = operator
        self.read_only = False   # set per call for an entered session (the tenant is not active); never stored
        self.operator_user_id = operator_user_id
        self.entry = entry
        self.user_key = user_key or self.make_user_key(tenant_id, user_id)
        # Kept a day past expiry so an expired token is reported as expired, not unknown.
        self.ttl = int(ttl) if ttl else int(datetime.fromisoformat(expires_at).timestamp()) + 86400

    @staticmethod
    def make_user_key(tenant_id, user_id):
        return f"{tenant_id}#{user_id}"

    @staticmethod
    def hash_token(plaintext):
        return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()

    @staticmethod
    def new_token():
        return secrets.token_urlsafe(32)

    def is_expired(self, now=None):
        return (now or datetime.now()) >= datetime.fromisoformat(self.expires_at)

    @property
    def is_revoked(self):
        return bool(self.revoked_at)

    def to_dict(self):
        return {
            "token_hash": self.token_hash,
            "tenant_id": self.tenant_id,
            "user_id": self.user_id,
            "kind": self.kind,
            "login_at": self.login_at,
            "expires_at": self.expires_at,
            "revoked_at": self.revoked_at,
            "attempts": self.attempts,
            "resends": self.resends,
            "user_key": self.user_key,
            "ttl": self.ttl,
            "operator": self.operator,
            "operator_user_id": self.operator_user_id,
            "entry": self.entry,
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            token_hash=data.get("token_hash"),
            tenant_id=data.get("tenant_id"),
            user_id=data.get("user_id"),
            kind=data.get("kind"),
            login_at=data.get("login_at"),
            expires_at=data.get("expires_at"),
            revoked_at=data.get("revoked_at"),
            attempts=data.get("attempts", 0),
            resends=data.get("resends", 0),
            user_key=data.get("user_key"),
            ttl=data.get("ttl"),
            operator=data.get("operator"),
            operator_user_id=data.get("operator_user_id"),
            entry=data.get("entry"),
        )
