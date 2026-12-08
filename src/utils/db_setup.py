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
    Idempotent bootstrap for the platform tables (Tenants, TenantApiKeys).
    They carry only the environment TABLE_PREFIX and need no tenant context.
    Must exist before any tenant can authenticate.
    """
    from src.models.tenant import Tenant
    from src.models.tenant_api_key import TenantApiKey

    return _ensure_tables([Tenant, TenantApiKey])


def setup_all_tables() -> dict:
    """
    Idempotent bootstrap for all domain tables of the CURRENT TENANT
    (resolved from the tenant context, so it needs one).
    Each table is processed independently — a failure on one does not
    abort the rest.
    Returns {"results": [...], "errors": [...]}
    """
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

    tables = [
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
    ]

    return _ensure_tables(tables)
