from src.models.customer.client_credit import ClientCreditEntry
from src.core.base_dao import BaseDAO
from decimal import Decimal


class ClientCreditDAO(BaseDAO):
    """
    Data access object for ClientCreditEntry (store credit ledger).
    """
    model_cls = ClientCreditEntry
    requires_tenant = True  # tenant table: every method raises TenantNotSetError without a tenant

    @classmethod
    def get_by_client_id(cls, client_id):
        """
        Get all credit entries for a client, ordered by creation date (oldest first).
        """
        cls.require_tenant_id()
        entries = cls.get_by_secondary_key("ClientIdIndex", "client_id", client_id) or []
        # The physical index is tenant_id + client_id (Phase 3 record P2), so
        # its order is no longer created_at: sort here.
        return sorted(entries, key=lambda e: str(getattr(e, "created_at", "") or ""))

    @classmethod
    def get_credit_balance(cls, client_id):
        """
        Compute total credit balance for a client (sum of all amounts).
        Returns Decimal, never negative.
        """
        cls.require_tenant_id()
        entries = cls.get_by_client_id(client_id)
        total = Decimal(0)
        for entry in entries:
            total += Decimal(str(entry.amount or 0))
        return max(total, Decimal(0))
