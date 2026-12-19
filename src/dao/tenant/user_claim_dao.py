from src.core.base_dao import BaseDAO
from src.models.tenant.user_claim import UserClaim


class UserClaimDAO(BaseDAO):
    model_cls = UserClaim
    requires_tenant = True  # tenant table

    @classmethod
    def get_claim(cls, claim_key):
        """Strongly consistent read of one claim."""
        cls.require_tenant_id()
        return cls.get({"claim_key": claim_key}, consistent=True)
