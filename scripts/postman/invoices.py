"""Postman collection for /api/invoices (docs/new/CLIENT_INVOICE_PAYMENT_HANDLERS.md)."""
from scripts.postman.builder import DATE_VARS, collection, common_folders, folder, req


def build():
    c = common_folders()
    return collection(
        "nahoana-tenant-db: invoices (BaseHandler)",
        "An invoice is built from an order. The order endpoints are not ported yet, so set the collection variables "
        "order_id (a Draft order with at least one priced line) and order_token (its access token, for the "
        "storefront-key requests) before running: the offline runner seeds them, see docs/HOWTO/HOWTO_POSTMAN.md "
        "section 6. Folder 1 creates the invoice and saves invoice_id / invoice_number for the rest.",
        {"order_id": "", "order_token": "", "invoice_id": "", "second_invoice_id": "", "invoice_number": "", "client_id": "", "etag": "",
         "cursor": "", "access_token": "", "today": "", "start_dt": "", "end_dt": "", "past_start_dt": "", "past_end_dt": "",
         "in_6_months": "", "in_10_days": ""},
        c["health"],
        folder(
            "1. Create from an order",
            req("Preview the invoice an order would produce (nothing saved)", "GET", "/api/invoices/generate/{{order_id}}", expect=200),
            req("Create (saves invoice_id, number, client_id)", "POST", "/api/invoices/create", expect=200,
                save={"invoice_id": "data.invoice_id", "invoice_number": "data.invoice_number", "client_id": "data.client_id"},
                body={"order_id": "{{order_id}}", "charge_type": "Credit Card", "charge_amount": 2.5, "payment_type": "Credit Card"},
                desc="Only order_id is required. A Cash payment_type (any case) carries no charge."),
            req("Create a second one (Cash: no charge; saves second_invoice_id)", "POST", "/api/invoices/create", expect=200,
                save={"second_invoice_id": "data.invoice_id"}, body={"order_id": "{{order_id}}", "payment_type": "cash", "charge_type": "ignored", "charge_amount": 9}),
            req("Create: order_id missing (400)", "POST", "/api/invoices/create", expect=400, body={}),
            req("Create: unknown field (400)", "POST", "/api/invoices/create", expect=400, body={"order_id": "{{order_id}}", "oops": 1}),
            req("Create: unknown order (404)", "POST", "/api/invoices/create", expect=404, body={"order_id": "orders_missing"}),
        ),
        folder(
            "2. Read (GET /<field>/<value>, list)",
            req("Get by id (ETag, balance_due, client_name, payment_schedule)", "GET", "/api/invoices/id/{{invoice_id}}", expect=200, etag=True,
                tests=["pm.test(\"payment_schedule is present (null unless the order allows partial payment and the tenant has the feature)\", function () { pm.expect(pm.response.json().data).to.have.property(\"payment_schedule\"); });"]),
            req("Find by invoice number (unique)", "GET", "/api/invoices/invoice_number/{{invoice_number}}", expect=200),
            req("Find by status", "GET", "/api/invoices/status/Draft", expect=200),
            req("Find by status: invalid (400)", "GET", "/api/invoices/status/Weird", expect=400),
            req("Invoices of an order (VIEWER)", "GET", "/api/invoices/order/{{order_id}}", expect=200),
            req("List", "GET", "/api/invoices/list", expect=200),
            req("List: filter order, status, dates, sort, page", "GET", "/api/invoices/list", expect=200,
                query={"order_id": "{{order_id}}", "status": "Draft", "from": "{{today}}", "to": "{{today}}", "sort": "created_at", "order": "desc", "limit": 1},
                save={"cursor": "pagination.next_cursor"}),
            req("List: next page", "GET", "/api/invoices/list", expect=200, query={"limit": 1, "cursor": "{{cursor}}"}),
            req("List: ?q on the invoice number", "GET", "/api/invoices/list", expect=200, query={"q": "{{invoice_number}}"}),
            req("List: bad date (400)", "GET", "/api/invoices/list", expect=400, query={"from": "yesterday"}),
            req("List: unknown filter (400)", "GET", "/api/invoices/list", expect=400, query={"nope": 1}),
            req("Get: not found (404)", "GET", "/api/invoices/id/invoices_missing", expect=404),
        ),
        folder(
            "3. Update and status",
            req("Update the charge (PUT)", "PUT", "/api/invoices/update/{{invoice_id}}", expect=200, body={"charge_type": "Debit", "charge_amount": "1.25"}),
            req("Update (POST twin)", "POST", "/api/invoices/update/{{invoice_id}}", expect=200, body={"charge_type": "Credit"}),
            req("Update: only the charge can change (400)", "PUT", "/api/invoices/update/{{invoice_id}}", expect=400, body={"total": 1}),
            req("Update: status is not a field (400)", "PUT", "/api/invoices/update/{{invoice_id}}", expect=400, body={"status": "Paid"}),
            req("Update: negative charge (400)", "PUT", "/api/invoices/update/{{invoice_id}}", expect=400, body={"charge_amount": -1}),
            req("Status: Sent (PUT)", "PUT", "/api/invoices/update/{{invoice_id}}/status/Sent", expect=200),
            req("Status: Pending (POST twin)", "POST", "/api/invoices/update/{{invoice_id}}/status/Pending", expect=200),
            req("Status in the body (legacy; deprecated)", "PUT", "/api/invoices/update/status/{{invoice_id}}", expect=200, body={"status": "Overdue"},
                desc="Answers Deprecation and Link headers. Use /update/<id>/status/<status>."),
            req("Status: invalid (400)", "PUT", "/api/invoices/update/{{invoice_id}}/status/Banana", expect=400),
            req("Status: unknown invoice (404)", "PUT", "/api/invoices/update/invoices_missing/status/Sent", expect=404),
        ),
        folder(
            "4. Resync and reconcile",
            req("Resync from the order (Draft order, no payments)", "POST", "/api/invoices/{{invoice_id}}/resync", expect=200,
                desc="409 once a payment exists, 400 when the order is no longer Draft."),
            req("Reconcile status (SUPER_ADMIN; the admin key may; idempotent)", "POST", "/api/invoices/{{invoice_id}}/reconcile-status", expect=200,
                desc="Changes nothing when the invoice and its payments agree: \"changed\": false."),
            req("Reconcile: unknown invoice (404)", "POST", "/api/invoices/invoices_missing/reconcile-status", expect=404),
        ),
        folder(
            "5. Storefront key + order token",
            req("Read one invoice with the order token (200)", "GET", "/api/invoices/id/{{invoice_id}}", key="ecom_key", headers={"X-Order-Token": "{{order_token}}"}, expect=200),
            req("Read without a token (403)", "GET", "/api/invoices/id/{{invoice_id}}", key="ecom_key", expect=403),
            req("Create with the order token (200)", "POST", "/api/invoices/create", key="ecom_key", headers={"X-Order-Token": "{{order_token}}"}, expect=200, body={"order_id": "{{order_id}}"}),
            req("Create without a token (403)", "POST", "/api/invoices/create", key="ecom_key", expect=403, body={"order_id": "{{order_id}}"}),
            req("List with the storefront key (403)", "GET", "/api/invoices/list", key="ecom_key", expect=403),
        ),
        folder(
            "6. Delete (soft) and purge",
            req("Delete (soft: status becomes Cancelled)", "DELETE", "/api/invoices/delete/{{second_invoice_id}}", expect=200),
            req("Still readable after a soft delete", "GET", "/api/invoices/id/{{second_invoice_id}}", expect=200),
            req("Purge (hard, ADMIN)", "DELETE", "/api/invoices/purge/{{second_invoice_id}}", expect=200,
                desc="409 while payments exist for the invoice: cancel it instead."),
            req("Gone after purge (404)", "GET", "/api/invoices/id/{{second_invoice_id}}", expect=404),
        ),
        folder(
            "7. Staff session",
            c["login"],
            req("List with a staff session (MANAGER)", "GET", "/api/invoices/list", key="console_key", bearer=True, expect=200),
            req("Reconcile needs SUPER_ADMIN (403 for this user)", "POST", "/api/invoices/{{invoice_id}}/reconcile-status", key="console_key", bearer=True, expect=403),
            req("Purge needs ADMIN (403 for this user)", "DELETE", "/api/invoices/purge/{{invoice_id}}", key="console_key", bearer=True, expect=403),
        ),
        folder(
            "8. Tenant isolation (the OTHER tenant's key)",
            req("Get alpha's invoice (404)", "GET", "/api/invoices/id/{{invoice_id}}", key="other_admin_key", expect=404),
            req("Update alpha's invoice (404)", "PUT", "/api/invoices/update/{{invoice_id}}", key="other_admin_key", expect=404, body={"charge_type": "x"}),
        ),
        prerequest=DATE_VARS,
    )
