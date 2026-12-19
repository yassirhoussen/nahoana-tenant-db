from datetime import datetime

from src.core.base_model import BaseModel
from src.models.address import Address
from src.models.constants import ClientType, ClientStatus
from src.core.model_helpers.model_fields import parse_datetime, to_iso, typed_list
from src.core.model_helpers.validators import is_valid_email, is_valid_phone_number


class ClientNotes:
    """A staff note on a client record."""

    def __init__(self, note=None, created_at=None, updated_at=None, user_id=None):
        self.note = note or ""
        self.created_at = created_at or datetime.now()
        self.updated_at = updated_at or datetime.now()
        self.user_id = user_id or ""

    def to_dict(self):
        return {
            "note": self.note,
            "created_at": to_iso(self.created_at),
            "updated_at": to_iso(self.updated_at),
            "user_id": self.user_id,
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            note=data.get("note", ""),
            created_at=parse_datetime(data.get("created_at")),
            updated_at=parse_datetime(data.get("updated_at")),
            user_id=data.get("user_id", ""),
        )


class Client(BaseModel):
    # table definition
    base_table_name = "Clients"
    key_schema = [{"AttributeName": "client_id", "KeyType": "HASH"}]
    attribute_definitions = [{"AttributeName": "client_id", "AttributeType": "S"}]
    provisioned_throughput = None

    def __init__(
        self,
        first_name: str,
        last_name: str,
        email: str,
        phone_number: str,
        billing_address,  # Address (or a dict, converted by the setter below)
        client_id: str = None,
        billing_same_as_delivery: bool = False,
        client_type: str = ClientType.INDIVIDUAL,
        status: str = ClientStatus.ACTIVE,
        notes=None,  # list of ClientNotes
        created_at=None,
        updated_at=None,
        merged_into: str = None,  # client_id of the primary when this record is merged
    ):
        # Owning tenant: always the request's tenant, never a payload value.
        # Set once; see BaseModel.current_tenant_id() / __setattr__.
        self.tenant_id = self.current_tenant_id()
        self.client_id = client_id or self.generate_object_id()
        self.first_name = first_name
        self.last_name = last_name
        self.email = email
        self.phone_number = phone_number
        self.billing_address = billing_address
        self.billing_same_as_delivery = billing_same_as_delivery
        self.client_type = client_type
        self.status = status
        self.notes = notes or []  # List of ClientNotes objects
        self.created_at = created_at or datetime.now()
        self.updated_at = updated_at or datetime.now()
        self.merged_into = merged_into  # primary client_id when this record is merged

    # The update handler assigns request values with setattr(), so the address converts on every assignment.
    @property
    def billing_address(self):
        return self._billing_address

    @billing_address.setter
    def billing_address(self, value):
        self._billing_address = Address.from_dict(value) if isinstance(value, dict) and value else (value or None)

    def to_dict(self):
        from src.dao.customer.client_credit_dao import ClientCreditDAO

        d = {
            "client_id": self.client_id,
            "tenant_id": self.tenant_id,
            "first_name": self.first_name,
            "last_name": self.last_name,
            "email": self.email,
            "phone_number": self.phone_number,
            "billing_address": (
                self.billing_address.to_dict() if self.billing_address else None
            ),
            "billing_same_as_delivery": self.billing_same_as_delivery,
            "client_type": self.client_type,
            "status": self.status,
            "notes": [
                item.to_dict() if hasattr(item, "to_dict") else item
                for item in self.notes
            ],
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }

        # Compute credit_balance from ledger
        try:
            credit_balance = ClientCreditDAO.get_credit_balance(self.client_id)
            d["credit_balance"] = str(credit_balance)
        except Exception:
            d["credit_balance"] = "0.00"

        if self.merged_into:
            d["merged_into"] = self.merged_into
        return d

    @classmethod
    def validate(cls, data):
        if not data.get("first_name"):
            raise ValueError("First name is required")
        if not data.get("last_name"):
            raise ValueError("Last name is required")
        if not data.get("email"):
            raise ValueError("Email is required")
        else:
            if not is_valid_email(data["email"]):
                raise ValueError("Invalid email format")
        if not data.get("phone_number"):
            raise ValueError("Phone number is required")
        else:
            if not is_valid_phone_number(data["phone_number"]):
                raise ValueError("Invalid phone number format")
        return True

    @classmethod
    def validate_billing_address(cls, billing_address):
        if not isinstance(billing_address, Address):
            raise ValueError("Billing address must be an Address object")
        return True

    def addNotes(self, note):
        if not note or not isinstance(note, str):
            raise ValueError("Note must be a non-empty string")
        clientNote = ClientNotes(
            note=note, created_at=datetime.now(), updated_at=datetime.now()
        )
        self.notes.append(clientNote)
        return True

    @classmethod
    def from_dict(cls, data):
        billing_address = (
            Address.from_dict(data["billing_address"])
            if isinstance(data.get("billing_address"), dict)
            else None
        )
        raw_notes = data.get("notes")
        if isinstance(raw_notes, list):
            notes = typed_list(ClientNotes, raw_notes)
        elif isinstance(raw_notes, str) and raw_notes.strip():
            # A single note sent as plain text.
            notes = [ClientNotes(note=raw_notes, created_at=datetime.now(), updated_at=datetime.now())]
        else:
            notes = []

        return cls(
            client_id=data.get("client_id", cls.generate_object_id()),
            first_name=data.get("first_name"),
            last_name=data.get("last_name"),
            email=data.get("email"),
            phone_number=data.get("phone_number"),
            billing_address=billing_address,
            billing_same_as_delivery=data.get("billing_same_as_delivery", False),
            client_type=data.get("client_type", ClientType.INDIVIDUAL),
            status=data.get("status", ClientStatus.ACTIVE),
            notes=notes,
            created_at=parse_datetime(data.get("created_at")),
            updated_at=parse_datetime(data.get("updated_at")),
            merged_into=data.get("merged_into"),
        )
