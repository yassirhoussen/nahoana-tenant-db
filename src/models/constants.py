class MarketType:
    SEASONAL = "seasonal"
    PERMANENT = "permanent"
    ONE_TIME = "pop-up"


class MarketStatus:
    ACTIVE = "Active"
    INACTIVE = "Inactive"


class OrderStatus:
    DRAFT = "Draft"
    PLACED = "Placed"
    CONFIRMED = "Confirmed"
    DEPOSIT_RECEIVED = "Deposit Received"
    PAYMENT_RECEIVED = "Payment Received"
    CANCELED = "Canceled"
    IN_PREPARATION = "In Preparation"
    READY_FOR_PICKUP = "Ready for pick-up"
    READY_FOR_DELIVERY = "Ready for delivery"
    IN_TRANSIT = "In Transit"
    DELIVERED = "Delivered"
    COMPLETED = "Completed"  # Pickup-flow terminal status: customer has picked up the order.
    # Parallel to DELIVERED (the delivery-flow terminal status) — same rank in _ORDER,
    # since an order is exclusively pickup or delivery and the two are never compared directly.

    # Define the order of statuses
    _ORDER = [
        DRAFT,
        PLACED,
        CONFIRMED,
        DEPOSIT_RECEIVED,
        PAYMENT_RECEIVED,
        IN_PREPARATION,
        READY_FOR_PICKUP,
        READY_FOR_DELIVERY,
        IN_TRANSIT,
        DELIVERED,
        COMPLETED,  # Pickup-flow terminal status, parallel to DELIVERED
        CANCELED,  # Canceled can happen at any time, but typically considered final
    ]

    @classmethod
    def is_greater_than(cls, status1, status2):
        """Check if status1 comes after status2 in the order."""
        if status1 not in cls._ORDER or status2 not in cls._ORDER:
            raise ValueError("Invalid status value")
        return cls._ORDER.index(status1) > cls._ORDER.index(status2)

    @classmethod
    def get_order_index(cls, status):
        """Get the index of a status in the order."""
        return cls._ORDER.index(status)


class DeliveryMethod:
    PICKUP = "Pickup"
    DELIVERY = "Delivery"


class InvoiceStatus:
    DRAFT = "Draft"
    PENDING = "Pending"
    SENT = "Sent"
    PAID = "Paid"
    OVERDUE = "Overdue"
    CANCELLED = "Cancelled"
    REFUNDED = "Refunded"
    CREDITED = "Credited"
    # Legacy alias kept for backward-compat reads from DynamoDB
    ISSUED = "Issued"

    # Canonical set of valid (non-legacy) statuses used for validation
    VALID_STATUSES = {
        DRAFT,
        PENDING,
        SENT,
        PAID,
        OVERDUE,
        CANCELLED,
        REFUNDED,
        CREDITED,
    }


class PaymentType:
    CREDIT_CARD = "Credit Card"
    DEBIT_CARD = "Debit Card"
    IN_PERSON = "Square (in-person card)"
    CASH = "Cash"
    ETRANSFER = "E-Transfer"
    ACH = "ACH"


class PaymentSource:
    """
    Identifies the processor / gateway / channel that actually handled the transaction.
    Used to determine the correct refund route:
      - HELCIM   → reverse via Helcim API
      - SQUARE   → reverse via Square API
      - CASH     → manual in-store reversal
      - ETRANSFER → manual bank-side reversal
      - INTERNAL → internal adjustment (gift card, store credit, admin override)
    """

    HELCIM = "Helcim"
    SQUARE = "Square"
    CASH = "Cash"
    ETRANSFER = "E-Transfer"
    INTERNAL = "Internal"


class PaymentStatus:
    PENDING = "Pending"
    COMPLETED = "Completed"
    FAILED = "Failed"
    REFUNDED = "Refunded"
    CANCELED = "Canceled"


class PaymentMethod:
    ONLINE = "Online"
    OFFLINE = "Offline"


class PaymentStage:
    PARTIAL = "Partial"
    FULL = "Full"
    REFUND = "Refund"


class DiscountStatus:
    ACTIVE = "active"
    INACTIVE = "inactive"
    SUSPENDED = "suspended"
    CANCELED = "canceled"
    EXPIRED = "expired"
    DELETED = "deleted"


class DiscountScope:
    ORDER = "order"
    ITEM = "item"
    CATEGORY = "category"
    ASSOCIATED_ITEMS = "associated_items"


class DiscountType:
    PERCENT = "percent"
    PRICE = "price"  # Price-based discount, not percentage based
    FIXED = "fixed"  # Fixed amount discount, not percentage or price based


class DiscountApplyType:
    PRE_TAX = "pre_tax"
    POST_TAX = "post_tax"
    NONE = "none"  # No tax applied, discount is flat


class CategoryStatus:
    ACTIVE = "active"
    INACTIVE = "inactive"
    SUSPENDED = "suspended"
    ARCHIVED = "archived"
    DELETED = "deleted"


class clientType:
    INDIVIDUAL = "individual"
    BUSINESS = "business"


