"""Postman collection for /api/orders (docs/new/ORDER_PREORDER_HANDLERS.md)."""
from scripts.postman.builder import collection, common_folders, folder, req

ADDRESS = {"civic_number": "1", "street_name": "A St", "town": "Moncton", "province": "NB", "postal_code": "E1E 1E1"}
TIP = {"item_id": "tip", "quantity": 1, "price": 5, "option_id": "5"}


def build():
    c = common_folders()
    client = {"first_name": "Olga", "last_name": "Orders", "email": "olga.{{$timestamp}}@example.test", "phone_number": "5065550155", "billing_address": ADDRESS}
    return collection(
        "nahoana-tenant-db: orders (BaseHandler)",
        "Create an order (a tip line needs no catalogue item), read it every way, edit it, move its status, mint a link, "
        "cancel it. The storefront requests send the access_token saved by the create as X-Order-Token. "
        "See docs/HOWTO/HOWTO_POSTMAN.md.",
        {"order_id": "", "order_number": "", "client_id": "", "order_token": "", "second_order_id": "", "link_token": ""},
        c["health"],
        folder(
            "1. Create",
            req("Create a client (saves client_id)", "POST", "/api/clients/create", expect=201, body=client, save={"client_id": "data.client_id"}),
            req("Create an order (saves order_id, number, access_token)", "POST", "/api/orders/create", expect=201,
                body={"client_id": "{{client_id}}", "delivery_method": "Pickup", "orderItems": [TIP]},
                save={"order_id": "data.order_id", "order_number": "data.order_number", "order_token": "data.access_token"}),
            req("Create a second one (saves second_order_id)", "POST", "/api/orders/create", expect=201,
                body={"client_id": "{{client_id}}", "delivery_method": "Pickup", "orderItems": [TIP]}, save={"second_order_id": "data.order_id"}),
            req("Create: unknown market_id (404)", "POST", "/api/orders/create", expect=404,
                body={"client_id": "{{client_id}}", "delivery_method": "Pickup", "market_id": "markets_missing", "orderItems": [TIP]}),
            req("Create: client_id missing (400)", "POST", "/api/orders/create", expect=400, body={"orderItems": [TIP]}),
            req("Create: unknown field (400)", "POST", "/api/orders/create", expect=400, body={"client_id": "{{client_id}}", "orderItems": [TIP], "oops": 1}),
            req("Create: unknown catalogue item (422)", "POST", "/api/orders/create", expect=422,
                body={"client_id": "{{client_id}}", "orderItems": [{"item_id": "items_missing", "quantity": 1, "price": 1}]}),
        ),
        folder(
            "2. Read",
            req("Get by id", "GET", "/api/orders/id/{{order_id}}", expect=200, etag=True),
            req("Get the full payload", "GET", "/api/orders/full/{{order_id}}", expect=200),
            req("Find by order number (unique)", "GET", "/api/orders/order_number/{{order_number}}", expect=200),
            req("Orders of a client", "GET", "/api/orders/list/client/{{client_id}}", expect=200),
            req("Orders by status", "GET", "/api/orders/list/Draft", expect=200),
            req("List", "GET", "/api/orders/list", expect=200, query={"limit": 5}),
            req("List: filters and sort", "GET", "/api/orders/list", expect=200, query={"status": "Draft", "from": "{{today}}", "sort": "created_at", "order": "desc"}),
            req("List: filter by market", "GET", "/api/orders/list", expect=200, query={"market_id": "markets_missing"}),
            req("List: search by client name", "GET", "/api/orders/list", expect=200, query={"q": "Olga"}),
            req("List: bad date (400)", "GET", "/api/orders/list", expect=400, query={"from": "banana"}),
            req("List: unknown filter (400)", "GET", "/api/orders/list", expect=400, query={"nope": 1}),
            req("Next statuses", "GET", "/api/orders/next_statuses/{{order_id}}", expect=200),
            req("Can the items be updated?", "GET", "/api/orders/can_update_items/{{order_id}}", expect=200),
            req("Can it be canceled?", "GET", "/api/orders/can_cancel/{{order_id}}", expect=200),
            req("Count a client's orders by status", "GET", "/api/orders/count/{{client_id}}/Draft", expect=200),
            req("Overview", "GET", "/api/orders/overview", expect=200),
            req("Get: not found (404)", "GET", "/api/orders/id/orders_missing", expect=404),
        ),
        folder(
            "3. Storefront key + order token",
            req("Full payload with the token", "GET", "/api/orders/full/{{order_id}}", key="ecom_key", headers={"X-Order-Token": "{{order_token}}"}, expect=200),
            req("Without a token (403)", "GET", "/api/orders/full/{{order_id}}", key="ecom_key", expect=403),
            req("Set a tip with the token", "PUT", "/api/orders/update/{{order_id}}/tip", key="ecom_key", headers={"X-Order-Token": "{{order_token}}"}, expect=200, body={"tip_amount": 8}),
            req("Clear the tip", "PUT", "/api/orders/update/{{order_id}}/tip", key="ecom_key", headers={"X-Order-Token": "{{order_token}}"}, expect=200, body={"tip_amount": 0}),
            req("Tip: negative (400)", "PUT", "/api/orders/update/{{order_id}}/tip", key="ecom_key", headers={"X-Order-Token": "{{order_token}}"}, expect=400, body={"tip_amount": -1}),
        ),
        folder(
            "4. Edit",
            req("Update the order (PUT)", "PUT", "/api/orders/update/{{order_id}}", expect=200, body={"delivery_method": "Pickup", "orderItems": [TIP]}),
            req("Update the items (a tip line is carried forward)", "PUT", "/api/orders/update/{{order_id}}/items", expect=200, body={"delivery_method": "Pickup"}),
            req("Update: unknown field (400)", "PUT", "/api/orders/update/{{order_id}}", expect=400, body={"orderItems": [TIP], "oops": 1}),
            req("Override the items: empty list (400)", "PUT", "/api/orders/{{order_id}}/override-items", expect=400, body={"items": []}),
        ),
        folder(
            "4b. Partial payment (needs the tenant's partial_payment feature)",
            req("Allow partial payment (min_order_value applies)", "PATCH", "/api/orders/{{order_id}}/partial-payment", expect=[200, 400],
                body={"allow_partial_payment": True},
                desc="400 when the order is under the tenant's partial_payment.min_order_value. The invoice read then carries payment_schedule."),
            req("Turn it off (always allowed)", "PATCH", "/api/orders/{{order_id}}/partial-payment", expect=200, body={"allow_partial_payment": False}),
        ),
        folder(
            "5. Status, link, cancel",
            req("Mint an order-view link token", "GET", "/api/orders/{{order_id}}/link-token", expect=200, query={"exp": "{{exp}}", "scope": "read"}, save={"link_token": "data.token"}),
            req("Link token: unknown scope (400)", "GET", "/api/orders/{{order_id}}/link-token", expect=400, query={"exp": "{{exp}}", "scope": "root"}),
            req("Link token with the storefront key (403)", "GET", "/api/orders/{{order_id}}/link-token", key="ecom_key", expect=403, query={"exp": "{{exp}}"}),
            req("Change the status", "PATCH", "/api/orders/status/{{order_id}}", expect=200, body={"status": "Placed"}),
            req("Status: unknown (400)", "PATCH", "/api/orders/status/{{order_id}}", expect=400, body={"status": "Weird"}),
            req("Cancel the second order", "DELETE", "/api/orders/cancel/{{second_order_id}}", expect=200),
            req("Cancel it again (400)", "DELETE", "/api/orders/cancel/{{second_order_id}}", expect=400),
        ),
        folder(
            "6. Not across tenants",
            req("The other tenant's key (404)", "GET", "/api/orders/id/{{order_id}}", key="other_admin_key", expect=404),
        ),
    )
