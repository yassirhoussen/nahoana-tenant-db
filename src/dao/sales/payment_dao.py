import random
import time
from datetime import datetime

from src.core.base_dao import BaseDAO
from src.models.sales.payment import Payment
from src.models.sales.payment_claim import PaymentClaim
from src.services.dynamodb_service import transact_put

_MAX_CONFLICT_ATTEMPTS = 6

class PaymentDAO(BaseDAO):
    model_cls = Payment
    requires_tenant = True  # tenant table: every method raises TenantNotSetError without a tenant

    @classmethod
    def save_with_claim(cls, payment, *extra_ops):
        """
        Claim payment.transaction_number and save the payment in one
        transaction. Returns False, writing nothing, if the number is
        already claimed.
        """
        cls._check_owner(payment, cls.require_tenant_id())
        payment.updated_at = datetime.now()
        claim = PaymentClaim(
            claim_key=PaymentClaim.key_for(payment.transaction_number),
            payment_id=payment.payment_id,
        )
        for attempt in range(_MAX_CONFLICT_ATTEMPTS):
            reasons = transact_put([
                (PaymentClaim, claim, "attribute_not_exists(claim_key)"),
                (Payment, payment, None),
                *[(op[1], op[2], op[3]) for op in extra_ops],
            ])
            if reasons is None:
                return True
            if reasons[0] == "ConditionalCheckFailed":
                return False
            # Simultaneous requests can collide before either has committed;
            # DynamoDB leaves retrying that to the caller.
            if "TransactionConflict" not in reasons:
                break
            time.sleep(random.uniform(0, 0.05 * (attempt + 1)))
        raise RuntimeError(f"Payment transaction cancelled: {reasons}")