class ClientStatus:
    ACTIVE = "active"
    INACTIVE = "inactive"
    DELETED = "deleted"
    MERGED = "merged"


class ClientType:
    INDIVIDUAL = "individual"
    BUSINESS = "business"
    ORGANIZATION = "organization"
    GOVERNMENT = "government"


class ItemBundleType:
    SINGLE = "single"
    COMBO = "combo"
    TRIO = "trio"


class ItemStatus:
    ACTIVE = "active"
    INACTIVE = "inactive"
    SUSPENDED = "suspended"
    ARCHIVED = "archived"
    DELETED = "deleted"


class StockMovementType:
    """Why an option's stock changed (src/models/inventory/stock_movement.py). `sale` and `return` are written by order changes only."""
    SALE = "sale"              # out, automatic: an order took it
    RETURN = "return"          # in, automatic: an order change or cancel gave it back
    RESTOCK = "restock"        # in, manual
    LOST = "lost"              # out, manual, needs a reason
    DAMAGED = "damaged"        # out, manual, needs a reason
    EXPIRED = "expired"        # out, manual, needs a reason
    ADJUSTMENT = "adjustment"  # either way, manual, needs a reason (stock-take corrections, the opening count)
    WRITE_OFF = "write_off"    # out, manual, needs a reason: a shortage accepted as shrinkage with no better cause
    THEFT = "theft"            # out, manual, needs a reason

    AUTOMATIC = (SALE, RETURN)
    MANUAL = (RESTOCK, LOST, DAMAGED, EXPIRED, WRITE_OFF, THEFT, ADJUSTMENT)
    ALL = AUTOMATIC + MANUAL
    NEEDS_REASON = (LOST, DAMAGED, EXPIRED, WRITE_OFF, THEFT, ADJUSTMENT)
    OUT = (SALE, LOST, DAMAGED, EXPIRED, WRITE_OFF, THEFT)      # delta must be negative
    IN = (RETURN, RESTOCK)                    # delta must be positive


class CountDecision:
    """What staff decide for one discrepancy of a stock count (src/business_logic/inventory/stock_count_logic.py)."""
    WRITE_OFF = "write_off"                  # short: accepted as shrinkage
    LOST = "lost"                            # short: lost
    DAMAGED = "damaged"                      # short: damaged, thrown away
    EXPIRED = "expired"                      # short: expired, thrown away
    THEFT = "theft"                          # short: stolen
    FOUND = "found"                          # over: stock turned up (adjustment in)
    UNRECORDED_RESTOCK = "unrecorded_restock"  # over: a delivery nobody recorded (restock in)
    COUNT_ERROR = "count_error"              # either: the count was wrong; the stock is not changed

    SHORT = (WRITE_OFF, LOST, DAMAGED, EXPIRED, THEFT, COUNT_ERROR)
    OVER = (FOUND, UNRECORDED_RESTOCK, COUNT_ERROR)
    ALL = (WRITE_OFF, LOST, DAMAGED, EXPIRED, THEFT, FOUND, UNRECORDED_RESTOCK, COUNT_ERROR)
    # the stock movement each decision writes (count_error writes none)
    MOVEMENT = {WRITE_OFF: StockMovementType.WRITE_OFF, LOST: StockMovementType.LOST, DAMAGED: StockMovementType.DAMAGED,
                EXPIRED: StockMovementType.EXPIRED, THEFT: StockMovementType.THEFT, FOUND: StockMovementType.ADJUSTMENT,
                UNRECORDED_RESTOCK: StockMovementType.RESTOCK}


class PrepStatus:
    """The kitchen's view of an order, separate from OrderStatus so production staff need no wider order access."""
    PENDING = "pending"
    IN_PREP = "in_prep"
    READY = "ready"
    ALL = (PENDING, IN_PREP, READY)


class UserRole:
    SUPER_ADMIN = "SUPER_ADMIN"
    ADMIN = "ADMIN"
    MANAGER = "MANAGER"
    VIEWER = "VIEWER"
    # Ascending privilege: a higher index outranks a lower one.
    ALL = (VIEWER, MANAGER, ADMIN, SUPER_ADMIN)


class UserMFA:
    NONE = "none"
    EMAIL = "email"
    SMS = "sms"
    PUSH = "push"
    OTP = "otp"
    ALL = (NONE, EMAIL, SMS, PUSH, OTP)


class UserStatus:
    ACTIVE = "active"
    INACTIVE = "inactive"
    SUSPENDED = "suspended"
    DELETED = "deleted"
    ALL = (ACTIVE, INACTIVE, SUSPENDED, DELETED)


