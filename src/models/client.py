from datetime import datetime
import re

from src.models.base_model import BaseModel
from src.models.address import Address
from src.models.constants import ClientType, ClientStatus


class ClientNotes:

    def __init__(self, note=None, created_at=None, updated_at=None, user_id=None):
        self.note = note or ""
        self.created_at = created_at or datetime.now()
        self.updated_at = updated_at or datetime.now()
        self.user_id = user_id or ""

    def to_dict(self):
        return {
            "note": self.note,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "user_id": self.user_id,
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            note=data.get("note", ""),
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
        first_name,
        last_name,
        email,
        phone_number,
        billing_address,  # Address object
        client_id=None,
        billing_same_as_delivery=False,
        client_type=ClientType.INDIVIDUAL,
        status=ClientStatus.ACTIVE,
        notes=None,  # List of notes (strings
        created_at=None,
        updated_at=None,
        merged_into=None,  # client_id of the primary when this record is merged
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
        self.created_at = None or datetime.now()
        self.updated_at = None or datetime.now()
        self.merged_into = merged_into  # primary client_id when this record is merged

    def to_dict(self):
        from src.dao.client_credit_dao import ClientCreditDAO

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
            if not cls.validate_email(data["email"]):
                raise ValueError("Invalid email format")
        if not data.get("phone_number"):
            raise ValueError("Phone number is required")
        else:
            if not cls.validate_phone_number(data["phone_number"]):
                raise ValueError("Invalid phone number format")
        return True

    @classmethod
    def validate_email(cls, email):
        email_regex = r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$"
        if re.match(email_regex, email):
            return True
        return False

    @classmethod
    def validate_phone_number(cls, phone_number):
        phone_regex = r"^\+?[1-9]\d{1,14}$"
        if re.match(phone_regex, phone_number):
            return True
        return False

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
            if "billing_address" in data
            else None
        )
        notes = []
        if "notes" in data and data["notes"]:
            if data["notes"] and isinstance(data["notes"], list):
                notes = [
                    ClientNotes.from_dict(note) if isinstance(note, dict) else note
                    for note in data["notes"]
                ]
            else:
                if isinstance(data["notes"], str) and data["notes"].strip():
                    note = ClientNotes(
                        note=data["Notes"],
                        created_at=datetime.now(),
                        updated_at=datetime.now(),
                    )
                    notes.append(note)

        # Ensure billing_address has an address_id
        if billing_address.address_id is None:
            billing_address.address_id = Address.generate_object_id()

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
            merged_into=data.get("merged_into"),
        )
