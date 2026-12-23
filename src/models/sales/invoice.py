from datetime import datetime
from decimal import Decimal
from src.utils import utils
from src.core.base_model import BaseModel
from src.core.model_helpers.model_fields import to_str, typed_list
from src.models.constants import InvoiceStatus

class InvoiceLineDiscount:
    """The discount applied to one invoice line (OrderLogic.apply_line_discount)."""

    def __init__(self, discount_id=None, name="", scope="", type="", amount=None):
        self.discount_id = discount_id
        self.name = name or ""
        self.scope = scope or ""
        self.type = type or ""
        self.amount = amount

    def to_dict(self):
        return {
            "discount_id": self.discount_id,
            "name": self.name,
            "scope": self.scope,
            "type": self.type,
            "amount": to_str(self.amount),
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            discount_id=data.get("discount_id"),
            name=data.get("name", ""),
            scope=data.get("scope", ""),
            type=data.get("type", ""),
            amount=data.get("amount"),
        )


class InvoiceTax:
    """One named tax and the amount charged: {"name": "GST", "rate": "0.05", "amount": "4.00"}."""

    def __init__(self, name="", rate=None, amount=None):
        self.name = name or ""
        self.rate = rate
        self.amount = amount

    def to_dict(self):
        return {"name": self.name, "rate": to_str(self.rate), "amount": to_str(self.amount)}

    @classmethod
    def from_dict(cls, data):
        return cls(name=data.get("name", ""), rate=data.get("rate"), amount=data.get("amount"))


class InvoiceItemCustomization:
    """A customization group as printed on an invoice line: name plus "Choice A ×1, Choice B ×2"."""

    def __init__(self, group_name="", summary=""):
        self.group_name = group_name or ""
        self.summary = summary or ""

    def to_dict(self):
        return {"group_name": self.group_name, "summary": self.summary}

    @classmethod
    def from_dict(cls, data):
        return cls(group_name=data.get("group_name", ""), summary=data.get("summary", ""))


class InvoiceItem:
    """One line of an invoice, frozen from the order summary when the invoice is created or resynced."""

    def __init__(
        self,
        item_id=None,
        name=None,
        option_id=None,
        option_name=None,
        quantity=None,
        unit_price=None,
        subtotal=None,
        discounts=None,
        discounted_subtotal=None,
        tax=None,
        customizations=None,
        taxes=None,
    ):
        self.item_id = item_id
        self.name = name
        self.option_id = option_id
        self.option_name = option_name
        self.quantity = quantity
        self.unit_price = unit_price
        self.subtotal = subtotal
        self.discounts = typed_list(InvoiceLineDiscount, discounts)
        self.discounted_subtotal = discounted_subtotal
        self.tax = tax
        self.taxes = typed_list(InvoiceTax, taxes)
        self.customizations = typed_list(InvoiceItemCustomization, customizations)

    @property
    def total(self):
        try:
            return str(Decimal(str(self.discounted_subtotal or "0")) + Decimal(str(self.tax or "0")))
        except Exception:
            return None

    def to_dict(self):
        return {
            "item_id": self.item_id,
            "name": self.name,
            "option_id": self.option_id,
            "option_name": self.option_name,
            "quantity": to_str(self.quantity),
            "unit_price": to_str(self.unit_price),
            "subtotal": to_str(self.subtotal),
            "discounts": [d.to_dict() for d in self.discounts],
            "discounted_subtotal": to_str(self.discounted_subtotal),
            "tax": to_str(self.tax),
            "taxes": [t.to_dict() for t in self.taxes],
            "total": self.total,
            "customizations": [c.to_dict() for c in self.customizations],
        }

    @classmethod
    def from_dict(cls, data):
        """From a stored invoice line or an itemized summary line (extra keys such
        as category_id / is_taxable / total are ignored; total is derived)."""
        return cls(
            item_id=data.get("item_id"),
            name=data.get("name"),
            option_id=data.get("option_id"),
            option_name=data.get("option_name"),
            quantity=data.get("quantity"),
            unit_price=data.get("unit_price"),
            subtotal=data.get("subtotal"),
            discounts=data.get("discounts") or [],
            discounted_subtotal=data.get("discounted_subtotal"),
            tax=data.get("tax"),
            taxes=data.get("taxes") or [],
            customizations=data.get("customizations") or [],
        )