class ErrorCode:
    """Machine-readable `error_code` carried beside `message` in error responses (Phase 4)."""
    SESSION_REQUIRED = "SESSION_REQUIRED"    # staff route called without a session token
    SESSION_EXPIRED = "SESSION_EXPIRED"      # token unknown, expired, or past the absolute cap
    SESSION_REVOKED = "SESSION_REVOKED"      # token revoked (logout, disable, role change, ...)
    TENANT_SUSPENDED = "TENANT_SUSPENDED"
    ROLE_FORBIDDEN = "ROLE_FORBIDDEN"
    FEATURE_DISABLED = "FEATURE_DISABLED"
    EMAIL_TAKEN = "EMAIL_TAKEN"
    USERNAME_TAKEN = "USERNAME_TAKEN"
    PASSWORD_TOO_WEAK = "PASSWORD_TOO_WEAK"
    RATE_LIMITED = "RATE_LIMITED"
    DUPLICATE_SEND = "DUPLICATE_SEND"              # the same invoice mail to the same recipient within a minute (409)
    NO_BALANCE_DUE = "NO_BALANCE_DUE"              # a balance reminder for an invoice with nothing left to pay (409)
    PARTIAL_PAYMENT_NOT_ALLOWED = "PARTIAL_PAYMENT_NOT_ALLOWED"  # a balance reminder for an order that is not on a partial-payment plan (409)
    INVOICE_NOT_PAYABLE = "INVOICE_NOT_PAYABLE"    # the order or invoice is cancelled, refunded or credited (409)
    EMAIL_SEND_FAILED = "EMAIL_SEND_FAILED"        # the mail could not be sent: nothing was delivered (502)
    OUTSIDE_DELIVERY_AREA = "OUTSIDE_DELIVERY_AREA"  # a delivery address farther than the tenant's max_distance_km
    OPERATOR_REQUIRED = "OPERATOR_REQUIRED"          # setup-db without X-Platform-Operator
    OPERATOR_FORBIDDEN = "OPERATOR_FORBIDDEN"        # a platform call whose bearer is not a Nahoana operator
    TENANT_READ_ONLY = "TENANT_READ_ONLY"            # a write in a tenant that is suspended or offboarding
    RETENTION_NOT_REACHED = "RETENTION_NOT_REACHED"  # deleting an offboarded tenant before its retention period ends
    EXPORT_FAILED = "EXPORT_FAILED"                  # the offboarding export could not be written (nothing changed)
    TENANT_VERSION_CONFLICT = "TENANT_VERSION_CONFLICT"  # the tenant was changed by someone else since it was read (409): read again, retry
    TENANT_STATE = "TENANT_STATE"                    # the tenant's status does not allow that action
    WINDOW_TOO_LARGE = "WINDOW_TOO_LARGE"    # audit read or export over the allowed number of days
    LAST_OPERATOR = "LAST_OPERATOR"          # the change would leave the operator tenant without an active SUPER_ADMIN
    LAST_ADMIN = "LAST_ADMIN"                # the change would leave the tenant without an active ADMIN
    API_VERSION_SUNSET = "API_VERSION_SUNSET"  # the API version in the URL was retired (410); data names the replacement
    API_ROUTE_RETIRED = "API_ROUTE_RETIRED"    # this route no longer exists in the requested version (410)
    INSUFFICIENT_STOCK = "INSUFFICIENT_STOCK"        # inventory.block_on_insufficient_stock: an order line asks for more than is on hand (data.short)
    ITEM_UNAVAILABLE = "ITEM_UNAVAILABLE"            # an item marked is_available=false was added to an order
    BELOW_MINIMUM_DEPOSIT = "BELOW_MINIMUM_DEPOSIT"  # a payment intent for less than the tenant's minimum deposit (data.minimum)
    AMOUNT_NOT_ALLOWED = "AMOUNT_NOT_ALLOWED"        # a payment intent for an amount the tenant's rule does not allow (data.allowed)
    OVER_BALANCE = "OVER_BALANCE"                    # a payment intent for more than the balance due
    VALIDATION_FAILED = "VALIDATION_FAILED"  # the body or query does not fit the route's schema; data.errors[] says where
    VERSION_CONFLICT = "VERSION_CONFLICT"    # If-Match no longer matches: the record changed since it was read (412); data.current_etag
    IF_MATCH_REQUIRED = "IF_MATCH_REQUIRED"  # this route insists on If-Match (428)


# The tenant whose SUPER_ADMIN users are the Nahoana platform operators (docs/HOWTO/HOWTO_PLATFORM_OPERATORS.md).
# A fixed constant, not a setting: protecting "the master tenant" must not move because an env var changed.
# Read it as `constants.OPERATOR_TENANT_ID` (tests patch it).
OPERATOR_TENANT_ID = "nahoana"


class BrandingFont:
    """Fonts a tenant's console may use. The console owns the CSS for each; nobody supplies a font name or URL.
    The list beyond `system` and `inter` is the console team's to name (docs/ADMIN_CONSOLE_BRANDING_CUSTOMIZATION_REQUEST.md)."""
    SYSTEM = "system"
    INTER = "inter"
    ALL = (SYSTEM, INTER)


class PublicBrandingMode:
    """What `GET /api/tenants/public/<slug>` (before sign-in) may show of a tenant's branding."""
    GENERIC = "generic"   # nothing: the console shows its own default theme
    FULL = "full"         # the tenant's whole branding
    ALL = (GENERIC, FULL)
