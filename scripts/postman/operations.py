"""Postman collection for the operations features: bulk order status, prep queue, market hours, waitlist (docs/OPS_FEATURES_REQUEST.md)."""
from scripts.postman.builder import collection, common_folders, folder, req

ADDRESS = {"civic_number": "1", "street_name": "A St", "town": "Moncton", "province": "NB", "postal_code": "E1E 1E1"}
TIP = {"item_id": "tip", "quantity": 1, "price": 5, "option_id": "5"}
HOURS = [{"day": d, "closed": False, "open": "09:00", "close": "17:00"} for d in range(0, 5)] + [{"day": 5, "closed": True}, {"day": 6, "closed": True}]
JOIN = {"email": "Fan.{{$timestamp}}@example.test", "quantity": 2, "name": "Fran"}


def build():
    c = common_folders()
    client = {"first_name": "Opal", "last_name": "Ops", "email": "opal.{{$timestamp}}@example.test", "phone_number": "5065550177", "billing_address": ADDRESS}
    return collection(
        "nahoana-tenant-db: operations (bulk status, prep queue, hours, waitlist)",
        "Needs the tenant features `bulk_order_status`, `order_board` (prep queue), `market_hours` and `waitlist` on; otherwise those routes answer 403 FEATURE_DISABLED "
        "(the offline runner turns them on for alpha). Folder 1 creates two orders, 2 moves them in bulk, 3 is the kitchen view, "
        "4 sets a market's weekly hours, 5 is the sold-out waitlist. See docs/OPS_FEATURES_REQUEST.md.",
        {"client_id": "", "order_id": "", "order_id_2": "", "market_id": "", "item_id": ""},
        c["health"],
        folder(
            "1. Two orders",
            req("Create a client (saves client_id)", "POST", "/api/clients/create", expect=201, body=client, save={"client_id": "data.client_id"}),
            req("Create order 1 (saves order_id)", "POST", "/api/orders/create", expect=201,
                body={"client_id": "{{client_id}}", "delivery_method": "Pickup", "orderItems": [TIP]}, save={"order_id": "data.order_id"}),
            req("Create order 2 (saves order_id_2)", "POST", "/api/orders/create", expect=201,
                body={"client_id": "{{client_id}}", "delivery_method": "Pickup", "orderItems": [TIP]}, save={"order_id_2": "data.order_id"}),
        ),
        folder(
            "2. Bulk status",
            req("Move both to Placed (partial success: updated[] and errors[])", "PATCH", "/api/orders/bulk-status", expect=200,
                body={"order_ids": ["{{order_id}}", "{{order_id_2}}", "orders_missing"], "status": "Placed"},
                desc="Each order follows the normal status rules. An unknown or refused order lands in errors[] with its error_code; the rest still update."),
            req("Bulk: empty list (400)", "PATCH", "/api/orders/bulk-status", expect=400, body={"order_ids": [], "status": "Placed"}),
            req("Bulk: unknown status (400)", "PATCH", "/api/orders/bulk-status", expect=400, body={"order_ids": ["{{order_id}}"], "status": "Weird"}),
            req("Bulk: unknown field (400)", "PATCH", "/api/orders/bulk-status", expect=400, body={"order_ids": ["{{order_id}}"], "status": "Placed", "oops": 1}),
            req("Bulk with the storefront key (403)", "PATCH", "/api/orders/bulk-status", key="ecom_key", expect=403,
                body={"order_ids": ["{{order_id}}"], "status": "Placed"}),
        ),
        folder(
            "3. Prep queue",
            req("Queue for today", "GET", "/api/orders/prep-queue", expect=200, desc="Active orders for the day with items and counts per prep_status. Add ?date=YYYY-MM-DD, delivery_method, prep_status."),
            req("Queue: unknown filter (400)", "GET", "/api/orders/prep-queue", expect=400, query={"oops": "1"}),
            req("Prep status: in_prep (a Draft order is not in the queue: 409)", "PATCH", "/api/orders/{{order_id}}/prep-status", expect=[200, 409], body={"prep_status": "in_prep"}),
            req("Prep status: unknown value (400)", "PATCH", "/api/orders/{{order_id}}/prep-status", expect=400, body={"prep_status": "burnt"}),
            req("Prep status: unknown order (404)", "PATCH", "/api/orders/orders_missing/prep-status", expect=404, body={"prep_status": "ready"}),
            req("Queue with the storefront key (403)", "GET", "/api/orders/prep-queue", key="ecom_key", expect=403),
        ),
        folder(
            "4. Market hours",
            req("Create a market (saves market_id)", "POST", "/api/markets/create", expect=201, save={"market_id": "data.market_id"},
                body={"name": "Hours market {{$timestamp}}", "start_date": "{{today}}", "end_date": "{{in_6_months}}", "operation_days": [5],
                      "location": {"civic_number": "5", "street_name": "Elm St", "town": "Dieppe", "province": "NB", "postal_code": "E1A 1A1",
                                   "country": "Canada", "latitude": 46.0984, "longitude": -64.7131}}),
            req("Set the weekly hours", "PUT", "/api/markets/{{market_id}}/hours", expect=200, body={"weekly_hours": HOURS},
                desc="Days 0-6; a closed day carries no times; times are HH:MM in the tenant's timezone."),
            req("Read them (storefront key allowed; open_now)", "GET", "/api/markets/{{market_id}}/hours", key="ecom_key", expect=200),
            req("Hours: close before open (400)", "PUT", "/api/markets/{{market_id}}/hours", expect=400,
                body={"weekly_hours": [{"day": 1, "closed": False, "open": "17:00", "close": "09:00"}]}),
            req("Hours: a closed day with times (400)", "PUT", "/api/markets/{{market_id}}/hours", expect=400,
                body={"weekly_hours": [{"day": 1, "closed": True, "open": "09:00", "close": "17:00"}]}),
            req("Hours: the same day twice (400)", "PUT", "/api/markets/{{market_id}}/hours", expect=400,
                body={"weekly_hours": [{"day": 1, "closed": True}, {"day": 1, "closed": True}]}),
            req("Hours: unknown market (404)", "GET", "/api/markets/markets_missing/hours", expect=404),
            req("Set hours with the storefront key (403)", "PUT", "/api/markets/{{market_id}}/hours", key="ecom_key", expect=403, body={"weekly_hours": HOURS}),
        ),
        folder(
            "5. Waitlist",
            req("Create a sold-out item (saves item_id)", "POST", "/api/items/create", expect=201, save={"item_id": "data.item_id"},
                body={"name": "Sold out cake {{$timestamp}}", "price": "20.00", "status": "active", "is_available": False}),
            req("Join the waitlist (storefront key, 201)", "POST", "/api/items/{{item_id}}/waitlist", key="ecom_key", expect=201, body=JOIN,
                desc="Idempotent per item, option and email: joining again answers 200 and updates the quantity."),
            req("Join: bad email (400)", "POST", "/api/items/{{item_id}}/waitlist", key="ecom_key", expect=400, body={"email": "nope"}),
            req("Join: unknown item (404)", "POST", "/api/items/items_missing/waitlist", key="ecom_key", expect=404, body=JOIN),
            req("List the waiting (staff)", "GET", "/api/items/{{item_id}}/waitlist", expect=200, query={"status": "waiting"}),
            req("List with the storefront key (403)", "GET", "/api/items/{{item_id}}/waitlist", key="ecom_key", expect=403),
            req("Restock notify: dry run (nothing sent)", "POST", "/api/items/{{item_id}}/restock-notify", expect=200, body={"dry_run": True},
                desc="Reports would_notify without sending. Without dry_run one email goes to each waiting customer whose item is back in stock."),
            req("Restock notify with the storefront key (403)", "POST", "/api/items/{{item_id}}/restock-notify", key="ecom_key", expect=403, body={}),
        ),
        folder("6. Another tenant", req("The other tenant's key cannot use this waitlist (403: the feature is off for that tenant)", "GET", "/api/items/{{item_id}}/waitlist", key="other_admin_key", expect=403)),
    )
