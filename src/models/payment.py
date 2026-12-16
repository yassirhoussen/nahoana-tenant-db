from datetime import datetime
from src.models.base_model import BaseModel
from src.models.constants import PaymentStatus, PaymentMethod, PaymentStage
from src.utils.utils import safe_decimal


class PaymentOverride:
    def __init__(
        self,
        user_id,
        payment_method=None,
        payment_datetime=None,
        status=None,
        created_at=None,
        updated_at=None,
    ):
        self.payment_method = payment_method or PaymentMethod.ONLINE
        self.payment_datetime = payment_datetime or datetime.now()
        self.status = status or PaymentStatus.PENDING
        self.created_at = created_at or datetime.now()
        self.updated_at = updated_at or datetime.now()
        self.user_id = user_id  # user association

    def to_dict(self):
        return {
            "user_id": self.user_id,
            "payment_method": self.payment_method,
            "payment_datetime": (
                self.payment_datetime.isoformat() if self.payment_datetime else None
            ),
            "status": self.status,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class Payment(BaseModel):
    base_table_name = "Payments"
    key_schema = [{"AttributeName": "payment_id", "KeyType": "HASH"}]
    attribute_definitions = [
        {"AttributeName": "payment_id", "AttributeType": "S"},
        {"AttributeName": "order_id", "AttributeType": "S"},
        {"AttributeName": "invoice_id", "AttributeType": "S"},
        {"AttributeName": "payment_type", "AttributeType": "S"},
        {"AttributeName": "transaction_number", "AttributeType": "S"},
        {"AttributeName": "status", "AttributeType": "S"},
    ]
    global_secondary_indexes = [
        {
            "IndexName": "OrderIdIndex",
            "KeySchema": [
                {"AttributeName": "order_id", "KeyType": "HASH"},
                {"AttributeName": "status", "KeyType": "RANGE"},
            ],
            "Projection": {"ProjectionType": "ALL"},
            "ProvisionedThroughput": {"ReadCapacityUnits": 1, "WriteCapacityUnits": 1},
        },
        {
            "IndexName": "InvoiceIdIndex",
            "KeySchema": [
                {"AttributeName": "invoice_id", "KeyType": "HASH"},
                {"AttributeName": "status", "KeyType": "RANGE"},
            ],
            "Projection": {"ProjectionType": "ALL"},
            "ProvisionedThroughput": {"ReadCapacityUnits": 1, "WriteCapacityUnits": 1},
        },
        {
            "IndexName": "PaymentTypeIndex",
            "KeySchema": [{"AttributeName": "payment_type", "KeyType": "HASH"}],
            "Projection": {"ProjectionType": "ALL"},
            "ProvisionedThroughput": {"ReadCapacityUnits": 1, "WriteCapacityUnits": 1},
        },
        {
            "IndexName": "TransactionNumberIndex",
            "KeySchema": [
                {"AttributeName": "transaction_number", "KeyType": "HASH"},
                {"AttributeName": "status", "KeyType": "RANGE"},
            ],
            "Projection": {"ProjectionType": "ALL"},
            "ProvisionedThroughput": {"ReadCapacityUnits": 1, "WriteCapacityUnits": 1},
        },
    ]

    provisioned_throughput = None

    def __init__(
        self,
        order_id,
        payment_type,
        transaction_number,
        payment_datetime=None,
        sub_total=None,
        discount=None,
        charge_type=None,
        charge_amount=None,
        total=None,
        tax=None,
        status=PaymentStatus.COMPLETED,
        payment_stage=PaymentStage.FULL,
        PaymentMethod=PaymentMethod.ONLINE,
        payment_source=None,  # Gateway/processor: Helcim, Square, Cash, E-Transfer, Internal
        invoice_id=None,  # Optional, can be linked to an invoice
        payment_id=None,
        parent_payment_id=None,  # For refunds or related payments
        notes=None,
        Created_at=None,
        Updated_at=None,
        client_id=None,  # Denormalized from the order's client for merge re-pointing
        transaction_ip=None, #capture the IP address of the costumer when doing the transaction
        transaction_idempotency_key=None, #A UUID-formatted idempotency key. Accepted format is 25-36 alphanumeric characters (including '-' and '_').
        transaction_gateway_detail=None, # will store as an object the gateway transaction detail
        #while safely avoiding duplicate transactions
        needs_review=False,  # recorded, but staff should look at it (money moved against the payment rules; see payment_intent.py)
        review_reason=None,
        review_note=None,
        reviewed_at=None,
        intent_id=None,  # the payment intent this charge was made under, when it carried one
    ):
        # Owning tenant: always the request's tenant, never a payload value.
        # Set once; see BaseModel.current_tenant_id() / __setattr__.
        self.tenant_id = self.current_tenant_id()
        self.payment_id = payment_id or self.generate_object_id()
        self.order_id = order_id
        self.invoice_id = invoice_id or None
        self.client_id = client_id or None
        self.payment_type = payment_type
        self.payment_source = payment_source or None  # Which gateway/channel processed this
        self.transaction_number = transaction_number or None
        self.transaction_ip = transaction_ip or None
        self.transaction_idempotency_key = transaction_idempotency_key or self.generate_object_id(True, 34)
        self.transaction_gateway_detail = transaction_gateway_detail or None
        self.payment_datetime = payment_datetime or datetime.now()
        self.total = total  # Should be calculated from order if not provided
        self.sub_total = sub_total
        self.discount = discount
        self.charge_type = charge_type
        self.charge_amount = charge_amount
        self.payment_stage = payment_stage
        self.payment_method = PaymentMethod
        self.tax = tax
        self.status = status
        self.notes = notes
        self.parent_payment_id = (
            parent_payment_id  # <-- Store original payment if refund
        )
        self.created_at = Created_at or datetime.now()
        self.updated_at = Updated_at or datetime.now()
        self.needs_review = bool(needs_review)
        self.review_reason = review_reason or None
        self.review_note = review_note or None
        self.reviewed_at = reviewed_at or None
        self.intent_id = intent_id or None

    # @classmethod
    # def from_order(cls, payment_id, order_id, payment_type, transaction_number, payment_datetime=None, status="Completed", notes=None):
    #     # Calculate total from order items
    #     total = sum(item.price * item.quantity for item in order.items)
    #     return cls(
    #         payment_id=payment_id,
    #         order_id=order.order_id,
    #         payment_type=payment_type,
    #         transaction_number=transaction_number,
    #         payment_datetime=payment_datetime,
    #         amount=total,
    #         status=status,
    #         notes=notes
    #     )

    def to_dict(self):
        return {
            "payment_id": self.payment_id,
            "tenant_id": self.tenant_id,
            "order_id": self.order_id,
            "invoice_id": self.invoice_id,
            "client_id": self.client_id,
            "payment_type": self.payment_type,
            "payment_source": self.payment_source,
            "transaction_number": self.transaction_number,
            "transaction_ip": self.transaction_ip,
            "transaction_idempotency_key": self.transaction_idempotency_key,
            "transaction_gateway_detail": self.transaction_gateway_detail,
            "payment_datetime": (
                self.payment_datetime.isoformat() if self.payment_datetime else None
            ),
            "total": safe_decimal(self.total),
            "sub_total": safe_decimal(self.sub_total),
            "discount": safe_decimal(self.discount),
            "charge_type": self.charge_type,
            "charge_amount": safe_decimal(self.charge_amount),
            "tax": safe_decimal(self.tax),
            "status": self.status,
            "payment_stage": self.payment_stage,
            "payment_method": self.payment_method,
            "notes": self.notes,
            "parent_payment_id": self.parent_payment_id,
            "needs_review": self.needs_review,
            "review_reason": self.review_reason,
            "review_note": self.review_note,
            "reviewed_at": self.reviewed_at,
            "intent_id": self.intent_id,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }

    @classmethod
    def from_dict(cls, data):
        payment_datetime = data.get("payment_datetime")
        if payment_datetime:
            payment_datetime = datetime.fromisoformat(payment_datetime)

        return cls(
            payment_id=data.get("payment_id"),
            order_id=data.get("order_id"),
            invoice_id=data.get("invoice_id"),
            client_id=data.get("client_id"),
            payment_type=data.get("payment_type"),
            payment_source=data.get("payment_source"),
            transaction_number=data.get("transaction_number"),
            transaction_ip=data.get("transaction_ip"),
            transaction_idempotency_key= data.get("transaction_idempotency_key"),
            payment_datetime=payment_datetime,
            sub_total=data.get("sub_total"),
            charge_type=data.get("charge_type"),
            charge_amount=data.get("charge_amount"),
            total=data.get("total") or data.get("amount"),  # "amount" is the Helcim field name
            tax=data.get("tax"),
            discount=data.get("discount"),
            payment_stage=data.get("payment_stage", PaymentStage.FULL),
            PaymentMethod=data.get("payment_method"),
            status=data.get("status", PaymentStatus.COMPLETED),
            notes=data.get("notes"),
            parent_payment_id=data.get("parent_payment_id"),
            transaction_gateway_detail = data.get("transaction_gateway_detail"),
            needs_review=data.get("needs_review", False),
            review_reason=data.get("review_reason"),
            review_note=data.get("review_note"),
            reviewed_at=data.get("reviewed_at"),
            intent_id=data.get("intent_id"),
            Created_at=(
                datetime.fromisoformat(data["created_at"])
                if data.get("created_at")
                else None
            ),
            Updated_at=(
                datetime.fromisoformat(data["updated_at"])
                if data.get("updated_at")
                else None
            ),
        )
