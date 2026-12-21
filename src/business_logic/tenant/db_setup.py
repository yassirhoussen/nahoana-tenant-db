import logging

from botocore.exceptions import ClientError

from src.services.dynamodb_service import get_dynamodb
from src.core.base_logic import BaseLogic

logger = logging.getLogger(__name__)


class DbSetup(BaseLogic):
    """Db setup: see the module docstring."""

    @classmethod
    def _ensure_table(cls, model_cls) -> dict:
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

    @classmethod
    def _ensure_tables(cls, tables) -> dict:
        results = []
        errors = []
        for model_cls in tables:
            try:
                results.append(cls._ensure_table(model_cls))
            except Exception as e:
                try:
                    name = model_cls.get_table_name()
                except Exception:
                    name = model_cls.base_table_name
                logger.error(f"db_setup: error on {name}: {e}")
                errors.append({"table": name, "error": str(e)})
        return {"results": results, "errors": errors}

    @classmethod
    def setup_platform_tables(cls) -> dict:
        """
        Idempotent bootstrap for the platform tables (Tenants, TenantApiKeys, TenantSlugs,
        StaffSessions, AuthAttempts).
        They need no tenant context and must exist before any tenant can
        authenticate.
        """
        from src.models.tenant.tenant import Tenant
        from src.models.tenant.tenant_api_key import TenantApiKey
        from src.models.tenant.tenant_slug import TenantSlug
        from src.models.tenant.staff_session import StaffSession
        from src.models.tenant.auth_attempt import AuthAttempt
        from src.models.tenant.audit_event import PlatformAuditEvent

        return cls._ensure_tables([Tenant, TenantApiKey, TenantSlug, StaffSession, AuthAttempt, PlatformAuditEvent])

    @classmethod
    def tenant_tables(cls) -> list:
        """The shared tenant tables: one per model per environment, every
        tenant's records keyed by tenant_id (Phase 3 record 3.8)."""
        from src.models.catalog.category import Category
        from src.models.catalog.item import Item
        from src.models.catalog.discount import Discount
        from src.models.customer.client import Client
        from src.models.sales.order import Order
        from src.models.sales.payment import Payment
        from src.models.sales.invoice import Invoice
        from src.models.catalog.market import Market
        from src.models.tenant.user import User
        from src.models.customer.inquiry import Inquiry
        from src.models.customer.client_credit import ClientCreditEntry
        from src.models.sales.pay_link_consumption import PayLinkConsumption
        from src.models.sales.payment_claim import PaymentClaim
        from src.models.tenant.user_claim import UserClaim
        from src.models.tenant.audit_event import AuditEvent
        from src.models.catalog.customization_group import CustomizationGroup
        from src.models.inventory.stock_movement import StockMovement
        from src.models.inventory.stock_count import StockCount
        from src.models.customer.waitlist_entry import WaitlistEntry
        from src.models.tenant.tenant_branding import TenantBranding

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
            TenantBranding,
        ]

    @classmethod
    def setup_all_tables(cls) -> dict:
        """
        Idempotent bootstrap of every table of this environment: the platform
        tables and the shared tenant tables. Run once per environment (a platform
        operation); adding a tenant creates no tables. Needs no tenant context.
        Each table is processed independently — a failure on one does not abort
        the rest. Returns {"results": [...], "errors": [...]}.
        """
        platform = cls.setup_platform_tables()
        shared = cls._ensure_tables(cls.tenant_tables())
        return {
            "results": platform["results"] + shared["results"],
            "errors": platform["errors"] + shared["errors"],
        }
