"""
Staff-sent invoice mail (docs/INVOICE_EMAIL_ROUTES_REQUEST.md): `send_invoice` and `send_balance_reminder`. Customer mail, so
it counts against `limits.emails_per_day` and leaves from the tenant's own verified sender (EmailService.send_email). Handlers
authenticate and parse; nothing here knows `request` or `g`.

Same invoice to the same recipient twice within a minute: 409 DUPLICATE_SEND (a counter in the platform AuthAttempt table;
a send that fails gives its slot back so the retry is allowed). Sending mints a fresh pay link, which retires the earlier one.
"""
import hashlib
import logging
import time
from decimal import Decimal
from urllib.parse import quote

from src.business_logic.sales.payment_intent import PaymentIntent
from src.business_logic.sales.payment_logic import PaymentLogic
from src.business_logic.sales.payment_schedule import PaymentSchedule
from src.business_logic.sales.pay_link_logic import PayLinkLogic
from src.business_logic.sales.order_service import OrderService
from src.config.config import config
from src.config.tenant_settings import current_settings
from src.core.base_logic import BaseLogic
from src.dao.customer.client_dao import ClientDAO
from src.dao.sales.order_dao import OrderDAO
from src.dao.sales.payment_dao import PaymentDAO
from src.dao.tenant.auth_attempt_dao import AuthAttemptDAO
from src.email_template.invoice_email import generate_balance_reminder_email, generate_invoice_email
from src.email_template.language import Language
from src.exceptions import Conflict, NhBaseException, NotFound, RateLimited, RuleViolation, ValidationFailed
from src.models.constants import ErrorCode, InvoiceStatus, PaymentStage, PaymentStatus
from src.models.tenant.tenant_settings import SelfServiceMode
from src.services import audit
from src.services.audit import AuditType
from src.services.email_service import EmailService
from src.utils.utils import decimal_2_places
from src.utils.tenant_context import get_current_tenant
from src.core.model_helpers.validators import is_valid_email

logger = logging.getLogger(__name__)

DUPLICATE_WINDOW_SECONDS = 60
MAX_EMAIL_LENGTH = 254


