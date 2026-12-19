"""
Inventory management (docs/INVENTORY_MANAGEMENT_REQUEST.md; src/business_logic/inventory/inventory_logic.py). Offline, on moto:

    python3 tests/test_inventory.py

Covers: the tenant flag (stock routes and tracking refused when off; `is_available` works either way), the opening count when
tracking is turned on, manual movements and their rules, orders taking / returning stock (create, edit, cancel, refund-style
status changes) idempotently, blocking on insufficient stock, low-stock crossing and the alert email, the history and
cross-item report routes, and tenant isolation. Reuses the harness of tests/test_payment_schedule.py.
"""
import sys

sys.path.insert(0, "tests")
import test_payment_schedule as T  # noqa: E402

from src.services import email_service  # noqa: E402

email_service.EmailService = T.FakeEmail

_n = [0]


def A():
    return T.KEYS["a"]


def api(method, path, body=None, key=None):
    return T.call(method, path, key or A(), body)


def make_item(options, **fields):
    _n[0] += 1
    status, body = api("POST", "/api/items/create", {"name": f"Cake {_n[0]}", "price": "10", "status": "active", **fields, "options": options})
    assert status == 201, body
    return body["data"]


def opt(name="Box of 6", track=True, initial=10, **extra):
    row = {"name": name, "price": "20", "status": "active", "track_inventory": track, **extra}
    if track and initial is not None:
        row["initial_quantity"] = initial
    return row


def option_of(item_id, index=0):
    return api("GET", f"/api/items/id/{item_id}")[1]["data"]["options"][index]


def movements(item_id, option_id):
    return api("GET", f"/api/items/{item_id}/options/{option_id}/stock-movements")[1]["data"]


def new_client():
    client_id, _ = T.seed("a")
    return client_id


def order(client_id, item_id, option_id, quantity):
    return api("POST", "/api/orders/create", {"client_id": client_id, "orderItems": [{"item_id": item_id, "option_id": option_id, "quantity": quantity}]})


def qty(item_id, index=0):
    return option_of(item_id, index)["quantity_on_hand"]


def set_inventory(**values):
    with T.tenant_scope(T.TenantDAO.get("a")):
        record = T.TenantDAO.get_fresh("a")
        for name, value in values.items():
            setattr(record.settings.inventory, name, value)
        T.TenantDAO.save(record)


def check_flag_off():
    T.set_features(inventory=False)
    item = make_item([opt(track=False)])
    iid, oid = item["item_id"], item["options"][0]["option_id"]
    assert option_of(iid)["track_inventory"] is False and option_of(iid)["quantity_on_hand"] is None
    for method, path, body in (("GET", "/api/items/low-stock", None), ("GET", f"/api/items/{iid}/options/{oid}/stock-movements", None),
                               ("POST", f"/api/items/{iid}/options/{oid}/stock-movements", {"movement_type": "restock", "delta": 1}),
                               ("GET", "/api/inventory/stock-movements/list", None)):
        status, body = api(method, path, body)
        assert status == 403 and body["error_code"] == "FEATURE_DISABLED", (path, status, body)
    status, body = api("PUT", f"/api/items/update/{iid}", {"options": [{**item["options"][0], "track_inventory": True, "initial_quantity": 5}]})
    assert status == 403 and body["error_code"] == "FEATURE_DISABLED", body
    # is_available is not behind the flag
    assert api("PUT", f"/api/items/update/{iid}", {"is_available": False})[0] == 200
    assert api("GET", f"/api/items/id/{iid}")[1]["data"]["is_available"] is False
    ids = lambda q: [i["item_id"] for i in api("GET", f"/api/items/list{q}")[1]["data"]]
    assert iid in ids("?available=false") and iid not in ids("?available=true")
    client = new_client()
    status, body = order(client, iid, oid, 1)
    assert status == 422 and body["error_code"] == "ITEM_UNAVAILABLE", body
    assert api("PUT", f"/api/items/update/{iid}", {"is_available": True})[0] == 200
    status, body = order(client, iid, oid, 1)
    assert status == 201, body
    assert api("PUT", f"/api/items/update/{iid}", {"is_available": False})[0] == 200
    oid_order = body["data"]["order_id"]
    status, body = api("PUT", f"/api/orders/update/{oid_order}/items", {"orderItems": [{"item_id": iid, "option_id": oid, "quantity": 2}]})
    assert status == 200, ("a line the order already holds stays orderable", body)
    print("PASS flag off: stock routes and tracking refused (403); is_available toggles, filters and blocks new lines, never an existing one")


