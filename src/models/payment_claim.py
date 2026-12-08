from datetime import datetime

from src.models.base_model import BaseModel


class PaymentClaim(BaseModel):
    """
    Permanent claim on a gateway transaction number, one row per number.
    Written in the same DynamoDB transaction as the Payment that records it,
    which is what makes duplicate rejection atomic (a GSI cannot enforce
    uniqueness). Never released, including on refund or cancel. See
    docs/PAYMENT_INTEGRITY_BACKEND_REQUEST.md.
    """

    base_table_name = "PaymentClaims"
    key_schema = [{"AttributeName": "claim_key", "KeyType": "HASH"}]
    attribute_definitions = [{"AttributeName": "claim_key", "AttributeType": "S"}]
    global_secondary_indexes = None
    provisioned_throughput = None

    def __init__(self, claim_key, payment_id, created_at=None):
        # Owning tenant: always the request's tenant, never a payload value.
        # Set once; see BaseModel.current_tenant_id() / __setattr__.
        self.tenant_id = self.current_tenant_id()
        self.claim_key = claim_key
        self.payment_id = payment_id
        self.created_at = created_at or datetime.now().isoformat()

    @staticmethod
    def key_for(transaction_number):
        return f"txn#{transaction_number}"

    def to_dict(self):
        return {
            "claim_key": self.claim_key,
            "tenant_id": self.tenant_id,
            "payment_id": self.payment_id,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            claim_key=data.get("claim_key"),
            payment_id=data.get("payment_id"),
            created_at=data.get("created_at"),
        )
