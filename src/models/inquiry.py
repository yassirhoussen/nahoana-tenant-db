from datetime import datetime
from src.models.base_model import BaseModel


class InquiryEmailStatus:
    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"


class InquiryStatus:
    RECEIVED = "received"
    READ = "read"
    ACTIONED = "actioned"
    COMPLETE = "complete"

    VALID_TRANSITIONS = {
        RECEIVED: {READ},
        READ: {ACTIONED},
        ACTIONED: {COMPLETE},
        COMPLETE: set(),
    }

    @classmethod
    def can_transition(cls, current: str, next_status: str) -> bool:
        return next_status in cls.VALID_TRANSITIONS.get(current, set())


class Inquiry(BaseModel):
    base_table_name = "Inquiries"
    key_schema = [
        {"AttributeName": "inquiry_id", "KeyType": "HASH"}
    ]
    attribute_definitions = [
        {"AttributeName": "inquiry_id", "AttributeType": "S"},
    ]
    global_secondary_indexes = None
    provisioned_throughput = None

    def __init__(
        self,
        inquiry_id=None,
        client_id=None,
        first_name=None,
        last_name=None,
        email=None,
        message=None,
        subject=None,
        phone=None,
        expected_date=None,
        expected_location=None,
        received_at=None,
        # internal notification email
        internal_email_sent_at=None,
        internal_email_status=InquiryEmailStatus.PENDING,
        # customer confirmation email
        customer_email_sent_at=None,
        customer_email_status=InquiryEmailStatus.PENDING,
        status=None,
        status_updated_at=None,
        created_at=None,
        updated_at=None,
    ):
        # Owning tenant: always the request's tenant, never a payload value.
        # Set once; see BaseModel.current_tenant_id() / __setattr__.
        self.tenant_id = self.current_tenant_id()
        self.inquiry_id = inquiry_id or self.generate_object_id()
        self.client_id = client_id or None
        self.first_name = first_name
        self.last_name = last_name
        self.email = email
        self.message = message
        self.subject = subject
        self.phone = phone
        self.expected_date = expected_date
        self.expected_location = expected_location
        self.received_at = received_at or datetime.now()
        self.internal_email_sent_at = internal_email_sent_at
        self.internal_email_status = internal_email_status
        self.customer_email_sent_at = customer_email_sent_at
        self.customer_email_status = customer_email_status
        self.status = status or InquiryStatus.RECEIVED
        self.status_updated_at = status_updated_at
        self.created_at = created_at or datetime.now()
        self.updated_at = updated_at or datetime.now()

    def to_dict(self):
        def _iso(val):
            if val is None:
                return None
            if isinstance(val, datetime):
                return val.isoformat()
            return val

        return {
            "inquiry_id": self.inquiry_id,
            "tenant_id": self.tenant_id,
            "client_id": self.client_id,
            "first_name": self.first_name,
            "last_name": self.last_name,
            "email": self.email,
            "message": self.message,
            "subject": self.subject,
            "phone": self.phone,
            "expected_date": self.expected_date,
            "expected_location": self.expected_location,
            "received_at": _iso(self.received_at),
            "internal_email_sent_at": _iso(self.internal_email_sent_at),
            "internal_email_status": self.internal_email_status,
            "customer_email_sent_at": _iso(self.customer_email_sent_at),
            "customer_email_status": self.customer_email_status,
            "status": self.status,
            "status_updated_at": _iso(self.status_updated_at),
            "created_at": _iso(self.created_at),
            "updated_at": _iso(self.updated_at),
        }

    @classmethod
    def from_dict(cls, data):
        def _dt(val):
            if val is None:
                return None
            if isinstance(val, datetime):
                return val
            try:
                return datetime.fromisoformat(val)
            except Exception:
                return None

        return cls(
            inquiry_id=data.get("inquiry_id"),
            client_id=data.get("client_id"),
            first_name=data.get("first_name"),
            last_name=data.get("last_name"),
            email=data.get("email"),
            message=data.get("message"),
            subject=data.get("subject"),
            phone=data.get("phone"),
            expected_date=data.get("expected_date"),
            expected_location=data.get("expected_location"),
            received_at=_dt(data.get("received_at")),
            internal_email_sent_at=_dt(data.get("internal_email_sent_at")),
            internal_email_status=data.get("internal_email_status", InquiryEmailStatus.PENDING),
            customer_email_sent_at=_dt(data.get("customer_email_sent_at")),
            customer_email_status=data.get("customer_email_status", InquiryEmailStatus.PENDING),
            status=data.get("status"),
            status_updated_at=_dt(data.get("status_updated_at")),
            created_at=_dt(data.get("created_at")),
            updated_at=_dt(data.get("updated_at")),
        )