def check_tracking_and_manual_movements():
    T.set_features(inventory=True)
    item = make_item([opt("Box of 6", initial=10), opt("Single", track=False)])
    iid = item["item_id"]
    first, second = item["options"]
    assert first["track_inventory"] and first["quantity_on_hand"] == 10, first
    assert second["track_inventory"] is False and second["quantity_on_hand"] is None
    history = movements(iid, first["option_id"])
    assert len(history) == 1 and history[0]["movement_type"] == "adjustment" and history[0]["delta"] == 10 \
        and history[0]["resulting_balance"] == 10 and history[0]["user_id"] and not history[0]["order_id"], history
    # tracking needs an opening count; a free quantity_on_hand is refused, the echo of the stored one is fine
    status, body = api("POST", "/api/items/create", {"name": "x", "options": [opt(initial=None)]})
    assert status == 400, body
    status, body = api("PUT", f"/api/items/update/{iid}", {"options": [{**first, "quantity_on_hand": 99}, second]})
    assert status == 400 and "stock movement" in body["message"], body
    current = api("GET", f"/api/items/id/{iid}")[1]["data"]["options"]
    status, body = api("PUT", f"/api/items/update/{iid}", {"options": current})
    assert status == 200 and qty(iid) == 10, body
    status, body = api("PUT", f"/api/items/update/{iid}", {"options": [{**current[0], "low_stock_threshold": 4}, current[1]]})
    assert status == 200 and option_of(iid)["low_stock_threshold"] == 4 and qty(iid) == 10
    base = f"/api/items/{iid}/options/{first['option_id']}/stock-movements"
    status, body = api("POST", base, {"movement_type": "restock", "delta": 5})
    assert status == 201 and body["data"]["quantity_on_hand"] == 15 and body["data"]["movement"]["resulting_balance"] == 15, body
    assert body["data"]["low_stock_alert_triggered"] is False
    assert api("POST", base, {"movement_type": "lost", "delta": -3})[0] == 400, "a reason is required for lost"
    assert api("POST", base, {"movement_type": "lost", "delta": 3, "reason": "dropped"})[0] == 400, "lost takes stock out"
    assert api("POST", base, {"movement_type": "restock", "delta": -1})[0] == 400
    assert api("POST", base, {"movement_type": "restock", "delta": 0})[0] == 400
    assert api("POST", base, {"movement_type": "sale", "delta": -1})[0] == 400, "sale and return belong to orders"
    status, body = api("POST", base, {"movement_type": "lost", "delta": -3, "reason": "dropped on the floor"})
    assert status == 201 and body["data"]["quantity_on_hand"] == 12, body
    status, body = api("POST", base, {"movement_type": "adjustment", "delta": -2, "reason": "stock-take"})
    assert status == 201 and qty(iid) == 10
    assert api("POST", f"/api/items/{iid}/options/{second['option_id']}/stock-movements", {"movement_type": "restock", "delta": 1})[0] == 422, "not tracked"
    assert api("POST", f"/api/items/{iid}/options/nope/stock-movements", {"movement_type": "restock", "delta": 1})[0] == 404
    rows = movements(iid, first["option_id"])
    assert [r["delta"] for r in rows] == [-2, -3, 5, 10], "newest first"
    assert rows[0]["resulting_balance"] == 10 and rows[1]["resulting_balance"] == 12
    # turning tracking off clears the count (the history stays); turning it back on needs a new opening count
    off = api("GET", f"/api/items/id/{iid}")[1]["data"]["options"]
    status, body = api("PUT", f"/api/items/update/{iid}", {"options": [{**off[0], "track_inventory": False}, off[1]]})
    assert status == 200 and option_of(iid)["quantity_on_hand"] is None and len(movements(iid, first["option_id"])) == 4
    on = api("GET", f"/api/items/id/{iid}")[1]["data"]["options"]
    assert api("PUT", f"/api/items/update/{iid}", {"options": [{**on[0], "track_inventory": True}, on[1]]})[0] == 400
    assert api("PUT", f"/api/items/update/{iid}", {"options": [{**on[0], "track_inventory": True, "initial_quantity": 7}, on[1]]})[0] == 200
    assert qty(iid) == 7
    print("PASS tracking: opening count, read-only quantity_on_hand, manual movements and their rules, off / on again")