class Invoice(BaseModel):
    base_table_name = "Invoices"
    key_schema = [
        {'AttributeName': 'invoice_id', 'KeyType': 'HASH'},
    ]
    attribute_definitions = [
        {'AttributeName': 'invoice_id', 'AttributeType': 'S'},
        {'AttributeName': 'order_id', 'AttributeType': 'S'},
        {'AttributeName': 'status', 'AttributeType': 'S'},
        {'AttributeName': 'invoice_number', 'AttributeType': 'S'},
        {'AttributeName': 'refund_payment_id', 'AttributeType': 'S'},
        {'AttributeName': 'client_id', 'AttributeType': 'S'},
    ]
    global_secondary_indexes = [
        {
            'IndexName': 'OrderIdIndex',
            'KeySchema': [
                {'AttributeName': 'order_id', 'KeyType': 'HASH'},
                {'AttributeName': 'status', 'KeyType': 'RANGE'}
            ],
            'Projection': {
                'ProjectionType': 'ALL'
            },
            'ProvisionedThroughput': {
                'ReadCapacityUnits': 1,
                'WriteCapacityUnits': 1
            }
        },
        {
            'IndexName': 'StatusIndex',
            'KeySchema': [{'AttributeName': 'status', 'KeyType': 'HASH'}],
            'Projection': {'ProjectionType': 'ALL'},
            'ProvisionedThroughput': {
                'ReadCapacityUnits': 1,
                'WriteCapacityUnits': 1
            }
        },
        {
            'IndexName': 'InvoiceNumberIndex',
            'KeySchema': [{'AttributeName': 'invoice_number', 'KeyType': 'HASH'}],
            'Projection': {'ProjectionType': 'ALL'},
            'ProvisionedThroughput': {
                'ReadCapacityUnits': 1,
                'WriteCapacityUnits': 1
            }
        },
        {
            # The invoices of one client (client merge and preview). Run scripts/add_gsi.py once per environment.
            'IndexName': 'ClientIdIndex',
            'KeySchema': [{'AttributeName': 'client_id', 'KeyType': 'HASH'}],
            'Projection': {'ProjectionType': 'ALL'},
            'ProvisionedThroughput': {
                'ReadCapacityUnits': 1,
                'WriteCapacityUnits': 1
            }
        },
        {
            'IndexName': 'RefundPaymentIdIndex',
            'KeySchema': [{'AttributeName': 'refund_payment_id', 'KeyType': 'HASH'}],
            'Projection': {'ProjectionType': 'ALL'},
            'ProvisionedThroughput': {
                'ReadCapacityUnits': 1,
                'WriteCapacityUnits': 1
            }
        }
    ]
    provisioned_throughput = None

    def __init__(
        self,
        order_id,
        discounts,
        pre_discount_total,
        discount_total,
        tax,
        total,
        client_id=None,
        status=InvoiceStatus.DRAFT,
        invoice_number=None,
        invoice_id=None,
        created_at=None,
        updated_at=None,
        items=None,
        payments=None,
        discounted_subtotal=None,
        taxable_subtotal=None,
        non_taxable_subtotal=None,
        total_before_charge=None,
        charge_type=None,
        charge_amount=None,
        credit_entry_id=None,
        active_pay_link_exp=None,
        taxes=None,
        currency=None,
    ):
        # Owning tenant: always the request's tenant, never a payload value.
        # Set once; see BaseModel.current_tenant_id() / __setattr__.
        self.tenant_id = self.current_tenant_id()
        self.invoice_id = invoice_id or self.generate_object_id()
        self.invoice_number = (
            invoice_number
            or self.generate_unique_number("InvoiceNumberIndex", "invoice_number")
        )
        self.order_id = order_id
        self.client_id = client_id
        self.items = typed_list(InvoiceItem, items)
        self.payments = payments
        # Invoice-level discounts (same shape as a line's); generate_invoice_data writes [].
        self.discounts = typed_list(InvoiceLineDiscount, discounts)
        self.credit_entry_id = credit_entry_id or None
        self.pre_discount_total = pre_discount_total
        self.discounted_subtotal = discounted_subtotal
        self.discount_total = discount_total
        self.taxable_subtotal = taxable_subtotal
        self.non_taxable_subtotal = non_taxable_subtotal
        self.tax = tax
        self.taxes = typed_list(InvoiceTax, taxes)  # per-tax totals; `tax` is their sum
        self.currency = currency or None            # ISO 4217, frozen when the invoice is made; None on older invoices
        self.total_before_charge = total_before_charge
        self.charge_type = charge_type
        self.charge_amount = charge_amount
        self.total = total
        self.status = status
        self.active_pay_link_exp = active_pay_link_exp
        self.created_at = created_at or datetime.now()
        self.updated_at = updated_at or datetime.now()

    def to_dict(self):
        from src.dao.sales.payment_dao import PaymentDAO
        from src.models.constants import PaymentStatus, PaymentStage

        # Compute balance_due and charge_amount from linked payments.
        # charge_amount intentionally counts payments even after they move to
        # Refunded status — processing fees are never refunded (store policy),
        # so a payment's fee stays counted after its principal is reversed.
        # Only the refund ledger record itself (payment_stage == Refund) is excluded.
        balance_due = Decimal(str(self.total or 0))
        charge_amount = Decimal("0.00")
        payment_list = []
        try:
            payments = PaymentDAO.list_page_by_gsi(
                index_name="InvoiceIdIndex",
                key_name="invoice_id",
                key_value=self.invoice_id,
                limit=100,
                cursor=None
            )
            if payments:
                payment_list = payments[0] if isinstance(payments, tuple) else payments
                for payment in payment_list:
                    if payment.payment_stage == PaymentStage.REFUND:
                        continue
                    if payment.status == PaymentStatus.COMPLETED:
                        balance_due -= Decimal(str(payment.total or 0))
                    if payment.status in (PaymentStatus.COMPLETED, PaymentStatus.REFUNDED):
                        charge_amount += Decimal(str(payment.charge_amount or 0))
        except Exception:
            pass

        balance_due = max(balance_due, Decimal(0))

        return {
            "invoice_id": self.invoice_id,
            "tenant_id": self.tenant_id,
            "invoice_number": self.invoice_number,
            "order_id": self.order_id,
            "client_id": self.client_id,
            "status": self.status,
            "items": [
                item.to_dict() if hasattr(item, "to_dict") else item
                for item in self.items
            ],
            "payments": [
                p.to_dict() if hasattr(p, "to_dict") else p
                for p in payment_list
            ],
            "discounts": [d.to_dict() for d in self.discounts],
            "pre_discount_total": to_str(self.pre_discount_total),
            "discounted_subtotal": to_str(self.discounted_subtotal),
            "discount_total": to_str(self.discount_total),
            "taxable_subtotal": to_str(self.taxable_subtotal),
            "non_taxable_subtotal": to_str(self.non_taxable_subtotal),
            "tax": to_str(self.tax),
            "taxes": [t.to_dict() for t in self.taxes],
            "currency": self.currency,
            "total_before_charge": to_str(self.total_before_charge),
            "charge_type": self.charge_type,
            "charge_amount": to_str(charge_amount),
            "total": to_str(self.total),
            "balance_due": to_str(balance_due),
            "credit_entry_id": self.credit_entry_id,
            "active_pay_link_exp": self.active_pay_link_exp,
            "created_at": utils.dt_to_iso(self.created_at) if self.created_at else None,
            "updated_at": utils.dt_to_iso(self.updated_at) if self.updated_at else None,
        }
        
    @classmethod
    def from_dict(cls, data):
        created_at = datetime.fromisoformat(data["created_at"]) if data.get("created_at") else datetime.now()
        updated_at = datetime.fromisoformat(data["updated_at"]) if data.get("updated_at") else datetime.now()
        items = [InvoiceItem.from_dict(item) for item in data.get("items", [])]
        return cls(
            invoice_id=data.get("invoice_id"),
            invoice_number=data.get("invoice_number"),
            order_id=data.get("order_id"),
            client_id=data.get("client_id"),
            status=data.get("status", InvoiceStatus.DRAFT),
            items=items,
            payments=data.get("payments", []),
            discounts=data.get("discounts", []),
            pre_discount_total=data.get("pre_discount_total"),
            discounted_subtotal=data.get("discounted_subtotal"),
            discount_total=data.get("discount_total"),
            taxable_subtotal=data.get("taxable_subtotal"),
            non_taxable_subtotal=data.get("non_taxable_subtotal"),
            tax=data.get("tax"),
            taxes=data.get("taxes") or [],
            currency=data.get("currency"),
            total_before_charge=data.get("total_before_charge"),
            charge_type=data.get("charge_type"),
            charge_amount=data.get("charge_amount"),
            total=data.get("total"),
            credit_entry_id=data.get("credit_entry_id"),
            active_pay_link_exp=data.get("active_pay_link_exp"),
            created_at=created_at,
            updated_at=updated_at,
        )
