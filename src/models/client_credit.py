from datetime import datetime
from decimal import Decimal
from src.models.base_model import BaseModel
from src.utils import utils


class ClientCreditEntry(BaseModel):
    """
    Append-only ledger of client store credit transactions.
    Positive amount = credit issued; negative = credit redeemed.
    Balance = sum(amount) for all entries with that client_id.
    """

    base_table_name = "ClientCreditEntries"
    key_schema = [
        {"AttributeName": "credit_id", "KeyType": "HASH"},
    ]
    attribute_definitions = [
        {"AttributeName": "credit_id", "AttributeType": "S"},
        {"AttributeName": "client_id", "AttributeType": "S"},
        {"AttributeName": "created_at", "AttributeType": "S"},
    ]
    global_secondary_indexes = [
        {
            "IndexName": "ClientIdIndex",
            "KeySchema": [
                {"AttributeName": "client_id", "KeyType": "HASH"},
                {"AttributeName": "created_at", "KeyType": "RANGE"},
            ],
            "Projection": {"ProjectionType": "ALL"},
            "ProvisionedThroughput": {"ReadCapacityUnits": 1, "WriteCapacityUnits": 1},
        }
    ]
    provisioned_throughput = None

    def __init__(
        self,
        client_id,
        amount,
        reason,
        source_payment_id=None,
        redeemed_via_payment_id=None,
        credit_id=None,
        created_at=None,
        valid_until=None,
        redeemed_at=None,
    ):
        # Owning tenant: always the request's tenant, never a payload value.
        # Set once; see BaseModel.current_tenant_id() / __setattr__.
        self.tenant_id = self.current_tenant_id()
        self.credit_id = credit_id or self.generate_object_id()
        self.client_id = client_id
        self.amount = amount  # Decimal: positive=issued, negative=redeemed
        self.reason = reason
        self.source_payment_id = source_payment_id or None
        self.redeemed_via_payment_id = redeemed_via_payment_id or None
        self.created_at = created_at or datetime.now()
        self.valid_until = valid_until or None  # Expiry date for credit
        self.redeemed_at = redeemed_at or None  # Updated when credit is used

    def to_dict(self):
        def _str(v):
            return str(v) if v is not None else None

        return {
            "credit_id": self.credit_id,
            "tenant_id": self.tenant_id,
            "client_id": self.client_id,
            "amount": _str(self.amount),
            "reason": self.reason,
            "source_payment_id": self.source_payment_id,
            "redeemed_via_payment_id": self.redeemed_via_payment_id,
            "created_at": utils.dt_to_iso(self.created_at) if self.created_at else None,
            "valid_until": (
                utils.dt_to_iso(self.valid_until) if self.valid_until else None
            ),
            "redeemed_at": (
                utils.dt_to_iso(self.redeemed_at) if self.redeemed_at else None
            ),
        }

    @classmethod
    def from_dict(cls, data):
        created_at = None
        if data.get("created_at"):
            try:
                created_at = datetime.fromisoformat(data["created_at"])
            except (ValueError, TypeError):
                created_at = datetime.now()
        else:
            created_at = datetime.now()

        valid_until = None
        if data.get("valid_until"):
            try:
                valid_until = datetime.fromisoformat(data["valid_until"])
            except (ValueError, TypeError):
                pass

        redeemed_at = None
        if data.get("redeemed_at"):
            try:
                redeemed_at = datetime.fromisoformat(data["redeemed_at"])
            except (ValueError, TypeError):
                pass

        return cls(
            credit_id=data.get("credit_id"),
            client_id=data.get("client_id"),
            amount=Decimal(str(data.get("amount", 0))),
            reason=data.get("reason", ""),
            source_payment_id=data.get("source_payment_id"),
            redeemed_via_payment_id=data.get("redeemed_via_payment_id"),
            created_at=created_at,
            valid_until=valid_until,
            redeemed_at=redeemed_at,
        )
