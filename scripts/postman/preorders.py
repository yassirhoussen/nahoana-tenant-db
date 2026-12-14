"""Postman collection for POST /api/preorders/create (docs/new/ORDER_PREORDER_HANDLERS.md)."""
from scripts.postman.builder import collection, common_folders, folder, req

ADDRESS = {"civic_number": "1", "street_name": "A St", "town": "Moncton", "province": "NB", "postal_code": "E1E 1E1"}


def build():
    c = common_folders()
    client = {"first_name": "Pia", "last_name": "Preorder", "email": "pia.{{$timestamp}}@example.test", "phone_number": "5065550133", "billing_address": ADDRESS}
    order = {"delivery_method": "Pickup", "orderItems": [{"item_id": "tip", "quantity": 1, "price": 5, "option_id": "5"}]}
    body = {"client": client, "order": order}
    return collection(
        "nahoana-tenant-db: preorders",
        "Creates a client and an order in one call. The answer carries the order and the one-time access_token. "
        "See docs/HOWTO/HOWTO_POSTMAN.md.",
        {"preorder_id": "", "client_id": "", "preorder_token": ""},
        c["health"],
        folder(
            "1. Create",
            req("Preorder with a new client (admin key)", "POST", "/api/preorders/create", expect=201,
                body=body, save={"preorder_id": "data.order.order_id", "client_id": "data.client.client_id", "preorder_token": "data.access_token"}),
            req("Preorder with the storefront key", "POST", "/api/preorders/create", key="ecom_key", expect=201, body=body),
            req("Reusing client_id with a different email makes a new client", "POST", "/api/preorders/create", key="ecom_key", expect=201,
                body={"client": {**client, "client_id": "{{client_id}}", "email": "other.{{$timestamp}}@example.test", "phone_number": "5065550144"}, "order": order}),
            req("No client (400)", "POST", "/api/preorders/create", expect=400, body={"order": order}),
            req("No items (400)", "POST", "/api/preorders/create", expect=400, body={"client": client, "order": {"delivery_method": "Pickup"}}),
            req("Unknown catalogue item (422)", "POST", "/api/preorders/create", expect=422,
                body={"client": client, "order": {"delivery_method": "Pickup", "orderItems": [{"item_id": "items_missing", "quantity": 1, "price": 1}]}}),
        ),
        folder(
            "2. The order exists",
            req("Read it with the token", "GET", "/api/orders/full/{{preorder_id}}", key="ecom_key", headers={"X-Order-Token": "{{preorder_token}}"}, expect=200),
        ),
    )
