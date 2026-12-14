import hashlib
import hmac
from datetime import datetime, timedelta
from src.models.base_model import BaseModel
from src.models.constants import UserRole, UserStatus, UserMFA


class User(BaseModel):
    base_table_name = "Users"

    SENSITIVE_FIELDS = {
        "password_hash",
        "otp",
        "otp_secret",
        "reset_code",
        "reset_code_expiry",
        "failed_window_start",
    }

    key_schema = [{"AttributeName": "user_id", "KeyType": "HASH"}]

    attribute_definitions = [
        {"AttributeName": "user_id", "AttributeType": "S"},
        {"AttributeName": "email", "AttributeType": "S"},
        {"AttributeName": "username", "AttributeType": "S"},
    ]

    global_secondary_indexes = [
        {
            "IndexName": "EmailIndex",
            "KeySchema": [{"AttributeName": "email", "KeyType": "HASH"}],
            "Projection": {"ProjectionType": "ALL"},
            "ProvisionedThroughput": {"ReadCapacityUnits": 1, "WriteCapacityUnits": 1},
        },
        {
            "IndexName": "UsernameIndex",
            "KeySchema": [{"AttributeName": "username", "KeyType": "HASH"}],
            "Projection": {"ProjectionType": "ALL"},
            "ProvisionedThroughput": {"ReadCapacityUnits": 1, "WriteCapacityUnits": 1},
        },
    ]
    provisioned_throughput = None

    def __init__(
        self,
        username,
        email,
        password_hash,
        firstname=None,
        lastname=None,
        user_id=None,
        phone=None,
        role=UserRole.VIEWER,
        status=UserStatus.ACTIVE,
        mfa=UserMFA.EMAIL,
        reset_code=None,  # For password reset
        reset_code_expiry=None,  # For password reset expiry
        otp_secret=None,  # For OTP-based MFA
        otp=None,
        otp_expiry=None,
        # Additional fields for user management
        created_at=None,
        updated_at=None,
        client_id=None,
        last_login_at=None,
        last_failed_login_at=None,
        failed_login_count=0,
        failed_window_start=None,
        locked_until=None,
    ):
        # Owning tenant: always the request's tenant, never a payload value.
        # Set once; see BaseModel.current_tenant_id() / __setattr__.
        self.tenant_id = self.current_tenant_id()
        self.user_id = user_id or self.generate_object_id()
        self.username = username
        self.email = email
        self.firstname = firstname or ""  # Optional first name,
        self.lastname = lastname or ""  # Optional last name
        self.phone = phone or ""  # Optional phone number
        self.password_hash = password_hash
        self.reset_code = reset_code  # For password reset
        self.reset_code_expiry = reset_code_expiry
        self.role = role
        self.status = status
        self.mfa = mfa
        self.otp_secret = otp_secret
        self.otp = otp
        self.otp_expiry = otp_expiry
        self.created_at = created_at or datetime.now()
        self.updated_at = updated_at or datetime.now()
        self.client_id = client_id or ""  # Optional client association
        # Login tracking and lockout (Phase 4 record 4.13). ISO strings.
        self.last_login_at = last_login_at
        self.last_failed_login_at = last_failed_login_at
        self.failed_login_count = int(failed_login_count or 0)
        self.failed_window_start = failed_window_start
        self.locked_until = locked_until

    def is_locked(self, now=None):
        """True while the account's login is locked after repeated failures."""
        if not self.locked_until:
            return False
        return (now or datetime.now()) < datetime.fromisoformat(self.locked_until)

    def _code_digest(self, code):
        """SHA-256 of a one-time code, salted with the user ID. Codes are stored only as this digest."""
        return hashlib.sha256(f"{self.user_id}:{code}".encode()).hexdigest()

    def _matches(self, stored, code):
        return bool(stored) and code is not None and hmac.compare_digest(stored, self._code_digest(code))

    def set_otp(self, otp, expiry_minutes=5):
        # Stored hashed (never the plain code): a read of the table, an export or
        # a log doesn't reveal a live code. A 6-digit code can still be guessed
        # offline from its digest, so this does not replace the attempt limits.
        self.otp = self._code_digest(otp)
        self.otp_expiry = datetime.now() + timedelta(minutes=expiry_minutes)

    def clear_otp(self):
        self.otp = None
        self.otp_expiry = None

    def is_otp_valid(self, otp):
        if not self.otp or not self.otp_expiry:
            return False
        if not self._matches(self.otp, otp):
            return False
        return datetime.now() <= self.otp_expiry

    def set_reset_code(self, reset_code, expiry_minutes=15):
        self.reset_code = self._code_digest(reset_code)
        self.reset_code_expiry = datetime.now() + timedelta(minutes=expiry_minutes)

    def clear_reset_code(self):
        self.reset_code = None
        self.reset_code_expiry = None

    def is_reset_code_valid(self, reset_code):
        if not self.reset_code or not self.reset_code_expiry:
            return False
        if not self._matches(self.reset_code, reset_code):
            return False
        return datetime.now() <= self.reset_code_expiry

    def to_dict(self):
        return {
            "user_id": self.user_id,
            "tenant_id": self.tenant_id,
            "username": self.username,
            "email": self.email,
            "phone": self.phone,
            "firstname": self.firstname,
            "lastname": self.lastname,
            "client_id": self.client_id,
            "password_hash": self.password_hash,
            "role": self.role,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "status": self.status,
            "mfa": self.mfa,
            "otp_secret": self.otp_secret,
            "otp": self.otp,
            "otp_expiry": self.otp_expiry.isoformat() if self.otp_expiry else None,
            "reset_code": self.reset_code,
            "reset_code_expiry": (
                self.reset_code_expiry.isoformat() if self.reset_code_expiry else None
            ),
            "last_login_at": self.last_login_at,
            "last_failed_login_at": self.last_failed_login_at,
            "failed_login_count": self.failed_login_count,
            "failed_window_start": self.failed_window_start,
            "locked_until": self.locked_until,
        }

    def to_public_dict(self):
        public = {
            k: v for k, v in self.to_dict().items() if k not in self.SENSITIVE_FIELDS
        }
        public["locked"] = self.is_locked()
        return public

    @property
    def is_active(self):
        return self.status == UserStatus.ACTIVE

    @classmethod
    def from_dict(cls, data):
        return cls(
            user_id=data.get("user_id"),
            username=data.get("username"),
            email=data.get("email"),
            firstname=data.get("firstname", ""),
            lastname=data.get("lastname", ""),
            password_hash=data.get("password_hash"),
            role=data.get("role", UserRole.VIEWER),
            status=data.get("status", UserStatus.ACTIVE),
            mfa=data.get("mfa", UserMFA.EMAIL),
            otp_secret=data.get("otp_secret"),
            otp=data.get("otp"),
            otp_expiry=(
                datetime.fromisoformat(data["otp_expiry"])
                if data.get("otp_expiry")
                else None
            ),
            created_at=(
                datetime.fromisoformat(data["created_at"])
                if data.get("created_at")
                else None
            ),
            updated_at=(
                datetime.fromisoformat(data["updated_at"])
                if data.get("updated_at")
                else None
            ),
            reset_code=data.get("reset_code"),
            reset_code_expiry=(
                datetime.fromisoformat(data["reset_code_expiry"])
                if data.get("reset_code_expiry")
                else None
            ),
            phone=data.get("phone"),
            client_id=data.get("client_id"),
            last_login_at=data.get("last_login_at"),
            last_failed_login_at=data.get("last_failed_login_at"),
            failed_login_count=data.get("failed_login_count", 0),
            failed_window_start=data.get("failed_window_start"),
            locked_until=data.get("locked_until"),
        )
