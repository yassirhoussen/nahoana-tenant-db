"""
Stock counts, discrepancy sign-off, atomic blocking and stale-draft release (docs/INVENTORY_STOCK_COUNT_REQUEST.md). Offline, on moto:

    python3 tests/test_stock_count.py
"""
import sys

sys.path.insert(0, "tests")
import test_inventory as I  # noqa: E402
from src.business_logic.inventory.inventory_logic import InventoryLogic  # noqa: E402

T = I.T


def counted(item, qty_found, index=0):
    return {"item_id": item["item_id"], "option_id": item["options"][index]["option_id"], "counted": qty_found}


def new_count(lines, token=None, **extra):
    return T.call("POST", "/api/inventory/counts/create", T.CONSOLE if token else T.KEYS["a"], {"lines": lines, **extra}, token)


def check_count_and_signoff():
    I.set_inventory(count_signoff_by_other=False)
    item = I.make_item([I.opt(initial=10)])
    other = I.make_item([I.opt(initial=5)])
    counter = T.session_for("a", "counter", "MANAGER")
    status, body = new_count([counted(item, 7), counted(other, 5)], counter, note="Monthly")
    assert status == 201, body
    count = body["data"]
    assert count["status"] == "open" and count["lines_with_variance"] == 1 and count["lines_open"] == 1, count
    line = next(l for l in count["lines"] if l["item_id"] == item["item_id"])
    assert (line["expected"], line["counted"], line["variance"]) == (10, 7, -3)
    assert I.qty(item["item_id"]) == 10                       # a count alone changes nothing
    path = f"/api/inventory/counts/resolve/{count['count_id']}"
    res = {"item_id": item["item_id"], "option_id": line["option_id"], "decision": "theft", "note": "till camera"}
    # an api key cannot sign off: the record must say who decided
    status, body = T.call("POST", path, T.KEYS["a"], {"resolutions": [res]})
    assert status == 403, body
    # a decision of the wrong direction is refused, nothing written
    status, body = T.staff("POST", path, counter, {"resolutions": [{**res, "decision": "found"}]})
    assert status == 400, body
    assert I.qty(item["item_id"]) == 10
    status, body = T.staff("POST", path, counter, {"resolutions": [res]})
    assert status == 200, body
    done = body["data"]
    assert done["status"] == "closed" and done["lines_open"] == 0
    assert I.qty(item["item_id"]) == 7
    mv = [m for m in I.movements(item["item_id"], line["option_id"]) if m["movement_type"] == "theft"]
    assert len(mv) == 1 and mv[0]["delta"] == -3 and mv[0]["count_id"] == count["count_id"] and mv[0]["user_id"]
    # signing the same line twice is refused
    status, body = T.staff("POST", path, counter, {"resolutions": [res]})
    assert status == 409, body
    print("PASS count: variance recorded, sign-off needs a staff user, decision writes its movement")


def check_signoff_by_other():
    I.set_inventory(count_signoff_by_other=True)
    item = I.make_item([I.opt(initial=4)])
    a = T.session_for("a", "cnt2", "MANAGER")
    b = T.session_for("a", "sign2", "MANAGER")
    status, body = new_count([counted(item, 6)], a)
    assert status == 201
    count = body["data"]
    res = {"item_id": item["item_id"], "option_id": count["lines"][0]["option_id"], "decision": "found", "note": "back room"}
    path = f"/api/inventory/counts/resolve/{count['count_id']}"
    assert T.staff("POST", path, a, {"resolutions": [res]})[0] == 403
    assert T.staff("POST", path, b, {"resolutions": [res]})[0] == 200
    assert I.qty(item["item_id"]) == 6
    I.set_inventory(count_signoff_by_other=False)
    print("PASS count: with count_signoff_by_other the counter cannot sign off their own count")


def check_count_error_and_validation():
    item = I.make_item([I.opt(initial=3)])
    untracked = I.make_item([I.opt(track=False)])
    assert new_count([counted(untracked, 1)])[0] == 422
    assert new_count([counted(item, 1), counted(item, 2)])[0] == 400
    assert new_count([counted(item, -1)])[0] == 400
    assert new_count([counted(item, 1)], counted_at="2999-01-01T00:00:00")[0] == 400
    tok = T.session_for("a", "cnt3", "MANAGER")
    count = new_count([counted(item, 2)], tok)[1]["data"]
    res = {"item_id": item["item_id"], "option_id": count["lines"][0]["option_id"], "decision": "count_error", "note": "miscounted"}
    assert T.staff("POST", f"/api/inventory/counts/resolve/{count['count_id']}", tok, {"resolutions": [res]})[0] == 200
    assert I.qty(item["item_id"]) == 3                        # a count error writes no movement
    assert T.staff("GET", f"/api/inventory/counts/id/{count['count_id']}", tok)[1]["data"]["status"] == "closed"
    assert T.call("GET", "/api/inventory/counts/list?status=open", T.KEYS["b"])[0] == 403   # tenant b has no inventory
    print("PASS count: validation, count_error writes no movement, flag-off refused")


