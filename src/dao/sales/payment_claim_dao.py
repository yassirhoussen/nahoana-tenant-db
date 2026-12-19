from src.core.base_dao import BaseDAO
from src.models.sales.payment_claim import PaymentClaim


class PaymentClaimDAO(BaseDAO):
    model_cls = PaymentClaim
    requires_tenant = True  # tenant table: every method raises TenantNotSetError without a tenant

    @classmethod
    def get_for_transaction(cls, transaction_number):
        """Strongly consistent read: a request that just lost the race must see the winner's claim."""
        cls.require_tenant_id()
        return cls.get({"claim_key": PaymentClaim.key_for(transaction_number)}, consistent=True)
