"""Postman collection for inventory: option stock, the ledger, low stock (docs/INVENTORY_MANAGEMENT_REQUEST.md)."""
from scripts.postman.builder import collection, common_folders, folder, req


def build():
    c = common_folders()
    return collection(
        "nahoana-tenant-db: inventory",
        "Needs the tenant's `inventory` feature on (otherwise every stock route is 403 FEATURE_DISABLED). Folder 1 creates an item with a tracked "
        "option (an opening count is required), folder 2 records manual movements, folder 3 shows an order taking and returning stock, folder 4 "
        "reads the ledger and low stock. `is_available` works with the feature off. See docs/INVENTORY_MANAGEMENT_INTEGRATION_GUIDE.md.",
        {"item_id": "", "option_id": "", "movement_id": "", "client_id": "", "order_id": "", "stock_order_id": ""},
        c["health"],
        folder(
            "1. A tracked option",
            req("Create an item with a tracked option (saves item_id, option_id)", "POST", "/api/items/create", expect=201,
                body={"name": "Postman Stock Cake {{$timestamp}}", "price": "20.00", "status": "active",
                      "options": [{"name": "Box of 6", "price": "20.00", "status": "active", "track_inventory": True,
                                   "initial_quantity": 10, "low_stock_threshold": 4}]},
                save={"item_id": "data.item_id", "option_id": "data.options.0.option_id"},
                tests=["pm.test(\"the opening count is the quantity on hand\", function () { pm.expect(pm.response.json().data.options[0].quantity_on_hand).to.eql(10); });"]),
            req("Tracking without an opening count (400)", "POST", "/api/items/create", expect=400,
                body={"name": "No count", "options": [{"name": "x", "price": "1", "track_inventory": True}]}),
            req("quantity_on_hand cannot be set directly (400)", "PUT", "/api/items/update/{{item_id}}", expect=400,
                body={"options": [{"option_id": "{{option_id}}", "name": "Box of 6", "price": "20.00", "status": "active", "track_inventory": True, "quantity_on_hand": 99}]}),
        ),
        folder(
            "2. Manual movements",
            req("Restock +5 (201, on hand 15)", "POST", "/api/items/{{item_id}}/options/{{option_id}}/stock-movements", expect=201,
                body={"movement_type": "restock", "delta": 5}, save={"movement_id": "data.movement.movement_id"},
                tests=["pm.test(\"on hand is 15\", function () { pm.expect(pm.response.json().data.quantity_on_hand).to.eql(15); });"]),
            req("Lost without a reason (400)", "POST", "/api/items/{{item_id}}/options/{{option_id}}/stock-movements", expect=400,
                body={"movement_type": "lost", "delta": -1}),
            req("Lost with the wrong sign (400)", "POST", "/api/items/{{item_id}}/options/{{option_id}}/stock-movements", expect=400,
                body={"movement_type": "lost", "delta": 1, "reason": "dropped"}),
            req("sale is written by orders only (400)", "POST", "/api/items/{{item_id}}/options/{{option_id}}/stock-movements", expect=400,
                body={"movement_type": "sale", "delta": -1}),
            req("Damaged -2 with a reason (201, on hand 13)", "POST", "/api/items/{{item_id}}/options/{{option_id}}/stock-movements", expect=201,
                body={"movement_type": "damaged", "delta": -2, "reason": "dropped on the floor"}),
            req("Unknown option (404)", "POST", "/api/items/{{item_id}}/options/options_missing/stock-movements", expect=404,
                body={"movement_type": "restock", "delta": 1}),
        ),
        folder(
            "3. Orders take and return stock",
            req("A client for the order (saves client_id)", "POST", "/api/clients/create", expect=201,
                body={"first_name": "Stock", "last_name": "Tester", "email": "stock{{$timestamp}}@example.test", "phone_number": "5065550101",
                      "billing_address": {"civic_number": "1", "street_name": "Main St", "town": "Moncton", "province": "NB", "postal_code": "E1C 0A1"}},
                save={"client_id": "data.client_id"}),
            req("Order 2 boxes (201; on hand falls by 2)", "POST", "/api/orders/create", expect=201,
                body={"client_id": "{{client_id}}", "orderItems": [{"item_id": "{{item_id}}", "option_id": "{{option_id}}", "quantity": 2}]},
                save={"stock_order_id": "data.order_id"}),
            req("The item shows 11 on hand", "GET", "/api/items/id/{{item_id}}", expect=200,
                tests=["pm.test(\"on hand is 11\", function () { pm.expect(pm.response.json().data.options[0].quantity_on_hand).to.eql(11); });"]),
            req("Cancel the order (stock goes back)", "DELETE", "/api/orders/cancel/{{stock_order_id}}", expect=200),
            req("The item shows 13 again", "GET", "/api/items/id/{{item_id}}", expect=200,
                tests=["pm.test(\"on hand is 13\", function () { pm.expect(pm.response.json().data.options[0].quantity_on_hand).to.eql(13); });"]),
        ),
        folder(
            "4. Reading the ledger",
            req("History of the option, newest first", "GET", "/api/items/{{item_id}}/options/{{option_id}}/stock-movements", expect=200, query={"limit": 5}),
            req("Cross-item list, filtered", "GET", "/api/inventory/stock-movements/list", expect=200, query={"option_id": "{{option_id}}", "movement_type": "sale"}),
            req("Cross-item list: bad date (400)", "GET", "/api/inventory/stock-movements/list", expect=400, query={"from": "junk"}),
            req("One movement", "GET", "/api/inventory/stock-movements/id/{{movement_id}}", expect=200),
            req("Low stock", "GET", "/api/items/low-stock", expect=200),
            req("The storefront key has no access (403)", "GET", "/api/inventory/stock-movements/list", key="ecom_key", expect=403),
        ),
        folder(
            "5. Tenant isolation (the OTHER tenant's key)",
            req("The other tenant has the feature off (403)", "GET", "/api/inventory/stock-movements/list", key="other_admin_key", expect=403),
        ),
    )
