"""Postman collection for /api/pay-link (docs/new/PAY_LINK_NOTIFICATION_HANDLERS.md)."""
from scripts.postman.builder import collection, common_folders, folder, req


def build():
    c = common_folders()
    return collection(
        "nahoana-tenant-db: pay links",
        "Needs a Draft order with a priced line: set order_id (the offline runner seeds it, see docs/HOWTO/HOWTO_POSTMAN.md "
        "section 6). Folder 1 creates the invoice, mints a token and saves pay_link_token. The token pays once.",
        {"order_id": "", "invoice_id": "", "exp": "", "pay_link_token": ""},
        c["health"],
        folder(
            "1. Mint (tenant admin key)",
            req("Create the invoice", "POST", "/api/invoices/create", expect=200, body={"order_id": "{{order_id}}"}, save={"invoice_id": "data.invoice_id"}),
            req("Mint a token", "GET", "/api/pay-link/{{invoice_id}}/token", expect=200, query={"exp": "{{exp}}"},
                save={"pay_link_token": "data.pay_link_token"}),
            req("Mint: exp in the past (400)", "GET", "/api/pay-link/{{invoice_id}}/token", expect=400, query={"exp": 1}),
            req("Mint with the storefront key (403)", "GET", "/api/pay-link/{{invoice_id}}/token", key="ecom_key", expect=403, query={"exp": "{{exp}}"}),
        ),
        folder(
            "2. Payer's page (storefront key + token)",
            req("Read (with payment_schedule: instalments, the next amount due, due dates and overdue when the tenant has payment_due_dates)", "GET", "/api/pay-link/{{invoice_id}}", key="ecom_key", headers={"X-Pay-Link-Token": "{{pay_link_token}}"}, expect=200,
                tests=["pm.test(\"payment_schedule is present (null unless the order allows partial payment and the tenant has the feature)\", function () { pm.expect(pm.response.json().data).to.have.property(\"payment_schedule\"); });"]),
            req("Read without a token (403)", "GET", "/api/pay-link/{{invoice_id}}", key="ecom_key", expect=403),
            req("Read with a wrong token (403)", "GET", "/api/pay-link/{{invoice_id}}", key="ecom_key", headers={"X-Pay-Link-Token": "1.bad"}, expect=403),
            req("Read with the admin key (403)", "GET", "/api/pay-link/{{invoice_id}}", expect=403),
        ),
        folder(
            "2b. Payment intent (ask before the gateway charges)",
            req("Intent: amount must be positive (400)", "POST", "/api/pay-link/{{invoice_id}}/intent", key="ecom_key", headers={"X-Pay-Link-Token": "{{pay_link_token}}"},
                expect=400, body={"amount": 0}),
            req("Intent: more than the balance (422 OVER_BALANCE)", "POST", "/api/pay-link/{{invoice_id}}/intent", key="ecom_key", headers={"X-Pay-Link-Token": "{{pay_link_token}}"},
                expect=422, body={"amount": 99999999}),
            req("Intent without a token (403)", "POST", "/api/pay-link/{{invoice_id}}/intent", key="ecom_key", expect=403, body={"amount": 10}),
            req("Intent with the admin key (403)", "POST", "/api/pay-link/{{invoice_id}}/intent", expect=403, body={"amount": 10}),
        ),
        folder(
            "3. Pay",
            req("Pay: bad source (400)", "POST", "/api/pay-link/{{invoice_id}}/payments", key="ecom_key", headers={"X-Pay-Link-Token": "{{pay_link_token}}"},
                expect=400, body={"amount": 10, "payment_source": "Cash", "transaction_number": "t1"}),
            req("Pay: unknown field (400)", "POST", "/api/pay-link/{{invoice_id}}/payments", key="ecom_key", headers={"X-Pay-Link-Token": "{{pay_link_token}}"},
                expect=400, body={"amount": 10, "payment_source": "Helcim", "transaction_number": "t1", "oops": 1}),
            req("Pay through the link (once)", "POST", "/api/pay-link/{{invoice_id}}/payments", key="ecom_key", headers={"X-Pay-Link-Token": "{{pay_link_token}}"},
                expect=[200, 201], body={"amount": 10, "payment_source": "Helcim", "transaction_number": "pm-{{$timestamp}}"}),
            req("The same token again (403)", "POST", "/api/pay-link/{{invoice_id}}/payments", key="ecom_key", headers={"X-Pay-Link-Token": "{{pay_link_token}}"},
                expect=403, body={"amount": 10, "payment_source": "Helcim", "transaction_number": "pm2-{{$timestamp}}"}),
        ),
    )
