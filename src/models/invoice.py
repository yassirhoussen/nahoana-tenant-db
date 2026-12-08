from datetime import datetime
from decimal import Decimal
from src.dao.discount_dao import DiscountDAO
from src.dao.item_dao import ItemDAO
from src.dao.order_dao import OrderDAO
from src.models.payment import PaymentStatus
from src.utils import utils
from src.models.base_model import BaseModel
from src.business_logic.order_logic import OrderLogic
from src.models.constants import InvoiceStatus

# class InvoiceItem:
#     def __init__(self, item_id, name, quantity, unit_price, discount_id=None):
#         """ Initialize an invoice item with item_id, quantity, price, and optional discount_id.
#         """
#         self.validate()
#         self.item_id = item_id
#         self.name = name  # Will be fetched from ItemDAO if needed
#         self.quantity = quantity
#         self.unit_price = unit_price
#         self.discount_id = None  # Optional, can be set later if needed
#         self.discounts = None # Will be fetched from DiscountDAO if needed
#         self.subtotal = Decimal(unit_price) * Decimal(quantity)
#         self.discounted_subtotal = None  # Initially same as price, can be adjusted later
#         self.total_price = None  # Total price for this item, calculated as quantity * discounted price
#         self.apply_discount(discount_id)
#         self.calculate_total()

#     def calculate_total(self):
#         """ Calculate the total price for this item based on quantity and discounted price.
#         """
#         if self.discouted_price is None:
#             self.discouted_price = self.unit_price
#         self.total_price =  self.discouted_price * self.quantity
#         return self.total_price


    # def apply_discount(self, discount):
    #     """
    #     Apply a discount to the item price.
    #     """
    #     if discount is not None and isinstance(discount, (int, float)):
    #         discount = Decimal(discount)
    #     else:
    #         self.discount = DiscountDAO.get({"discount_id": discount})
    #     if self.discount:
    #         match self.discount.type:
    #             case "percent":
    #                 self.discouted_unit_price = self.unit_price * (1 - Decimal(self.discount.discount_value) / 100)
    #             case "price":
    #                 self.discouted_unit_price = self.unit_price - Decimal(self.discount.discount_value)
            
    #     else:
    #         self.discouted_price = self.price
    #     return self.discouted_price
    
    # def validate(self):
    #     """
    #     Validate the item data.
    #     """
    #     if not self.item_id or not isinstance(self.quantity, int) or self.quantity <= 0:
    #         raise ValueError("Invalid item data: item_id must be set and quantity must be a positive integer.")
    #     if self.price is None or self.price < 0:
    #         raise ValueError("Invalid item price: must be a non-negative decimal.")
    
    # def to_dict(self):
    #     return {
    #         "item_id": self.item_id,
    #         "quantity": self.quantity,
    #         "unit_price": Decimal(self.unit_price)
    #         d,
    #         "discount_id": self.discount_id,
    #         "discounted_price": Decimal(self.discouted_price)
        # }

