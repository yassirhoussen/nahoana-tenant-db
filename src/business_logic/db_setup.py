import logging

from botocore.exceptions import ClientError

from src.services.dynamodb_service import get_dynamodb

logger = logging.getLogger(__name__)


def _ensure_table(model_cls) -> dict:
    """
    Create the DynamoDB table for model_cls if it does not exist.
    If the table already exists and contains at least one item, skip it.
    Returns a status dict: {"table": str, "status": "created"|"skipped", "reason": str}
    """
    table_name = model_cls.get_table_name()
    try:
        table = get_dynamodb().Table(table_name)
        table.load()
        resp = table.scan(Limit=1, Select="COUNT")
        if resp.get("Count", 0) > 0:
            return {
                "table": table_name,
                "status": "skipped",
                "reason": "table exists and has data",
            }
        return {
            "table": table_name,
            "status": "skipped",
            "reason": "table exists (empty)",
        }
    except ClientError as e:
        if e.response["Error"]["Code"] != "ResourceNotFoundException":
            raise

    model_cls.create_table()
    logger.info(f"db_setup: created table {table_name}")
    return {"table": table_name, "status": "created"}


def _ensure_tables(tables) -> dict:
    results = []
    errors = []
    for model_cls in tables:
        try:
            results.append(_ensure_table(model_cls))
        except Exception as e:
            try:
                name = model_cls.get_table_name()
            except Exception:
                name = model_cls.base_table_name
            logger.error(f"db_setup: error on {name}: {e}")
            errors.append({"table": name, "error": str(e)})
    return {"results": results, "errors": errors}


def setup_platform_tables() -> dict:
    """
    Idempotent bootstrap for the platform tables (Tenants, TenantApiKeys, TenantSlugs,
    StaffSessions, AuthAttempts).
    They need no tenant context and must exist before any tenant can
    authenticate.
    """
    from src.models.tenant import Tenant
    from src.models.tenant_api_key import TenantApiKey
    from src.models.tenant_slug import TenantSlug
    from src.models.staff_session import StaffSession
    from src.models.auth_attempt import AuthAttempt
    from src.models.audit_event import PlatformAuditEvent

    return _ensure_tables([Tenant, TenantApiKey, TenantSlug, StaffSession, AuthAttempt, PlatformAuditEvent])


def tenant_tables() -> list:
    """The shared tenant tables: one per model per environment, every
    tenant's records keyed by tenant_id (Phase 3 record 3.8)."""
    from src.models.category import Category
    from src.models.item import Item
    from src.models.discount import Discount
    from src.models.client import Client
    from src.models.order import Order
    from src.models.payment import Payment
    from src.models.invoice import Invoice
    from src.models.market import Market
    from src.models.user import User
    from src.models.inquiry import Inquiry
    from src.models.client_credit import ClientCreditEntry
    from src.models.pay_link_consumption import PayLinkConsumption
    from src.models.payment_claim import PaymentClaim
    from src.models.user_claim import UserClaim
    from src.models.audit_event import AuditEvent
    from src.models.customization_group import CustomizationGroup
    from src.models.stock_movement import StockMovement
    from src.models.stock_count import StockCount
    from src.models.waitlist_entry import WaitlistEntry

    return [
        Category,
        Item,
        Discount,
        Client,
        Order,
        Payment,
        Invoice,
        Market,
        User,
        Inquiry,
        ClientCreditEntry,
        PayLinkConsumption,
        PaymentClaim,
        UserClaim,
        AuditEvent,
        CustomizationGroup,
        StockMovement,
        StockCount,
        WaitlistEntry,
    ]


def setup_all_tables() -> dict:
    """
    Idempotent bootstrap of every table of this environment: the platform
    tables and the shared tenant tables. Run once per environment (a platform
    operation); adding a tenant creates no tables. Needs no tenant context.
    Each table is processed independently — a failure on one does not abort
    the rest. Returns {"results": [...], "errors": [...]}.
    """
    platform = setup_platform_tables()
    shared = _ensure_tables(tenant_tables())
    return {
        "results": platform["results"] + shared["results"],
        "errors": platform["errors"] + shared["errors"],
    }
