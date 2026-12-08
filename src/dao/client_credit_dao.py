from src.models.client_credit import ClientCreditEntry
from src.dao.base_dao import BaseDAO
from decimal import Decimal


class ClientCreditDAO(BaseDAO):
    """
    Data access object for ClientCreditEntry (store credit ledger).
    """
    model_cls = ClientCreditEntry

    @classmethod
    def get_by_client_id(cls, client_id):
        """
        Get all credit entries for a client, ordered by creation date (oldest first).
        """
        return cls.get_by_secondary_key("ClientIdIndex", "client_id", client_id) or []

    @classmethod
    def get_credit_balance(cls, client_id):
        """
        Compute total credit balance for a client (sum of all amounts).
        Returns Decimal, never negative.
        """
        entries = cls.get_by_client_id(client_id)
        total = Decimal(0)
        for entry in entries:
            total += Decimal(str(entry.amount or 0))
        return max(total, Decimal(0))
