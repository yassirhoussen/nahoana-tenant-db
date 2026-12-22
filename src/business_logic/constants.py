"""The fixed values the business logic reads (status sets, limits, error codes, field lists, feature flags), grouped by the module that uses them."""
from decimal import Decimal

from src.models.constants import DeliveryMethod, ErrorCode, InvoiceStatus, OrderStatus, PaymentSource, PaymentStatus, UserRole
from src.services.audit import AuditType


# ----- analytics_logic -------------------------------------------------------------------------------------

DASHBOARD_PERIODS = ("hourly", "daily", "weekly", "monthly")

TREND_PERIODS = ("daily", "weekly", "monthly", "yearly")

FILTER_TYPES = ("month", "last_30_days", "day", "hour", "weekday_last_week", "trimester", "semester", "month_range", "season", "range")

NEEDS_VALUE = ("month", "day", "hour", "weekday_last_week", "trimester", "semester", "month_range", "season")

VIEWER_HIDDEN = ("total_revenue", "revenue_recognition", "top_items", "revenue_by_period", "total_clients")   # a VIEWER sees activity, not money


# ----- audit_view ------------------------------------------------------------------------------------------

CSV_COLUMNS = (
    "event_id", "occurred_at", "event_type", "outcome", "failure_reason", "actor_user_id", "actor_username",
    "actor_role", "actor_kind", "operator", "platform_staff", "target_type", "target_id", "attempted_username", "attempted_workspace",
    "changes", "client_ip", "user_agent", "request_id",
)

FILTER_NAMES = ("event_type", "actor_user_id", "target_id", "outcome", "actor_kind", "operator")


# ----- auth_logic ------------------------------------------------------------------------------------------

GENERIC_LOGIN_ERROR = "Invalid username or password"

# A scrypt hash (werkzeug's default parameters) of a random value nobody kept. A login for an unknown user or workspace checks
# the password against it, so that path costs the same time as a real one. Fixed here, not generated at import: generating it
# took ~100 ms of every cold start, and generating it on first use would make that one request visibly slower than the rest.
_DUMMY_PASSWORD_HASH = "scrypt:32768:8:1$l9YRLPn5Fhvg6Gwf$981578705644424ca210ab80c8eefe3122a8bc2f47953218d0970317933cf8c8123b118b7682c3e5d6f287ced759b31828c25a497af8d41f7cbed9aed8857cee"

GENERIC_RESET_ERROR = "Invalid or expired reset code"

INVALID_CHALLENGE = "Invalid or expired challenge, please log in again"

# Checked when the username doesn't exist, so an unknown username costs the
# same time as a wrong password.


# ----- client_logic ----------------------------------------------------------------------------------------

MAX_MERGE_SECONDARIES = 50   # the commit is one transaction (at most 100 writes: the secondaries plus the audit event)


# ----- delivery_logic --------------------------------------------------------------------------------------

FEE_STEP = 0.25   # fees are rounded UP to the next quarter


# ----- features --------------------------------------------------------------------------------------------

FEATURES = ("customization", "partial_payment", "store_credit", "sort_order", "multi_category", "shared_customization_groups", "payment_due_dates", "inventory", "order_board", "waitlist", "bulk_order_status", "market_hours")

# order_self_service_mode -> the highest order-view link scope a tenant allows.
SELF_SERVICE_SCOPE_CEILING = {
    "staff_only": "read",
    "pay_only": "pay",
    "full_self_service": "full",
}

INVENTORY_OFF = "Inventory management is not enabled for this workspace"


# ----- inventory_logic -------------------------------------------------------------------------------------

RETRIES = 8

NOT_ITEMS = ("tip", "discount")        # the sentinel lines of an order are not catalogue items


# ----- invoice_logic ---------------------------------------------------------------------------------------

TERMINAL_INVOICE_STATUSES = {InvoiceStatus.PAID, InvoiceStatus.REFUNDED, InvoiceStatus.CREDITED, InvoiceStatus.CANCELLED}

ORDER_FORWARD_ELIGIBLE_STATUSES = {OrderStatus.DEPOSIT_RECEIVED, OrderStatus.PAYMENT_RECEIVED}


# ----- item_logic ------------------------------------------------------------------------------------------

NULLISH = (None, "", "undefined", "null")


# ----- market_logic ----------------------------------------------------------------------------------------

