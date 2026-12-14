"""Postman collection for GET /api/tracking/<order_id> (docs/new/DELIVERY_TRACKING_HANDLERS.md)."""
from scripts.postman.builder import collection, common_folders, folder, req


def build():
    c = common_folders()
    return collection(
        "nahoana-tenant-db: order tracking",
        "Read-only customer view of an order. Needs an order: set the collection variable order_id (and order_token "
        "when calling with the storefront key) before running; the orders collection will create them once orders are "
        "ported. The tenant admin key needs no token. No staff session: tracking is a customer route. "
        "See docs/HOWTO/HOWTO_POSTMAN.md.",
        {"order_id": "", "order_token": ""},
        c["health"],
        folder(
            "1. Track an order",
            req("Track (admin key)", "GET", "/api/tracking/{{order_id}}", expect=200,
                desc="Answers status, canceled, delivery_method, delivery_date and steps[] (done / current / upcoming). Set order_id first."),
            req("Track via the deprecated URL", "GET", "/api/tracking/api/orders/{{order_id}}/tracking", expect=200,
                desc="Same view; answers Deprecation and Link headers."),
            req("Unknown order (404)", "GET", "/api/tracking/orders_missing", expect=404),
        ),
        folder(
            "2. Storefront key + order token",
            req("Track with the order token (200)", "GET", "/api/tracking/{{order_id}}", key="ecom_key", headers={"X-Order-Token": "{{order_token}}"}, expect=200,
                desc="order_token is the access_token returned once by POST /api/orders/create, or a read-scope link token from GET /api/orders/<id>/link-token."),
            req("Without a token (403)", "GET", "/api/tracking/{{order_id}}", key="ecom_key", expect=403),
            req("With a wrong token (403)", "GET", "/api/tracking/{{order_id}}", key="ecom_key", headers={"X-Order-Token": "wrong"}, expect=403),
        ),
        folder(
            "3. Not for staff, not across tenants",
            c["login"],
            req("Staff session (403)", "GET", "/api/tracking/{{order_id}}", key="console_key", bearer=True, expect=403),
            req("The other tenant's key (404)", "GET", "/api/tracking/{{order_id}}", key="other_admin_key", expect=404),
        ),
    )