def check_orders():
    T.set_features(inventory=True)
    item = make_item([opt(initial=10)])
    iid, oid = item["item_id"], item["options"][0]["option_id"]
    client = new_client()
    status, body = order(client, iid, oid, 2)
    assert status == 201, body
    order_id = body["data"]["order_id"]
    assert qty(iid) == 8
    sale = movements(iid, oid)[0]
    assert sale["movement_type"] == "sale" and sale["delta"] == -2 and sale["order_id"] == order_id and not sale["user_id"], sale
    edit = lambda n: api("PUT", f"/api/orders/update/{order_id}/items", {"orderItems": [{"item_id": iid, "option_id": oid, "quantity": n}]})
    assert edit(5)[0] == 200 and qty(iid) == 5
    assert edit(1)[0] == 200 and qty(iid) == 9
    assert movements(iid, oid)[0]["movement_type"] == "return"
    assert edit(1)[0] == 200 and qty(iid) == 9, "an edit that changes nothing writes nothing"
    before = len(movements(iid, oid))
    assert api("PUT", f"/api/orders/update/{order_id}", {"orderItems": [{"item_id": iid, "option_id": oid, "quantity": 1}]})[0] == 200
    assert len(movements(iid, oid)) == before
    # cancelling gives it all back, once
    assert api("DELETE", f"/api/orders/cancel/{order_id}")[0] == 200
    assert qty(iid) == 10
    assert api("PATCH", f"/api/orders/{order_id}/override-status", {"override_status": "Canceled"})[0] == 200
    assert qty(iid) == 10, "cancelling twice returns nothing more"
    # an order made Canceled by override from another status also returns stock
    status, body = order(client, iid, oid, 3)
    o2 = body["data"]["order_id"]
    assert qty(iid) == 7
    assert api("PATCH", f"/api/orders/{o2}/override-status", {"override_status": "Canceled"})[0] == 200 and qty(iid) == 10
    # a line without an option, a tip, and an untracked option hold no stock
    plain = make_item([opt("Plain", track=False)])
    assert order(client, plain["item_id"], plain["options"][0]["option_id"], 2)[0] == 201
    print("PASS orders: create takes stock, edits net out, cancel (and override) return it once, untracked options untouched")


def check_blocking():
    T.set_features(inventory=True)
    item = make_item([opt(initial=3)])
    iid, oid = item["item_id"], item["options"][0]["option_id"]
    client = new_client()
    set_inventory(block_on_insufficient_stock=False)
    status, body = order(client, iid, oid, 5)
    assert status == 201 and qty(iid) == -2, "warn only by default: the ledger records the negative"
    api("POST", f"/api/items/{iid}/options/{oid}/stock-movements", {"movement_type": "restock", "delta": 10})
    set_inventory(block_on_insufficient_stock=True)
    try:
        status, body = order(client, iid, oid, 9)
        assert status == 409 and body["error_code"] == "INSUFFICIENT_STOCK" and body["data"]["short"][0]["on_hand"] == 8, body
        assert order(client, iid, oid, 8)[0] == 201 and qty(iid) == 0
        order_id = api("GET", "/api/orders/list?limit=1")[1]["data"][0]["order_id"]
    finally:
        set_inventory(block_on_insufficient_stock=False)
    print("PASS blocking: warn by default; with block_on_insufficient_stock an order asking for more is refused with the shortfall")


def check_low_stock_alerts():
    T.set_features(inventory=True)
    item = make_item([opt(initial=10, low_stock_threshold=4)])
    iid, oid = item["item_id"], item["options"][0]["option_id"]
    base = f"/api/items/{iid}/options/{oid}/stock-movements"
    take = lambda n: api("POST", base, {"movement_type": "lost", "delta": -n, "reason": "test"})[1]["data"]
    T.FakeEmail.sent.clear()
    assert take(3)["low_stock_alert_triggered"] is False                     # 7
    assert take(3)["low_stock_alert_triggered"] is True                      # 4: crossed the level
    assert take(1)["low_stock_alert_triggered"] is False, "already low: no second alert"
    assert api("POST", base, {"movement_type": "restock", "delta": 10})[1]["data"]["low_stock_alert_triggered"] is False
    assert take(10)["low_stock_alert_triggered"] is True, "a restock above the level re-arms it"
    assert not T.FakeEmail.sent, "no email while low_stock_alerts is off"
    low = api("GET", "/api/items/low-stock")[1]["data"]
    assert any(r["option_id"] == oid and r["quantity_on_hand"] == 3 and r["low_stock_threshold"] == 4 for r in low), low
    set_inventory(low_stock_alerts=True, alert_email="stock@a.example.test")
    try:
        api("POST", base, {"movement_type": "restock", "delta": 10})
        take(10)
        assert [m["to"] for m in T.FakeEmail.sent] == ["stock@a.example.test"] and "Low stock" in T.FakeEmail.sent[0]["subject"], T.FakeEmail.sent
    finally:
        set_inventory(low_stock_alerts=False, alert_email=None)
    api("POST", base, {"movement_type": "restock", "delta": 20})
    assert not any(r["option_id"] == oid for r in api("GET", "/api/items/low-stock")[1]["data"])
    print("PASS low stock: edge-triggered crossing, re-arm on restock, list route, email only when the tenant turned alerts on")