ADDRESS_DIFF_FIELDS = ("civic_number", "street_name", "town", "postal_code", "province", "country")


# ----- order_service ---------------------------------------------------------------------------------------

ADDRESS_REQUIRED = ("civic_number", "street_name", "town", "province", "postal_code", "country")

AUDIT_FIELDS = ("status", "delivery_method", "delivery_date", "delivery_note", "delivery_address", "discount_ids",
                "allow_partial_payment", "items", "prep_status")

AUDIT_MASKED = ("delivery_address", "delivery_note")           # where the customer lives / what they wrote: said to have changed, not shown

SUMMARY_FIELDS = ("pre_discount_total", "discounted_subtotal", "discount_total", "taxable_subtotal", "non_taxable_subtotal", "tax",
                  "total_before_charge", "total_after_charge", "charge_type", "charge_amount", "tip_amount", "tip_tax",
                  "total_before_tip", "payment_total", "balance_due")

ORDER_STATUSES = tuple(v for k, v in vars(OrderStatus).items() if isinstance(v, str) and not k.startswith("_"))


# ----- pay_link_logic --------------------------------------------------------------------------------------

# What the optional fee-breakdown / gateway-audit fields of a payment are forwarded as (docs/archive/PAY_LINK_PAYMENT_DETAIL_REQUEST.md).
FORWARDED = ("sub_total", "tax", "discount", "charge_amount", "charge_type", "transaction_ip", "payment_datetime",
             "status", "notes", "transaction_gateway_detail")


# ----- payment_intent --------------------------------------------------------------------------------------

BELOW_MINIMUM, NOT_ALLOWED, OVER = "below_minimum_deposit", "not_an_allowed_amount", "over_balance"

INVALID, MISMATCH, REUSED = "intent_invalid", "intent_mismatch", "intent_reused"

_CODES = {OVER: ErrorCode.OVER_BALANCE, BELOW_MINIMUM: ErrorCode.BELOW_MINIMUM_DEPOSIT, NOT_ALLOWED: ErrorCode.AMOUNT_NOT_ALLOWED}

_TEXT = {OVER: "That is more than the balance due.", BELOW_MINIMUM: "That is below the minimum deposit.",
         NOT_ALLOWED: "That amount is not allowed for this order."}


# ----- payment_logic ---------------------------------------------------------------------------------------

# Order/invoice states where money should never be accepted. Deliberately
# narrow: Delivered/Completed are terminal but still legitimately payable
# (a customer can owe a balance after fulfillment — see CLAUDE.md's Order
# Flow section), so only the "this is not happening" statuses are blocked.
_DEAD_ORDER_STATUSES = {OrderStatus.CANCELED}

_DEAD_INVOICE_STATUSES = {
    InvoiceStatus.CANCELLED,
    InvoiceStatus.REFUNDED,
    InvoiceStatus.CREDITED,
}

# Only gateway/external references are claimed. Internal numbers are not unique
# by construction (store credit uses STORE-CREDIT-<invoice_id>).
_CLAIMED_SOURCES = (PaymentSource.HELCIM, PaymentSource.SQUARE)

_DUPLICATE_CODE = "duplicate_transaction"

_FOLLOW_UP_ATTEMPTS = 3

# Refunds (docs/new/CLIENT_INVOICE_PAYMENT_HANDLERS.md). Order statuses a refund may start from, invoice statuses
# that are already final, and the sources a refund can be recorded for without a gateway call.
REFUNDABLE_ORDER_STATUSES = {OrderStatus.DEPOSIT_RECEIVED, OrderStatus.PAYMENT_RECEIVED, OrderStatus.DELIVERED, OrderStatus.COMPLETED}

REFUND_FINAL_INVOICE_STATUSES = {InvoiceStatus.REFUNDED, InvoiceStatus.CANCELLED}

MANUAL_REFUND_SOURCES = (PaymentSource.SQUARE, PaymentSource.CASH, PaymentSource.ETRANSFER, PaymentSource.INTERNAL)

# Statuses a payment can still leave for Canceled / Failed: only one that has not settled.
SETTLEABLE_STATUSES = {PaymentStatus.PENDING}


# ----- payment_schedule ------------------------------------------------------------------------------------

PAID, PARTIAL, NEXT, UPCOMING = "paid", "partial", "next", "upcoming"

_HUNDRED = Decimal(100)


# ----- platform_access -------------------------------------------------------------------------------------

