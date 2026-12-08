from src.dao.base_dao import BaseDAO
from src.models.payment_claim import PaymentClaim
from src.services.dynamodb_service import check_tenant_items, get_table


class PaymentClaimDAO(BaseDAO):
    model_cls = PaymentClaim
    requires_tenant = True  # tenant table: every method raises TenantNotSetError without a tenant

    @classmethod
    def get_for_transaction(cls, transaction_number):
        """Strongly consistent read: a request that just lost the race must see the winner's claim."""
        cls.require_tenant_id()
        response = get_table(PaymentClaim).get_item(
            Key={"claim_key": PaymentClaim.key_for(transaction_number)},
            ConsistentRead=True,
        )
        item = response.get("Item")
        if not item:
            return None
        return PaymentClaim.from_dict(check_tenant_items(PaymentClaim, [item])[0])