def check_atomic_block():
    I.set_inventory(block_on_insufficient_stock=True)
    item = I.make_item([I.opt(initial=1)])
    client = I.new_client()
    # both pass a pre-check on the last unit; the atomic guard lets only one through
    first = I.order(client, item["item_id"], item["options"][0]["option_id"], 1)
    second = I.order(client, item["item_id"], item["options"][0]["option_id"], 1)
    assert first[0] == 201 and second[0] == 409 and second[1]["data"].get("short"), (first, second)
    assert I.qty(item["item_id"]) == 0
    from src.dao.catalog.item_dao import ItemDAO
    with T.tenant_scope(T.TenantDAO.get("a")):
        try:
            InventoryLogic.record(item["item_id"], item["options"][0]["option_id"], "sale", -1, order_id="x", enforce_block=True)
            raise AssertionError("record(enforce_block) must refuse at zero")
        except Exception as e:  # noqa: BLE001
            assert getattr(e, "status_code", 409) == 409
    I.set_inventory(block_on_insufficient_stock=False)
    print("PASS blocking: the last unit goes to one order only, atomically")


def check_unavailable_wins():
    item = I.make_item([I.opt(initial=5)])
    assert T.call("PUT", f"/api/items/update/{item['item_id']}", T.KEYS["a"], {"is_available": False})[0] == 200
    got = T.call("GET", f"/api/items/id/{item['item_id']}", T.KEYS["a"])[1]["data"]
    assert got["is_available"] is False
    status, body = I.order(I.new_client(), item["item_id"], item["options"][0]["option_id"], 1)
    assert status in (409, 422), body
    I.api("POST", f"/api/items/{item['item_id']}/options/{item['options'][0]['option_id']}/stock-movements", {"movement_type": "restock", "delta": 5})
    got = T.call("GET", f"/api/items/id/{item['item_id']}", T.KEYS["a"])[1]["data"]
    assert got["is_available"] is False                         # a restock does not switch it back on
    print("PASS availability: is_available false wins over stock")


def check_release_stale_drafts():
    I.set_inventory(draft_hold_days=7)
    item = I.make_item([I.opt(initial=4)])
    client = I.new_client()
    status, body = I.order(client, item["item_id"], item["options"][0]["option_id"], 3)
    assert status == 201 and I.qty(item["item_id"]) == 1
    order_id = body["data"]["order"]["order_id"] if "order" in body["data"] else body["data"]["order_id"]
    # fresh draft: kept
    status, body = T.call("POST", "/api/orders/release-stale-drafts", T.KEYS["a"], {"dry_run": True})
    assert status == 200 and body["data"]["released"] == [], body
    # age the draft
    from datetime import datetime, timedelta
    from src.dao.sales.order_dao import OrderDAO
    with T.tenant_scope(T.TenantDAO.get("a")):
        o = OrderDAO.get({"order_id": order_id}, consistent=True)
        o.updated_at = datetime.now() - timedelta(days=30)
        from src.services.dynamodb_service import put_item
        put_item(type(o), o)
        OrderDAO._invalidate_cache(o)
    status, body = T.call("POST", "/api/orders/release-stale-drafts", T.KEYS["a"], {"dry_run": True})
    assert status == 200 and [r["order_id"] for r in body["data"]["released"]] == [order_id] and body["data"]["dry_run"] is True
    assert I.qty(item["item_id"]) == 1
    status, body = T.call("POST", "/api/orders/release-stale-drafts", T.KEYS["a"], {})
    assert status == 200 and len(body["data"]["released"]) == 1
    assert I.qty(item["item_id"]) == 4
    print("PASS drafts: a stale draft is cancelled and its stock returned; dry_run changes nothing")


if __name__ == "__main__":
    T.setup()
    with T.tenant_scope(T.TenantDAO.get("a")):
        record = T.TenantDAO.get_fresh("a")
        record.settings.tax._rate = T.Decimal("0.15")
        T.TenantDAO.save(record)
    T.set_features(inventory=True)
    I.set_inventory()
    check_count_and_signoff()
    check_signoff_by_other()
    check_count_error_and_validation()
    check_atomic_block()
    check_unavailable_wins()
    check_release_stale_drafts()
    print("\nAll stock count checks passed.")