ENTRY_USER_PREFIX = "platform:"


# ----- preorder_logic --------------------------------------------------------------------------------------

# What a checkout may set on a NEW client. Never client_id, status or merged_into: those would let a payload
# overwrite or hide someone else's record.
CLIENT_FIELDS = ("first_name", "last_name", "email", "phone_number", "billing_address", "billing_same_as_delivery", "client_type")


# ----- prep_queue ------------------------------------------------------------------------------------------

# Orders the kitchen has to deal with: confirmed or paid, and not yet out of the door.
QUEUE_STATUSES = (OrderStatus.CONFIRMED, OrderStatus.DEPOSIT_RECEIVED, OrderStatus.PAYMENT_RECEIVED, OrderStatus.IN_PREPARATION,
                  OrderStatus.READY_FOR_PICKUP, OrderStatus.READY_FOR_DELIVERY)


# ----- stock_count_logic -----------------------------------------------------------------------------------

MAX_LINES = 500


# ----- tax_regions -----------------------------------------------------------------------------------------

_COUNTRIES = {
    "CANADA": "CA", "CA": "CA", "CAN": "CA",
    "UNITED STATES": "US", "UNITED STATES OF AMERICA": "US", "USA": "US", "US": "US", "U.S.": "US", "U.S.A.": "US",
    "FRANCE": "FR", "FR": "FR",
    "UNITED KINGDOM": "GB", "UK": "GB", "GB": "GB", "GREAT BRITAIN": "GB",
    "MEXICO": "MX", "MX": "MX",
}

_CANADIAN_PROVINCES = {
    "ALBERTA": "AB", "BRITISH COLUMBIA": "BC", "MANITOBA": "MB", "NEW BRUNSWICK": "NB",
    "NEWFOUNDLAND AND LABRADOR": "NL", "NEWFOUNDLAND": "NL", "NOVA SCOTIA": "NS",
    "NORTHWEST TERRITORIES": "NT", "NUNAVUT": "NU", "ONTARIO": "ON", "PRINCE EDWARD ISLAND": "PE",
    "QUEBEC": "QC", "QUÉBEC": "QC", "SASKATCHEWAN": "SK", "YUKON": "YT",
}

_CANADIAN_CODES = set(_CANADIAN_PROVINCES.values())


# ----- tenant_lifecycle ------------------------------------------------------------------------------------

EXPORT_FORMAT = 1


# ----- tracking_logic --------------------------------------------------------------------------------------

# The steps a customer follows, in order, for each way of getting the order. Deposit Received sits between
# Confirmed and Payment Received and is not a step of its own; Draft is before the first step.
COMMON = [OrderStatus.PLACED, OrderStatus.CONFIRMED, OrderStatus.PAYMENT_RECEIVED, OrderStatus.IN_PREPARATION]

FLOW = {
    DeliveryMethod.DELIVERY: COMMON + [OrderStatus.READY_FOR_DELIVERY, OrderStatus.IN_TRANSIT, OrderStatus.DELIVERED],
    DeliveryMethod.PICKUP: COMMON + [OrderStatus.READY_FOR_PICKUP, OrderStatus.COMPLETED],
}


# ----- user_logic ------------------------------------------------------------------------------------------

ROLE_RANK = {UserRole.VIEWER: 0, UserRole.MANAGER: 1, UserRole.ADMIN: 2, UserRole.SUPER_ADMIN: 3}

FIELD_ALIASES = {"first_name": "firstname", "last_name": "lastname"}

USERNAME_RULE = "username must be 3 to 64 characters: letters, digits, '.', '_' or '-' (no spaces or '@')"

# Fields whose old and new values go into the audit record (never a password or a code).
AUDIT_USER_FIELDS = ("username", "email", "firstname", "lastname", "phone", "role", "status", "mfa", "client_id")

_EVENT_FOR_FIELD = {
    "role": AuditType.USER_ROLE_CHANGED,
    "status": AuditType.USER_STATUS_CHANGED,
    "mfa": AuditType.USER_MFA_CHANGED,
}


# ----- waitlist_logic --------------------------------------------------------------------------------------

MAX_WAITING_PER_ITEM = 1000


# ----- branding_logic --------------------------------------------------------------------------------------

BRANDING_FIELDS_NOT_IN_BLOCK = ("public_mode",)   # reported beside the branding block, not inside it
