"""
Client rules that are more than one record: duplicates, merging accounts, store credit
(docs/new/CLIENT_INVOICE_PAYMENT_HANDLERS.md). Handlers parse the request and call these; nothing here knows about
`request` or `g`.
"""
import logging
from datetime import datetime
from decimal import Decimal

from src.dao.customer.client_credit_dao import ClientCreditDAO
from src.dao.customer.client_dao import ClientDAO
from src.dao.sales.invoice_dao import InvoiceDAO
from src.dao.sales.order_dao import OrderDAO
from src.dao.sales.payment_dao import PaymentDAO
from src.exceptions import NotFound, ValidationFailed
from src.models.customer.client_credit import ClientCreditEntry
from src.models.constants import ClientStatus
from src.services import audit
from src.services.audit import AuditType
from src.core.base_logic import BaseLogic
from src.business_logic.constants import MAX_MERGE_SECONDARIES

logger = logging.getLogger(__name__)


# ----- matching ---------------------------------------------------------------------------------


class ClientLogic(BaseLogic):
    """Client rules that are more than one record."""

    dao = ClientDAO
    label = "Client"

    @classmethod
    def match_reason(cls, a, b):
        """'both', 'email', 'phone' or None: which identifying field two clients share."""
        email = bool(a.email and b.email and a.email.lower() == b.email.lower())
        phone = bool(a.phone_number and b.phone_number and a.phone_number == b.phone_number)
        return "both" if email and phone else "email" if email else "phone" if phone else None

    @classmethod
    def duplicate_hint(cls, client, others):
        """{client_id, match_reason} of another active client sharing the email or phone, else None."""
        for other in others:
            if other.client_id == client.client_id or getattr(other, "status", None) in (ClientStatus.DELETED, ClientStatus.MERGED):
                continue
            reason = cls.match_reason(client, other)
            if reason:
                return {"client_id": other.client_id, "match_reason": reason}
        return None

    @classmethod
    def pick_one(cls, matches):
        """One client out of an email / phone lookup: an active record before a merged one, then the oldest."""
        if not matches:
            return None
        return sorted(matches, key=lambda c: (getattr(c, "status", None) == ClientStatus.MERGED, str(getattr(c, "created_at", "") or "")))[0]

    # ----- merge ------------------------------------------------------------------------------------

    @classmethod
    def _load(cls, client_id, label):
        client = ClientDAO.get({"client_id": client_id})
        if not client:
            raise NotFound(f"{label} client {client_id} not found")
        return client

    @classmethod
    def preview(cls, primary_id, secondary_ids):
        """The merge preview: the primary, and per secondary its counts and whether it is safe (shares email or phone)."""
        primary = cls._load(primary_id, "Primary")
        secondaries, all_safe = [], True
        for sid in secondary_ids:
            secondary = cls._load(sid, "Secondary")
            reason = cls.match_reason(primary, secondary)
            all_safe = all_safe and reason is not None
            secondaries.append({
                "client": secondary.to_dict(), "match_reason": reason or "none", "safe_to_merge": reason is not None,
                "order_count": len(OrderDAO.get_by_secondary_key("ClientIdIndex", "client_id", sid) or []),
                "invoice_count": len(InvoiceDAO.lookup_by_index("ClientIdIndex", "client_id", sid) or []),
            })
        return {
            "primary": primary.to_dict(),
            "primary_order_count": len(OrderDAO.get_by_secondary_key("ClientIdIndex", "client_id", primary_id) or []),
            "primary_invoice_count": len(InvoiceDAO.lookup_by_index("ClientIdIndex", "client_id", primary_id) or []),
            "secondaries": secondaries, "all_safe": all_safe,
        }

    @classmethod
    def merge(cls, primary_id, secondary_ids):
        """
        Move every order, invoice and payment of each secondary to the primary and mark the secondary merged (kept
        for audit, never deleted). Every secondary is validated before anything is written; if a write fails the
        records already moved are put back before the error is raised. Returns the counts.
        """
        if len(secondary_ids) > MAX_MERGE_SECONDARIES:
            raise ValidationFailed(f"At most {MAX_MERGE_SECONDARIES} accounts can be merged in one call")
        primary = cls._load(primary_id, "Primary")
        secondaries = []
        for sid in secondary_ids:
            secondary = cls._load(sid, "Secondary")
            if cls.match_reason(primary, secondary) is None:
                raise ValidationFailed(f"Merge blocked: client {sid} does not share a matching email or phone number with the primary")
            secondaries.append(secondary)

        moved_orders, moved_invoices, moved_payments = [], [], []        # (record, original secondary id)
        try:
            for secondary in secondaries:
                sid = secondary.client_id
                orders = OrderDAO.get_by_secondary_key("ClientIdIndex", "client_id", sid) or []
                invoices = InvoiceDAO.lookup_by_index("ClientIdIndex", "client_id", sid) or []
                # Payments by order (old records predate Payment.client_id), then those with a client_id and no linked order.
                payments, seen = [], set()
                for order in orders:
                    payments.extend(PaymentDAO.get_by_secondary_key("OrderIdIndex", "order_id", order.order_id) or [])
                    seen.add(order.order_id)
                payments.extend(p for p in (PaymentDAO.find_by_attribute("client_id", sid) or []) if p.order_id not in seen)

                for order in orders:
                    order.client_id = primary_id
                    OrderDAO.save(order)
                    moved_orders.append((order, sid))
                for invoice in invoices:
                    invoice.client_id = primary_id
                    InvoiceDAO.save(invoice)
                    moved_invoices.append((invoice, sid))
                for payment in payments:
                    payment.client_id = primary_id
                    PaymentDAO.save(payment)
                    moved_payments.append((payment, sid))
            # The commit point: every secondary is marked merged and the audit event is written in ONE transaction, so
            # a merge is on record exactly when it took effect. (The record moves above cannot be one transaction:
            # they can be thousands of rows. They are undone below if this step does not complete.)
            for secondary in secondaries:
                secondary.status, secondary.merged_into = ClientStatus.MERGED, primary_id
                secondary.updated_at = datetime.now()
            event = audit.build(
                AuditType.CLIENT_MERGED, target_type="client", target_id=primary_id,
                changes=[audit.change("merged_clients", None, ",".join(secondary_ids)), audit.change("orders_moved", None, len(moved_orders)),
                         audit.change("invoices_moved", None, len(moved_invoices)), audit.change("payments_moved", None, len(moved_payments))])
            ClientDAO.save_with(secondaries[0], *[("put", ClientDAO.model_cls, other, None) for other in secondaries[1:]], audit.op(event))
            for other in secondaries[1:]:
                ClientDAO._after_write(other)
        except Exception as exc:
            logger.error("Merge write failed: rolling back", exc_info=True)
            cls._rollback(moved_orders, moved_invoices, moved_payments)
            audit.record_quietly(audit.build(
                AuditType.CLIENT_MERGED, outcome=audit.Outcome.FAILURE, failure_reason="write failed, records moved back",
                target_type="client", target_id=primary_id,
                changes=[audit.change("merged_clients", None, ",".join(secondary_ids)), audit.change("error", None, type(exc).__name__)]))
            raise
        return {"primary_id": primary_id, "secondary_ids": list(secondary_ids), "orders_moved": len(moved_orders),
                "invoices_moved": len(moved_invoices), "payments_moved": len(moved_payments)}

    @classmethod
    def _rollback(cls, orders, invoices, payments):
        """Best effort: every revert is attempted, failures are logged, none is raised."""
        for moved, dao in ((orders, OrderDAO), (invoices, InvoiceDAO), (payments, PaymentDAO)):
            for record, original in moved:
                try:
                    record.client_id = original
                    dao.save(record)
                except Exception:  # noqa: BLE001
                    logger.error("Rollback failed for %s", type(record).__name__, exc_info=True)

    # ----- store credit -----------------------------------------------------------------------------

    @classmethod
    def issue_credit(cls, client_id, amount: Decimal, reason: str, source_payment_id=None, valid_until=None):
        """A +amount ledger entry. When it comes from a payment it may not exceed that payment's total."""
        if not ClientDAO.get({"client_id": client_id}):
            raise NotFound("Client not found")
        if amount <= 0:
            raise ValidationFailed("Amount must be positive")
        if source_payment_id:
            payment = PaymentDAO.get({"payment_id": source_payment_id})
            if not payment:
                raise NotFound("Source payment not found")
            total = Decimal(str(payment.total or 0))
            if amount > total:
                raise ValidationFailed(f"Credit amount {amount} exceeds payment total {total}")
        entry = ClientCreditEntry(client_id=client_id, amount=amount, reason=reason,
                                  source_payment_id=source_payment_id, valid_until=valid_until)
        return audit.save(ClientCreditDAO, entry, AuditType.STORE_CREDIT_ISSUED, "client", client_id,
                          [audit.change("amount", None, amount), audit.change("reason", None, reason),
                           audit.change("source_payment_id", None, source_payment_id)])