class InvoiceItem:

    def __init__(self, item_dict):
        self.item_id = item_dict.get("item_id")
        self.name = item_dict.get("name")
        self.option_id= item_dict.get("option_id")
        self.option_name= item_dict.get("option_name")
        self.quantity = item_dict.get("quantity")
        self.unit_price = item_dict.get("unit_price")
        self.subtotal = item_dict.get("subtotal")
        self.discounts = item_dict.get("discounts", [])
        self.discounted_subtotal = item_dict.get("discounted_subtotal")
        self.tax = item_dict.get("tax")
        self.customizations = item_dict.get("customizations", [])

    def to_dict(self):
        def _str(v):
            return str(v) if v is not None else None

        try:
            total = str(Decimal(str(self.discounted_subtotal or "0")) + Decimal(str(self.tax or "0")))
        except Exception:
            total = None

        return {
            "item_id": self.item_id,
            "name": self.name,
            "option_id": self.option_id,
            "option_name": self.option_name,
            "quantity": _str(self.quantity),
            "unit_price": _str(self.unit_price),
            "subtotal": _str(self.subtotal),
            "discounts": self.discounts,
            "discounted_subtotal": _str(self.discounted_subtotal),
            "tax": _str(self.tax),
            "total": total,
            "customizations": self.customizations if self.customizations else [],
        }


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
        {'AttributeName': 'refund_payment_id', 'AttributeType': 'S'}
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
        self.items = [InvoiceItem(item) if isinstance(item, dict) else item for item in (items or [])]
        self.payments = payments
        self.discounts = discounts
        self.credit_entry_id = credit_entry_id or None
        self.pre_discount_total = pre_discount_total
        self.discounted_subtotal = discounted_subtotal
        self.discount_total = discount_total
        self.taxable_subtotal = taxable_subtotal
        self.non_taxable_subtotal = non_taxable_subtotal
        self.tax = tax
        self.total_before_charge = total_before_charge
        self.charge_type = charge_type
        self.charge_amount = charge_amount
        self.total = total
        self.status = status
        self.active_pay_link_exp = active_pay_link_exp
        self.created_at = created_at or datetime.now()
        self.updated_at = updated_at or datetime.now()
        # self.refund_date = refund_date
        # self.refund_amount = refund_amount
        # self.refund_payment_id = refund_payment_id
        

    # def add_invoice_item(self):
    #     if not self.invoiceLineItems:
    #         self.invoiceLineItems = []
    #     if self.order_id:
    #         order = OrderDAO.get({"order_id": self.order_id})
    #         if order:
    #             items = [ItemDAO.get({"item_id": oi.item_id}) for oi in order.orderItems if ItemDAO.get({"item_id": oi.item_id})]
    #             discounts = [DiscountDAO.get({"discount_id": discount_id}) for discount_id in order.discount_ids if DiscountDAO.get({"discount_id": discount_id})]
    #             for item in items:
    #                 invoice_item = InvoiceItem(item, discounts)
    #                 self.invoiceLineItems.append(invoice_item.to_dict())
    #     else:
    #         raise ValueError("Order ID is required to add invoice items.")
    
    # def refund(self, payment):
    #     """
    #     Process a refund for the invoice.
    #     """
    #     if payment.status != PaymentStatus.REFUNDED:
    #         raise ValueError("Payment must be in REFUNDED status to process a refund.")
    #     self.status = InvoiceStatus.REFUNDED
    #     self.refund_date = datetime.now()
    #     self.refund_amount = payment.amount
    #     self.refund_payment_id = payment.payment_id  # Store the original payment ID for reference    
        
    def to_dict(self):
        from src.dao.payment_dao import PaymentDAO
        from src.models.constants import PaymentStatus, PaymentStage

        def _str(v):
            return str(v) if v is not None else None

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
            "discounts": self.discounts,
            "pre_discount_total": _str(self.pre_discount_total),
            "discounted_subtotal": _str(self.discounted_subtotal),
            "discount_total": _str(self.discount_total),
            "taxable_subtotal": _str(self.taxable_subtotal),
            "non_taxable_subtotal": _str(self.non_taxable_subtotal),
            "tax": _str(self.tax),
            "total_before_charge": _str(self.total_before_charge),
            "charge_type": self.charge_type,
            "charge_amount": _str(charge_amount),
            "total": _str(self.total),
            "balance_due": _str(balance_due),
            "credit_entry_id": self.credit_entry_id,
            "active_pay_link_exp": self.active_pay_link_exp,
            "created_at": utils.dt_to_iso(self.created_at) if self.created_at else None,
            "updated_at": utils.dt_to_iso(self.updated_at) if self.updated_at else None,
        }
        
    @classmethod
    def from_dict(cls, data):
        created_at = datetime.fromisoformat(data["created_at"]) if data.get("created_at") else datetime.now()
        updated_at = datetime.fromisoformat(data["updated_at"]) if data.get("updated_at") else datetime.now()
        items = [InvoiceItem(item) for item in data.get("items", [])]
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
            total_before_charge=data.get("total_before_charge"),
            charge_type=data.get("charge_type"),
            charge_amount=data.get("charge_amount"),
            total=data.get("total"),
            credit_entry_id=data.get("credit_entry_id"),
            active_pay_link_exp=data.get("active_pay_link_exp"),
            created_at=created_at,
            updated_at=updated_at,
        )
        # if data.get("created_at"):
        #     created_at = datetime.fromisoformat(data["created_at"])
        # else:
        #     created_at = None
        # if data.get("updated_at"):
        #     updated_at = datetime.fromisoformat(data["updated_at"])
        # else:  
        #     updated_at = None
        # invoiceLineItems = []
        # if data.get("invoiceLineItems"):
        #     invoiceLineItems = [InvoiceItem.from_dict(item) for item in data["invoiceLineItems"]]
        # elif data.get("items"):
        #     for item in data.get("items"):
        #         # Ensure item is a dict and pass discounts as a list
        #         invoice_item = InvoiceItem(item, data.get('discounts', []))
        #         invoice_item.
        #         invoiceLineItems.append(invoice_item.to_dict())
        # return cls(
        #     order_id=data.get("order_id"),
        #     discounts=data.get("discounts", []),
        #     pre_discount_total=data.get("pre_discount_total"),
        #     discount_total=data.get("discount_total"),
        #     tax=data.get("tax"),
        #     total=data.get("total"),
        #     status=data.get("status", InvoiceStatus.DRAFT),
        #     invoiceLineItems=invoiceLineItems,
        #     invoice_number=data.get("invoice_number"),
        #     invoice_id=data.get("invoice_id", cls.generate_object_id()),
        #     created_at=created_at,
        #     updated_at=updated_at
        # )
        