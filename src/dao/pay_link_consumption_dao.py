from src.dao.base_dao import BaseDAO
from src.models.pay_link_consumption import PayLinkConsumption
from src.services.dynamodb_service import get_item_by_key


class PayLinkConsumptionDAO(BaseDAO):
    model_cls = PayLinkConsumption
    requires_tenant = True  # tenant table: every method raises TenantNotSetError without a tenant

    @classmethod
    def get_by_composite_key(cls, invoice_id, exp):
        """
        BaseDAO.get() doesn't handle composite (HASH+RANGE) primary keys
        correctly — it treats a multi-key dict as a scan-by-attribute filter,
        not a direct key lookup. Use get_item_by_key directly instead, which
        passes the key dict straight through to DynamoDB's GetItem.
        """
        cls.require_tenant_id()
        return get_item_by_key(cls.model_cls, {"invoice_id": invoice_id, "exp": int(exp)})