class InvoiceEmailLogic(BaseLogic):

    # ----- shared ----------------------------------------------------------------------------------------------------

    @classmethod
    def _origin(cls) -> str:
        return (current_settings().urls.shop or config.get("SHOP_CANONICAL_ORIGIN", "")).rstrip("/")

    @classmethod
    def _load(cls, invoice):
        order = OrderDAO.get({"order_id": invoice.order_id}) if invoice.order_id else None
        if not order:
            raise NotFound("Order not found")
        client = ClientDAO.get({"client_id": invoice.client_id or order.client_id})
        return order, client

    @classmethod
    def _recipient(cls, requested, client) -> str:
        address = (requested or (client.email if client else "") or "").strip()
        if not address:
            raise ValidationFailed("This client has no email address: send recipient_email")
        if len(address) > MAX_EMAIL_LENGTH or not is_valid_email(address):
            raise ValidationFailed("recipient_email must be a valid email address")
        return address

    @classmethod
    def _guard(cls, kind, invoice_id, recipient):
        """Take the one-per-minute slot for (invoice, recipient); returns the key so a failed send can give it back."""
        subject = f"{get_current_tenant().tenant_id}:{invoice_id}:{hashlib.sha256(recipient.lower().encode()).hexdigest()[:16]}"
        if AuthAttemptDAO.hit(kind, subject, DUPLICATE_WINDOW_SECONDS) > 1:
            AuthAttemptDAO.release(kind, subject, DUPLICATE_WINDOW_SECONDS)
            raise Conflict("This invoice was already sent to this address a moment ago", error_code=ErrorCode.DUPLICATE_SEND)
        return subject

    @classmethod
    def _deliver(cls, kind, subject_key, recipient, subject, plain, html):
        result = EmailService().send_email(to_address=recipient, subject=subject, body_text=plain, body_html=html)
        if result.get("success"):
            return
        AuthAttemptDAO.release(kind, subject_key, DUPLICATE_WINDOW_SECONDS)
        error = result.get("error") or "unknown error"
        if "Daily email limit" in error:
            raise RateLimited("The daily email limit is reached", ErrorCode.RATE_LIMITED, retry_after=3600)
        raise NhBaseException(f"The email could not be sent: {error}", 502, ErrorCode.EMAIL_SEND_FAILED)

    @classmethod
    def _payments(cls, invoice):
        rows = [p for p in PaymentDAO.get_by_secondary_key("InvoiceIdIndex", "invoice_id", invoice.invoice_id) or []
                if p.payment_stage != PaymentStage.REFUND and p.status == PaymentStatus.COMPLETED]
        rows.sort(key=lambda p: str(p.payment_datetime or ""))
        return [p.to_dict() for p in rows]

    # ----- the invoice -----------------------------------------------------------------------------------------------

    @classmethod
    def send_invoice(cls, invoice, recipient_email=None) -> dict:
        order, client = cls._load(invoice)
        recipient = cls._recipient(recipient_email, client)
        invoice_dict = invoice.to_dict()
        receipt = invoice.status == InvoiceStatus.PAID
        slot = cls._guard("invoice-send", invoice.invoice_id, recipient)

        pay_url = ""
        owes = Decimal(str(invoice_dict.get("balance_due") or 0)) > 0
        mode = get_current_tenant().settings.features.order_self_service_mode
        if not receipt and owes and PaymentLogic.is_payable(order, invoice) and mode != SelfServiceMode.STAFF_ONLY:
            try:
                exp = int(time.time()) + current_settings().links.order_view_expiry_seconds
                token, _scope = OrderService.mint_link(order, exp, "pay")
                pay_url = f"{cls._origin()}/order/{order.order_id}?t={token}"
            except Exception:  # noqa: BLE001 - the mail still goes, without the link, and the answer says so
                logger.warning("[invoice_email_no_link] invoice=%s", invoice.invoice_id, exc_info=True)

        plain, html = generate_invoice_email({"invoice": invoice_dict, "order": order.to_dict(), "client": client.to_dict() if client else {},
                                              "payments": cls._payments(invoice) if receipt else [], "pay_url": pay_url})
        number, lang = invoice.invoice_number or invoice.invoice_id, Language.current()
        store = current_settings().store.name
        subject = (lang.t(f"Votre reçu {store} – {number}", f"Your {store} receipt {number}") if receipt
                   else lang.t(f"Votre facture {store} – {number}", f"Your {store} invoice {number}"))
        cls._deliver("invoice-send", slot, recipient, subject, plain, html)
        audit.record_quietly(audit.build(AuditType.INVOICE_EMAILED, target_type="invoice", target_id=invoice.invoice_id, changes=[
            audit.change("recipient_domain", None, recipient.rsplit("@", 1)[-1]), audit.change("receipt", None, str(receipt).lower())]))
        return {"sent_to": recipient, "subject": subject, "pay_link_included": bool(pay_url), "receipt": receipt}

    # ----- the balance reminder --------------------------------------------------------------------------------------

    @classmethod
    def send_balance_reminder(cls, invoice, recipient_email=None, amount=None) -> dict:
        order, client = cls._load(invoice)
        invoice_dict = invoice.to_dict()
        balance = decimal_2_places(Decimal(str(invoice_dict.get("balance_due") or 0)))
        if balance <= 0:
            raise Conflict("Nothing is left to pay on this invoice", error_code=ErrorCode.NO_BALANCE_DUE)
        if not order.allow_partial_payment:
            raise Conflict("This order is not on a partial-payment plan", error_code=ErrorCode.PARTIAL_PAYMENT_NOT_ALLOWED)
        if not PaymentLogic.is_payable(order, invoice):
            raise Conflict("This invoice is no longer payable", error_code=ErrorCode.INVOICE_NOT_PAYABLE)
        recipient = cls._recipient(recipient_email, client)

        if amount is None:
            schedule = PaymentSchedule.for_invoice(invoice_dict, order)
            amount = Decimal(schedule["next"]["amount_due"]) if schedule and schedule.get("next") else balance
        amount = decimal_2_places(Decimal(str(amount)))
        if amount <= 0:
            raise ValidationFailed("amount must be greater than zero")
        amount = min(amount, balance)
        violation = PaymentIntent.rule_violation(invoice_dict, order, amount)
        if violation:
            raise RuleViolation(f"This amount is not allowed for this invoice ({violation[0]})", violation[0], **violation[1])

        slot = cls._guard("invoice-reminder", invoice.invoice_id, recipient)
        try:
            exp = int(time.time()) + current_settings().links.pay_link_expiry_seconds
            token = PayLinkLogic.mint(invoice.invoice_id, exp)
        except Exception:
            AuthAttemptDAO.release("invoice-reminder", slot, DUPLICATE_WINDOW_SECONDS)
            raise
        cents = int((amount * 100).to_integral_value())
        pay_url = f"{cls._origin()}/pay-balance/{invoice.invoice_id}?amount={cents}&exp={exp}&plt={quote(token, safe='')}"
        after = balance - amount
        due_context = "final" if after <= 0 else "installment"

        plain, html = generate_balance_reminder_email({
            "invoice": invoice_dict, "order": order.to_dict(), "client": client.to_dict() if client else {},
            "amount": str(amount), "balance_after": str(after), "due_context": due_context, "pay_url": pay_url})
        lang, store = Language.current(), current_settings().store.name
        number = invoice.invoice_number or invoice.invoice_id
        subject = lang.t(f"Rappel de paiement {store} – {number}", f"Payment reminder from {store} – {number}")
        cls._deliver("invoice-reminder", slot, recipient, subject, plain, html)
        audit.record_quietly(audit.build(AuditType.BALANCE_REMINDER_SENT, target_type="invoice", target_id=invoice.invoice_id, changes=[
            audit.change("recipient_domain", None, recipient.rsplit("@", 1)[-1]), audit.change("amount", None, str(amount))]))
        return {"sent_to": recipient, "amount": str(amount), "balance_after": str(after), "due_context": due_context, "pay_link_expires_at": exp}
