from datetime import datetime

from src.models.base_model import BaseModel


class PayLinkConsumption(BaseModel):
    """
    One row per *consumed* pay-link token — written only when a payment
    actually succeeds through the /api/pay-link/... flow, never on mint.
    Purely a single-use marker + audit trail; no field here is ever treated
    as a credential. Key: consumption_key = "<invoice_id>#<exp>", which
    uniquely identifies one issued token (tenant_id is added as partition
    key, like every tenant table), so a conditional put on this exact key is
    the atomic single-use gate (see the pay-link payments handler /
    put_item_if_absent).
    """

    base_table_name = "PayLinkConsumption"
    key_schema = [{"AttributeName": "consumption_key", "KeyType": "HASH"}]
    attribute_definitions = [{"AttributeName": "consumption_key", "AttributeType": "S"}]
    global_secondary_indexes = None
    provisioned_throughput = None

    def __init__(self, invoice_id, exp, consumed_at=None, payment_id=None):
        # Owning tenant: always the request's tenant, never a payload value.
        # Set once; see BaseModel.current_tenant_id() / __setattr__.
        self.tenant_id = self.current_tenant_id()
        self.invoice_id = invoice_id
        self.exp = int(exp)
        self.consumption_key = self.key_for(invoice_id, exp)
        self.consumed_at = consumed_at or datetime.now()
        self.payment_id = payment_id

    @staticmethod
    def key_for(invoice_id, exp):
        """The table key of the consumption record for one token (invoice_id, exp)."""
        return f"{invoice_id}#{int(exp)}"

    def to_dict(self):
        from src.utils import utils

        return {
            "consumption_key": self.consumption_key,
            "invoice_id": self.invoice_id,
            "tenant_id": self.tenant_id,
            "exp": self.exp,
            "consumed_at": utils.dt_to_iso(self.consumed_at) if isinstance(self.consumed_at, datetime) else self.consumed_at,
            "payment_id": self.payment_id,
        }

    @classmethod
    def from_dict(cls, data):
        consumed_at = data.get("consumed_at")
        if consumed_at and isinstance(consumed_at, str):
            try:
                consumed_at = datetime.fromisoformat(consumed_at)
            except ValueError:
                pass
        return cls(
            invoice_id=data.get("invoice_id"),
            exp=data.get("exp"),
            consumed_at=consumed_at,
            payment_id=data.get("payment_id"),
        )
