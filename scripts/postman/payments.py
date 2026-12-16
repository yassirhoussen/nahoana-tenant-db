"""Postman collection for /api/payments (docs/new/CLIENT_INVOICE_PAYMENT_HANDLERS.md)."""
from scripts.postman.builder import DATE_VARS, collection, common_folders, folder, req

PAY = {"payment_type": "Cash", "payment_source": "Cash"}


def build():
    c = common_folders()
    return collection(
        "nahoana-tenant-db: payments (BaseHandler)",
        "Payments are written through endpoints, read through the standard list / get. The order endpoints are not "
        "ported yet, so set the collection variables before running: order_id (a Draft order that allows partial "
        "payment, with priced lines), order_token (its access token) and refund_order_id (a Confirmed order, no "
        "partial payment, priced lines). The offline runner seeds them (docs/HOWTO/HOWTO_POSTMAN.md section 6). "
        "Money moves orders: the refunds at the end cancel both orders, so use fresh ones for each run.",
        {"order_id": "", "order_token": "", "refund_order_id": "", "invoice_id": "", "refund_invoice_id": "", "payment_id": "",
         "refund_payment_id": "", "gateway_payment_id": "", "txn": "", "client_id": "", "cursor": "", "access_token": "", "today": "",
         "start_dt": "", "end_dt": "", "past_start_dt": "", "past_end_dt": "", "in_6_months": "", "in_10_days": ""},
        c["health"],
        folder(
            "1. Setup: an invoice for each order",
            req("Invoice for order_id (saves invoice_id, client_id)", "POST", "/api/invoices/create", expect=200,
                save={"invoice_id": "data.invoice_id", "client_id": "data.client_id"}, body={"order_id": "{{order_id}}"}),
            req("Invoice for refund_order_id", "POST", "/api/invoices/create", expect=200,
                save={"refund_invoice_id": "data.invoice_id"}, body={"order_id": "{{refund_order_id}}"}),
        ),
        folder(
            "2. Record a payment (POST /create)",
            req("Partial Cash payment of 20 (201; stage Partial; order -> Deposit Received)", "POST", "/api/payments/create", expect=201, save={"payment_id": "data.payment_id"},
                body={"order_id": "{{order_id}}", "invoice_id": "{{invoice_id}}", "amount": 20, **PAY, "notes": "deposit"},
                desc="The stage, the invoice status and the order status are worked out for you (never sent). The amount is `amount` or `total`."),
            req("Gateway payment with the order token (storefront key; 201)", "POST", "/api/payments/create", key="ecom_key", headers={"X-Order-Token": "{{order_token}}"}, expect=201,
                save={"gateway_payment_id": "data.payment_id", "txn": "data.transaction_number"},
                body={"order_id": "{{order_id}}", "invoice_id": "{{invoice_id}}", "amount": 5, "payment_type": "Credit Card", "payment_source": "Helcim",
                      "payment_method": "Online", "transaction_number": "PM-{{$timestamp}}", "charge_type": "Credit Card", "charge_amount": 0.15}),
            req("Same transaction number again (409 duplicate_transaction)", "POST", "/api/payments/create", expect=409,
                body={"order_id": "{{order_id}}", "invoice_id": "{{invoice_id}}", "amount": 5, "payment_type": "Credit Card", "payment_source": "Helcim", "transaction_number": "{{txn}}"}),
            req("Without the order token (storefront key: 403)", "POST", "/api/payments/create", key="ecom_key", expect=403,
                body={"order_id": "{{order_id}}", "invoice_id": "{{invoice_id}}", "amount": 5, "payment_source": "Helcim"}),
            req("Missing fields (400 VALIDATION_FAILED)", "POST", "/api/payments/create", expect=400, body={}),
            req("Amount must be positive (400)", "POST", "/api/payments/create", expect=400, body={"order_id": "{{order_id}}", "invoice_id": "{{invoice_id}}", "amount": 0}),
            req("Unknown field (400)", "POST", "/api/payments/create", expect=400, body={"order_id": "{{order_id}}", "invoice_id": "{{invoice_id}}", "amount": 1, "oops": 1}),
            req("Invalid payment_source (400)", "POST", "/api/payments/create", expect=400, body={"order_id": "{{order_id}}", "invoice_id": "{{invoice_id}}", "amount": 1, "payment_source": "Bitcoin"}),
            req("An invoice of another order (400)", "POST", "/api/payments/create", expect=400, body={"order_id": "{{order_id}}", "invoice_id": "{{refund_invoice_id}}", "amount": 1, **PAY}),
            req("Unknown invoice (404)", "POST", "/api/payments/create", expect=404, body={"order_id": "{{order_id}}", "invoice_id": "invoices_missing", "amount": 1}),
            req("Short payment on an order without partial payments (400)", "POST", "/api/payments/create", expect=400,
                body={"order_id": "{{refund_order_id}}", "invoice_id": "{{refund_invoice_id}}", "amount": 1, **PAY}),
        ),
        folder(
            "3. Read (GET /<field>/<value>, list, order)",
            req("Get by id", "GET", "/api/payments/id/{{payment_id}}", expect=200),
            req("Find by invoice", "GET", "/api/payments/invoice_id/{{invoice_id}}", expect=200),
            req("Find by invoice (legacy URL, kept)", "GET", "/api/payments/invoice/{{invoice_id}}", expect=200),
            req("Find by transaction number", "GET", "/api/payments/transaction_number/{{txn}}", expect=200),
            req("Find by status", "GET", "/api/payments/status/Completed", expect=200),
            req("Find by status: invalid (400)", "GET", "/api/payments/status/Weird", expect=400),
            req("List", "GET", "/api/payments/list", expect=200),
            req("List: filter order, source, sort, page", "GET", "/api/payments/list", expect=200,
                query={"order_id": "{{order_id}}", "payment_source": "Cash", "sort": "created_at", "order": "desc", "limit": 1}, save={"cursor": "pagination.next_cursor"}),
            req("List: next page", "GET", "/api/payments/list", expect=200, query={"limit": 1, "cursor": "{{cursor}}"}),
            req("List: unknown filter (400)", "GET", "/api/payments/list", expect=400, query={"nope": 1}),
            req("Get: not found (404)", "GET", "/api/payments/id/payments_missing", expect=404),
            req("An order's payments (admin key)", "GET", "/api/payments/order/{{order_id}}", expect=200),
            req("An order's payments (storefront key + order token)", "GET", "/api/payments/order/{{order_id}}", key="ecom_key", headers={"X-Order-Token": "{{order_token}}"}, expect=200),
            req("An order's payments without the token (403)", "GET", "/api/payments/order/{{order_id}}", key="ecom_key", expect=403),
            req("Unknown order (404)", "GET", "/api/payments/order/orders_missing", expect=404),
        ),
        folder(
            "4. Cancel / fail (a Pending payment only)",
            req("Cancel a Completed payment (409: it already moved the invoice and the order)", "PUT", "/api/payments/cancel/{{payment_id}}", expect=409),
            req("Mark a Completed payment failed (409)", "PUT", "/api/payments/failed/{{payment_id}}", expect=409),
            req("Cancel: not found (404)", "PUT", "/api/payments/cancel/payments_missing", expect=404),
            req("Fail: not found (404)", "PUT", "/api/payments/failed/payments_missing", expect=404),
        ),
        folder(
            "5. Store credit (feature store_credit)",
            req("Redeem (201 with credit; 400 without credit or amount; 403 when the feature is off)", "POST", "/api/payments/redeem-credit", expect=[201, 400, 403],
                body={"invoice_id": "{{invoice_id}}", "order_id": "{{order_id}}", "client_id": "{{client_id}}", "amount": 5},
                desc="Issue credit first with POST /api/clients/<id>/credit. Writes an Internal payment and a negative ledger entry together."),
            req("Redeem: missing fields (400, or 403 when off)", "POST", "/api/payments/redeem-credit", expect=[400, 403], body={"amount": 1}),
        ),
        folder(
            "6. Refunds (these cancel the order)",
            req("Full payment on refund_order_id (saves refund_payment_id)", "POST", "/api/payments/create", expect=201, save={"refund_payment_id": "data.payment_id"},
                body={"order_id": "{{refund_order_id}}", "invoice_id": "{{refund_invoice_id}}", "amount": 100000, **PAY},
                desc="More than the balance simply settles it: the invoice becomes Paid and the order Payment Received."),
            req("Refund (any source): 201, order Canceled, invoice Refunded", "DELETE", "/api/payments/refund/{{refund_payment_id}}", expect=201, body={"reason": "customer return"},
                desc="The answer's payment_source tells you where to reverse the money (Helcim, Square, cash...). The card charge is kept."),
            req("Refund the same payment again (400)", "DELETE", "/api/payments/refund/{{refund_payment_id}}", expect=400),
            req("Manual refund: payment_source required (400)", "POST", "/api/payments/refund/manual/{{payment_id}}", expect=400, body={}),
            req("Manual refund: a gateway source is refused (400)", "POST", "/api/payments/refund/manual/{{payment_id}}", expect=400, body={"payment_source": "Helcim"}),
            req("Manual refund of the Cash deposit (200: no gateway call)", "POST", "/api/payments/refund/manual/{{payment_id}}", expect=200,
                body={"payment_source": "Cash", "reason": "order error", "manual_ref": "cash-001"}),
            req("Manual refund: unknown payment (404)", "POST", "/api/payments/refund/manual/payments_missing", expect=404, body={"payment_source": "Cash"}),
            req("Refund: unknown payment (404)", "DELETE", "/api/payments/refund/payments_missing", expect=404),
        ),
        folder(
            "6b. Payments flagged for review (a charge that broke the tenant's amount rule; docs/PAYMENT_INTENT_MINIMUM_DEPOSIT_PROPOSAL.md)",
            req("List the flagged payments (200)", "GET", "/api/payments/review", expect=200),
            req("Resolve needs a note (400)", "POST", "/api/payments/review/{{payment_id}}/resolve", expect=400, body={}),
            req("Resolve a payment that is not flagged (409)", "POST", "/api/payments/review/{{payment_id}}/resolve", expect=409, body={"note": "checked"}),
            req("Resolve: unknown payment (404)", "POST", "/api/payments/review/payments_missing/resolve", expect=404, body={"note": "x"}),
            req("List with the storefront key (403)", "GET", "/api/payments/review", key="ecom_key", expect=403),
        ),
        folder(
            "7. Storefront key: refused",
            req("List with the storefront key (403)", "GET", "/api/payments/list", key="ecom_key", expect=403),
            req("Refund with the storefront key (403)", "DELETE", "/api/payments/refund/{{payment_id}}", key="ecom_key", expect=403),
            req("Redeem credit with the storefront key (403)", "POST", "/api/payments/redeem-credit", key="ecom_key", expect=403, body={}),
        ),
        folder(
            "8. Staff session",
            c["login"],
            req("List with a staff session (MANAGER)", "GET", "/api/payments/list", key="console_key", bearer=True, expect=200),
        ),
        folder(
            "9. Tenant isolation (the OTHER tenant's key)",
            req("Get alpha's payment (404)", "GET", "/api/payments/id/{{payment_id}}", key="other_admin_key", expect=404),
            req("Refund alpha's payment (404)", "DELETE", "/api/payments/refund/{{payment_id}}", key="other_admin_key", expect=404),
        ),
        prerequest=DATE_VARS,
    )