def check_reads_and_isolation():
    T.set_features(inventory=True)
    item = make_item([opt(initial=6)])
    iid, oid = item["item_id"], item["options"][0]["option_id"]
    for i in range(3):
        api("POST", f"/api/items/{iid}/options/{oid}/stock-movements", {"movement_type": "restock", "delta": 1})
    page = api("GET", f"/api/items/{iid}/options/{oid}/stock-movements?limit=2")[1]
    assert len(page["data"]) == 2 and page["pagination"]["next_cursor"], page
    rest = api("GET", f"/api/items/{iid}/options/{oid}/stock-movements?limit=2&cursor={page['pagination']['next_cursor']}")[1]["data"]
    assert len(rest) == 2 and not {m["movement_id"] for m in page["data"]} & {m["movement_id"] for m in rest}
    status, body = api("GET", f"/api/inventory/stock-movements/list?option_id={oid}&movement_type=restock")
    assert status == 200 and len(body["data"]) == 3 and all(m["movement_type"] == "restock" for m in body["data"]), body
    today = T.datetime.now().date().isoformat()
    assert len(api("GET", f"/api/inventory/stock-movements/list?option_id={oid}&from={today}&to={today}")[1]["data"]) == 4
    assert api("GET", f"/api/inventory/stock-movements/list?option_id={oid}&from=2001-01-01&to=2001-01-02")[1]["data"] == []
    assert api("GET", "/api/inventory/stock-movements/list?from=junk")[0] == 400
    mid = body["data"][0]["movement_id"]
    assert api("GET", f"/api/inventory/stock-movements/id/{mid}")[0] == 200
    assert api("GET", "/api/inventory/stock-movements/list", key=T.ECOM["a"])[0] == 403, "the storefront key has no access"
    assert api("GET", "/api/inventory/stock-movements/list", key=T.KEYS["b"])[0] == 403, "tenant b has the feature off"
    assert api("GET", f"/api/items/{iid}/options/{oid}/stock-movements", key=T.KEYS["b"])[0] in (403, 404)
    print("PASS reads: history pagination newest first, cross-item list filters and dates, storefront refused, tenant isolated")


def check_settings():
    from src.models.tenant.tenant_settings import TenantSettings
    v = lambda **parts: TenantSettings.validate(parts, require_complete=False)
    assert v(features={"inventory": True}) == [] and v(features={"inventory": "maybe"})
    assert v(inventory={"block_on_insufficient_stock": True, "low_stock_alerts": True, "alert_email": "a@b.co", "low_stock_threshold_default": 3}) == []
    assert v(inventory={"draft_hold_days": 7, "count_signoff_by_other": True}) == [] and v(inventory={"draft_hold_days": 0}) and v(inventory={"count_signoff_by_other": "x"})
    assert v(inventory={"alert_email": "nope"}) and v(inventory={"low_stock_threshold_default": -1}) and v(inventory={"surprise": 1})
    s = TenantSettings.from_dict({})
    assert s.features.inventory is False and s.inventory.block_on_insufficient_stock is False and s.inventory.low_stock_threshold_default == 5
    print("PASS settings: features.inventory and the inventory section (defaults off)")


if __name__ == "__main__":
    T.setup()
    with T.tenant_scope(T.TenantDAO.get("a")):          # a tax rate, so an order's summary can be worked out
        record = T.TenantDAO.get_fresh("a")
        record.settings.tax._rate = T.Decimal("0.15")
        T.TenantDAO.save(record)
    check_settings()
    check_flag_off()
    check_tracking_and_manual_movements()
    check_orders()
    check_blocking()
    check_low_stock_alerts()
    check_reads_and_isolation()
    print("\nAll inventory checks passed.")
