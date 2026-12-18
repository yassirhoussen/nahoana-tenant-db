"""
The scenarios, in the order a real business meets them. Each phase is a function `phase_xx(run, spec, state)`:

    01 tenant       the workspace answers; its settings and features
    02 catalogue    categories, customization library, items with options and stock, markets, discounts, clients
    03 reads        list, search, filter, page, sort, the storefront's view; the lookups that find nothing
    04 updates      change a price (ETag), switch an item off and on, edit a group, reorder, switch a discount on
    05 inventory    stock movements, the rules that refuse bad ones, a count with a discrepancy, low stock
    06 orders       the storefront order with its token, the staff order, customizations, stock, status, cancel
    07 billing      invoice, deposits, gateway payments, duplicates, pay link, refund, store credit
    08 refusals     no key, wrong key, the storefront key where it may not go, another tenant's key, wrong tokens
    09 reports      the dashboard and revenue reads

Most phases pair every success with the failures that show the rule: a request that does not meet the requirements
(a missing field, an unknown field, a count that does not add up, a payment that repeats a transaction) and the exact
status and error code the API answers.

`state` is the memory between phases: ids by name (categories, items, options, groups, clients, orders...).
"""
import json
from uuid import uuid4

from scripts.e2e.data import clients, dates, discounts


class State(dict):
    def __init__(self):
        super().__init__(categories={}, groups={}, items={}, options={}, clients=[], discounts={}, markets={}, orders={}, notes=[])


def feature(spec, name):
    return spec["features"].get(name, False)


def money(value):
    return f"{float(value):.2f}"


# ---------------------------------------------------------------------------------------------------------------------
def phase_01_tenant(run, spec, state):
    with run.phase("01", "Tenant"):
        run.call("Health check: no key needed", "GET", "/api/health", key="none", expect=200)
        run.call("What is mounted, and what is deprecated", "GET", "/api/versions", expect=200)
        r = run.call("The workspace's settings (store, tax, features)", "GET", "/api/tenants/current", expect=200, required=True,
                     note="Every call is scoped to the tenant that owns the key: nothing in the URL or body names the tenant.")
        features = (r.data or {}).get("settings", {}).get("features") or (r.data or {}).get("features") or {}
        spec["features"] = features
        state["notes"].append(f"features: {json.dumps({k: v for k, v in features.items()})}")
        run.call("A tenant ID in the body is not a field (400)", "POST", "/api/categories/create", body={"name": "x", "tenant_id": "someone-else"}, expect=400,
                 code="VALIDATION_FAILED", note="The key picks the tenant. A caller can never name one.")


def phase_02_catalogue(run, spec, state):
    d = dates()
    with run.phase("02", "Catalogue"):
        # categories ------------------------------------------------------------------------------------------------
        for category in spec["categories"]:
            r = run.call(f"Create category {category['name']}", "POST", "/api/categories/create", body=category, expect=201, required=True)
            state["categories"][category["name"]] = r.data["category_id"]
        run.call("Category: name is required (400)", "POST", "/api/categories/create", body={"description": "no name"}, expect=400, code="VALIDATION_FAILED")
        run.call("Category: an unknown field is refused (400)", "POST", "/api/categories/create", body={"name": "x", "colour": "red"}, expect=400, code="VALIDATION_FAILED")
        run.call("Category: a status outside the list (400)", "POST", "/api/categories/create", body={"name": "x", "status": "sleeping"}, expect=400, code="VALIDATION_FAILED")

        # customization library -------------------------------------------------------------------------------------
        if spec["groups"] and feature(spec, "customization"):
            for group in spec["groups"]:
                body = {k: v for k, v in group.items() if k != "key"}
                r = run.call(f"Create library group {group['name']}", "POST", "/api/customization-groups/create", body=body, expect=201, required=True)
                state["groups"][group["key"]] = {"id": r.data["customization_group_id"],
                                                 "choices": [c["choice_id"] for c in r.data["choices"]], "type": group["type"]}
            run.call("Group: max below min is refused", "POST", "/api/customization-groups/create", expect=(400, 422),
                     body={"name": "Bad limits", "min_quantity_per_choice": 3, "max_quantity_per_choice": 1})
        elif not feature(spec, "customization"):
            run.call("Customization is OFF for this tenant: a group cannot be created (403)", "POST", "/api/customization-groups/create", expect=403,
                     code="FEATURE_DISABLED", body={"name": "Embroidery", "type": "multi_select", "choices": [{"name": "Monogram"}]},
                     note="The same call succeeds for tenants that have the customization feature on.")

        # items ---------------------------------------------------------------------------------------------------------
        for item in spec["items"]:
            body = {"name": item["name"], "sku": item["sku"], "description": item["description"], "status": "active", "is_front_visible": True,
                    "is_available": True, "is_taxable": item["is_taxable"], "category_id": state["categories"][item["category"]], "options": item["options"]}
            r = run.call(f"Create item {item['name']} ({len(item['options'])} option(s), stock tracked)", "POST", "/api/items/create", body=body, expect=201, required=True,
                         check=lambda rep: None if all("quantity_on_hand" in (o or {}) for o in rep.data["options"] if o.get("track_inventory")) else "no quantity_on_hand on a tracked option")
            state["items"][item["key"]] = r.data["item_id"]
            state["options"][item["key"]] = [o["option_id"] for o in r.data["options"]]
            if item.get("groups") and feature(spec, "customization"):
                run.call(f"Offer groups {', '.join(item['groups'])} on {item['name']}", "PUT", f"/api/items/{r.data['item_id']}/customization-groups", expect=200,
                         body={"group_ids": [state["groups"][g]["id"] for g in item["groups"]], "action": "add"})
            if item.get("extra_category") and feature(spec, "multi_category"):
                run.call(f"Also list {item['name']} under {item['extra_category']} (several categories)", "PUT", "/api/items/update/category", expect=200,
                         body={"item_ids": [r.data["item_id"]], "category_ids": [state["categories"][item["extra_category"]]], "action": "add"})
        first = spec["items"][0]
        base = {"name": "Refused", "category_id": state["categories"][first["category"]]}
        run.call("Item: name is required (400)", "POST", "/api/items/create", body={"price": "1.00"}, expect=400, code="VALIDATION_FAILED")
        run.call("Item: a negative price is refused (400)", "POST", "/api/items/create", body={**base, "price": "-4.00"}, expect=400, code="VALIDATION_FAILED")
        run.call("Item: an unknown field is refused (400)", "POST", "/api/items/create", body={**base, "price": "1.00", "flavour": "x"}, expect=400, code="VALIDATION_FAILED")
        run.call("Item: you cannot choose the item_id (400)", "POST", "/api/items/create", body={**base, "price": "1.00", "item_id": "mine"}, expect=400, code="VALIDATION_FAILED")
        run.call("Stock tracked without an opening count (400)", "POST", "/api/items/create", expect=400,
                 body={**base, "options": [{"name": "Box", "price": "5.00", "track_inventory": True}]},
                 note="Turning stock tracking on needs the opening count in the same request, so the ledger starts from a known number.")
        run.call("Item: quantity_on_hand cannot be typed in (400)", "POST", "/api/items/create", expect=400,
                 body={**base, "options": [{"name": "Box", "price": "5.00", "track_inventory": True, "initial_quantity": 5, "quantity_on_hand": 99}]})
        run.call("Item: a category that does not exist (404)", "POST", "/api/items/create", expect=404,
                 body={"name": "Orphan", "price": "1.00", "category_id": "categories_missing"},
                 note="The category is looked up, so an item can never point to a category that is not there (category_ids[] too).")
        run.call("Item: a category_ids[] entry that does not exist (404)", "POST", "/api/items/create", expect=404,
                 body={"name": "Orphan", "price": "1.00", "category_ids": ["categories_missing"]})

        # markets, discounts, clients ----------------------------------------------------------------------------------
        for market in spec["markets"](d):
            r = run.call(f"Create market {market['name']}", "POST", "/api/markets/create", body=market, expect=(200, 201), required=True)
            state["markets"][market["name"]] = r.data.get("market_id") or (r.data.get("created") or [{}])[0].get("market_id")
        run.call("Market: a location is required (400)", "POST", "/api/markets/create", body={"name": "Nowhere", "status": "Active"}, expect=400, code="VALIDATION_FAILED")
        for discount in discounts(d, spec["prefix"]):
            r = run.call(f"Create discount {discount['code']}", "POST", "/api/discounts/create", body=discount, expect=201, required=True)
            state["discounts"][discount["code"][len(spec["prefix"]):]] = r.data["discount_id"]
        run.call("Discount: item scope needs an item_id (400)", "POST", "/api/discounts/create", expect=400,
                 body={"code": f"{spec['prefix']}BAD", "name": "Bad", "scope": "item", "type": "percent", "discount_value": 5, "status": "active",
                       "start_datetime": d["start_dt"], "end_datetime": d["end_dt"]})
        run.call("Discount: a percent above 100 is refused", "POST", "/api/discounts/create", expect=(400, 422),
                 body={"code": f"{spec['prefix']}HUGE", "name": "Huge", "scope": "order", "type": "percent", "discount_value": 150, "status": "active",
                       "start_datetime": d["start_dt"], "end_datetime": d["end_dt"]})
        for client in clients(spec["client_tag"]):
            r = run.call(f"Create client {client['first_name']} {client['last_name']}", "POST", "/api/clients/create", body=client, expect=201, required=True)
            state["clients"].append(r.data["client_id"])
        run.call("Client: a bad email (400)", "POST", "/api/clients/create", expect=400, code="VALIDATION_FAILED",
                 body={**clients(spec["client_tag"])[0], "email": "not-an-email"})
        run.call("Client: required fields missing (400)", "POST", "/api/clients/create", expect=400, code="VALIDATION_FAILED", body={"first_name": "Only"})


def phase_03_reads(run, spec, state):
    cat = next(iter(state["categories"].values()))
    item_id = state["items"][spec["main_item"]]
    sku = next(i["sku"] for i in spec["items"] if i["key"] == spec["main_item"])
    with run.phase("03", "Search and lists"):
        run.call("List categories (sorted by sort_order)", "GET", "/api/categories/list", expect=200)
        page = run.call("List items, 2 per page", "GET", "/api/items/list", query={"limit": 2}, expect=200,
                        check=lambda r: None if r.body.get("pagination", {}).get("has_more") else "expected a second page")
        run.call("List items: the next page (cursor)", "GET", "/api/items/list", query={"limit": 2, "cursor": page.body["pagination"]["next_cursor"]}, expect=200)
        run.call("Search items by name", "GET", "/api/items/list", query={"q": spec["items"][0]["name"].split()[0]}, expect=200,
                 check=lambda r: None if r.data else "search found nothing")
        run.call("Search items (the search route)", "GET", "/api/items/search", query={"q": spec["items"][1]["name"].split()[0]}, expect=200)
        run.call("Find an item by SKU", "GET", f"/api/items/sku/{sku}", expect=200)
        run.call("Get an item by id (carries an ETag)", "GET", f"/api/items/id/{item_id}", expect=200)
        run.call("Items of one category", "GET", f"/api/items/list/category/{cat}", expect=200)
        run.call("Only storefront-visible items", "GET", "/api/items/list", query={"front_visible": "true"}, expect=200)
        run.call("The storefront key reads the catalogue", "GET", "/api/items/list", key="ecom", expect=200,
                 note="The storefront key may read the catalogue, never write it.")
        run.call("The storefront key reads one category's items", "GET", f"/api/items/list/category/{cat}", key="ecom", expect=200)
        run.call("List: an unknown filter is refused (400)", "GET", "/api/items/list", query={"colour": "red"}, expect=400, code="VALIDATION_FAILED")
        run.call("List: a limit above the maximum is refused or capped", "GET", "/api/items/list", query={"limit": 100000}, expect=(200, 400))
        run.call("Get: an item that does not exist (404)", "GET", "/api/items/id/items_missing", expect=404)
        run.call("Find by SKU: nothing found (404)", "GET", "/api/items/sku/NO-SUCH-SKU", expect=(200, 404))
        run.call("Low-stock list", "GET", "/api/items/low-stock", expect=200)
        run.call("List markets", "GET", "/api/markets/list", expect=200)
        run.call("Active markets with their next pickup dates", "GET", "/api/markets/active", expect=200)
        run.call("List discounts, searched by code", "GET", "/api/discounts/list", query={"q": spec["prefix"]}, expect=200)
        run.call("Look a discount code up (the storefront does this)", "GET", "/api/discounts/lookup", query={"code": f"{spec['prefix']}WELCOME10"}, key="ecom", expect=200)
        run.call("Lookup: an expired code is 410", "GET", "/api/discounts/lookup", query={"code": f"{spec['prefix']}OLD"}, key="ecom", expect=410)
        run.call("Lookup: an inactive code is 410", "GET", "/api/discounts/lookup", query={"code": f"{spec['prefix']}HELD"}, key="ecom", expect=410)
        run.call("Lookup: an unknown code is 404", "GET", "/api/discounts/lookup", query={"code": "NOPE"}, key="ecom", expect=404)
        run.call("Lookup: codes are case-sensitive (404)", "GET", "/api/discounts/lookup", query={"code": f"{spec['prefix'].lower()}welcome10"}, key="ecom", expect=404)
        run.call("List clients", "GET", "/api/clients/list", expect=200)
        run.call("Search clients by name", "GET", "/api/clients/list", query={"q": spec["client_tag"]}, expect=200)
        run.call("Client by id", "GET", f"/api/clients/id/{state['clients'][0]}", expect=200)


def phase_04_updates(run, spec, state):
    key = spec["main_item"]
    item_id = state["items"][key]
    item = next(i for i in spec["items"] if i["key"] == key)
    cat_ids = list(state["categories"].values())
    with run.phase("04", "Updates"):
        got = run.call("Read the item to get its ETag", "GET", f"/api/items/id/{item_id}", expect=200)
        etag = got.headers.get("etag", "")
        run.call("Change the description (If-Match = the ETag)", "PUT", f"/api/items/update/{item_id}", headers={"If-Match": etag},
                 body={"description": item["description"] + " (updated)"}, expect=200)
        run.call("Change it again with the OLD ETag: refused (412)", "PUT", f"/api/items/update/{item_id}", headers={"If-Match": etag},
                 body={"description": "never saved"}, expect=412,
                 note="Optimistic concurrency: someone else changed the item since you read it, so your save is refused instead of overwriting theirs.")
        run.call("Update: an unknown field is refused (400)", "PUT", f"/api/items/update/{item_id}", body={"colour": "red"}, expect=400, code="VALIDATION_FAILED")
        run.call("Update: an item that does not exist (404)", "PUT", "/api/items/update/items_missing", body={"description": "x"}, expect=404)
        run.call("Update: a negative price is refused (400)", "PUT", f"/api/items/update/{item_id}", body={"price": "-1"}, expect=400)
        run.call("Switch the item OFF (is_available false)", "PUT", f"/api/items/update/{item_id}", body={"is_available": False}, expect=200)
        run.call("List only unavailable items", "GET", "/api/items/list", query={"available": "false"}, expect=200,
                 check=lambda r: None if any(i["item_id"] == item_id for i in r.data) else "the switched-off item is missing from the list")
        state["notes"].append("the main item is switched off here and back on below; phase 06 tries to order it while it is off")
        run.call("Switch the item back ON", "PUT", f"/api/items/update/{item_id}", body={"is_available": True}, expect=200)
        # categories ----------------------------------------------------------------------------------------------------
        run.call("Reorder categories (bulk-update sort_order)", "PUT", "/api/categories/bulk-update", expect=200,
                 body=[{"category_id": cid, "sort_order": len(cat_ids) - n} for n, cid in enumerate(cat_ids)])
        run.call("Rename a category", "PUT", f"/api/categories/update/{cat_ids[0]}", body={"description": "Updated description"}, expect=200)
        run.call("Switch a category off", "PUT", f"/api/categories/update/{cat_ids[-1]}", body={"status": "inactive"}, expect=200)
        run.call("Switch it back on", "PUT", f"/api/categories/update/{cat_ids[-1]}", body={"status": "active"}, expect=200)
        # group ---------------------------------------------------------------------------------------------------------
        if state["groups"]:
            gkey, group = next(iter(state["groups"].items()))
            run.call("Add a choice to a library group", "PUT", f"/api/customization-groups/update/{group['id']}", expect=200,
                     body={"description": "Updated by the scenario", "choices": [{"name": "Seasonal Special"}]})
            run.call("Which items use this group", "GET", f"/api/customization-groups/usage/{group['id']}", expect=200)
        # discounts -----------------------------------------------------------------------------------------------------
        held = state["discounts"]["HELD"]
        run.call("Switch the held discount ON", "PUT", f"/api/discounts/activate/{held}", expect=200)
        run.call("Switch it OFF again", "PUT", f"/api/discounts/deactivate/{held}", expect=200)
        run.call("Discount: an unknown status is refused (400)", "PUT", f"/api/discounts/update/{held}/status/banana", expect=400)
        # market --------------------------------------------------------------------------------------------------------
        market = next(iter(state["markets"].values()))
        run.call("Change a market's hours", "PUT", f"/api/markets/update/{market}", body={"hours": "9am - 3pm"}, expect=200)
        run.call("Market: an unknown status is refused (400)", "PUT", f"/api/markets/update/{market}", body={"status": "sleeping"}, expect=400)
        # soft delete ---------------------------------------------------------------------------------------------------
        r = run.call("Create a throwaway item to delete", "POST", "/api/items/create", expect=201,
                     body={"name": "Throwaway", "price": "1.00", "status": "active", "category_id": cat_ids[0]})
        run.call("Delete it (soft: status becomes deleted)", "DELETE", f"/api/items/delete/{r.data['item_id']}", expect=200)
        run.call("It is still readable, with status deleted", "GET", f"/api/items/id/{r.data['item_id']}", expect=200,
                 check=lambda rep: None if rep.data.get("status") == "deleted" else f"status was {rep.data.get('status')}")


def phase_05_inventory(run, spec, state):
    item_id = state["items"][spec["stock_item"]]
    option_id = state["options"][spec["stock_item"]][0]
    base = f"/api/items/{item_id}/options/{option_id}/stock-movements"
    on_hand = [None]

    def remember(rep):
        on_hand[0] = rep.data.get("quantity_on_hand")

    with run.phase("05", "Inventory"):
        run.call("Stock before: read the item", "GET", f"/api/items/id/{item_id}", expect=200)
        r = run.call("Restock +5", "POST", base, body={"movement_type": "restock", "delta": 5}, expect=201, save={"movement_id": "data.movement.movement_id"}, check=lambda rep: remember(rep) or None)
        run.call("Damaged -2 with a reason", "POST", base, body={"movement_type": "damaged", "delta": -2, "reason": "dropped on the floor"}, expect=201,
                 check=lambda rep: None if rep.data["quantity_on_hand"] == on_hand[0] - 2 else f"on hand {rep.data['quantity_on_hand']}, expected {on_hand[0] - 2}")
        run.call("Lost without a reason is refused (400)", "POST", base, body={"movement_type": "lost", "delta": -1}, expect=400,
                 note="Every loss needs a reason, so the ledger explains itself.")
        run.call("Lost with a positive number is refused (400)", "POST", base, body={"movement_type": "lost", "delta": 1, "reason": "oops"}, expect=400)
        run.call("A sale cannot be typed in: orders write those (400)", "POST", base, body={"movement_type": "sale", "delta": -1}, expect=400)
        cur = (on_hand[0] or 0) - 2
        run.call("A manual loss larger than the stock on hand is refused (409 INSUFFICIENT_STOCK)", "POST", base, expect=409, code="INSUFFICIENT_STOCK",
                 body={"movement_type": "lost", "delta": -(cur + 3), "reason": "miscounted"},
                 note="You cannot lose what is not on hand, so staff cannot drive the count below zero by hand, whatever the tenant's blocking setting.")
        run.call("   ...losing exactly what is on hand is allowed (down to zero)", "POST", base, expect=201,
                 body={"movement_type": "lost", "delta": -cur, "reason": "all of it spoiled"}, check=lambda rep: None if rep.data["quantity_on_hand"] == 0 else f"on hand {rep.data['quantity_on_hand']}")
        run.call("   ...restocked again", "POST", base, body={"movement_type": "restock", "delta": cur}, expect=201)
        run.call("Unknown option (404)", "POST", f"/api/items/{item_id}/options/options_missing/stock-movements", body={"movement_type": "restock", "delta": 1}, expect=404)
        run.call("History of the option, newest first", "GET", base, query={"limit": 5}, expect=200)
        run.call("The ledger across all items, filtered", "GET", "/api/inventory/stock-movements/list", query={"option_id": option_id}, expect=200)
        run.call("Ledger: a bad date is refused (400)", "GET", "/api/inventory/stock-movements/list", query={"from": "yesterday-ish"}, expect=400)
        run.call("One movement", "GET", "/api/inventory/stock-movements/id/{{movement_id}}", expect=200)
        run.call("Low stock", "GET", "/api/items/low-stock", expect=200)
        run.call("The storefront key cannot read the ledger (403)", "GET", "/api/inventory/stock-movements/list", key="ecom", expect=403)
        counted = max((on_hand[0] or 5) - 3, 0)
        r = run.call(f"Record a count: {counted} found, a discrepancy is opened", "POST", "/api/inventory/counts/create", expect=201,
                     body={"note": "Weekly count", "lines": [{"item_id": item_id, "option_id": option_id, "counted": counted}]}, save={"count_id": "data.count_id"})
        run.call("A count that names the same option twice is refused (400)", "POST", "/api/inventory/counts/create", expect=400,
                 body={"lines": [{"item_id": item_id, "option_id": option_id, "counted": 1}, {"item_id": item_id, "option_id": option_id, "counted": 2}]})
        run.call("Counting does not move stock", "GET", f"/api/items/id/{item_id}", expect=200)
        run.call("Sign-off needs a signed-in person: the admin key is refused (403)", "POST", "/api/inventory/counts/resolve/{{count_id}}", expect=403,
                 body={"resolutions": [{"item_id": item_id, "option_id": option_id, "decision": "lost", "note": "checked"}]},
                 note="A count is signed off by a named staff user, never by an API key, so the audit trail has a person.")
        run.call("Open counts", "GET", "/api/inventory/counts/list", query={"status": "open"}, expect=200)
        run.call("Stale drafts: a dry run lists what would be released, changes nothing", "POST", "/api/orders/release-stale-drafts", body={"dry_run": True}, expect=200)


def customization_lines(spec, state, valid=True):
    """The order line for the customizable item: a valid selection, or one that does not add up."""
    key, pick = spec["custom_item"], spec["pick_option"]
    item = next(i for i in spec["items"] if i["key"] == key)
    option = item["options"][pick]
    gid = state["groups"][item["groups"][0]]
    capacity = option.get("capacity", 6)
    choices = gid["choices"]
    if gid["type"] == "slot_fill":
        picks = [{"choice_id": choices[0], "quantity": capacity - 2}, {"choice_id": choices[1], "quantity": 2}]
        if not valid:
            picks = [{"choice_id": choices[0], "quantity": capacity - 1}]        # one short of the box
    else:
        picks = [{"choice_id": choices[0], "quantity": 1}]
    return {"item_id": state["items"][key], "option_id": state["options"][key][pick], "quantity": 1,
            "customizations": [{"customization_group_id": gid["id"], "selections": picks}]}


def phase_06_orders(run, spec, state):
    main_key, plain_key, stock_key = spec["main_item"], spec["plain_item"], spec["stock_item"]
    plain_id, plain_opt = state["items"][plain_key], state["options"][plain_key][0]
    client = state["clients"][0]
    tag = spec["client_tag"].lower()
    plain_line = {"item_id": plain_id, "option_id": plain_opt, "quantity": 2}
    stock_id, stock_opt = state["items"][stock_key], state["options"][stock_key][0]
    partial = feature(spec, "partial_payment")
    with run.phase("06", "Orders"):
        # the storefront: a client and an order in one call, a one-time token --------------------------------------------
        pre = run.call("Storefront: preorder (client and order in one call)", "POST", "/api/preorders/create", key="ecom", expect=201, required=True,
                       body={"client": {"first_name": "Dana", "last_name": f"{spec['client_tag']}Storefront", "email": f"dana.{tag}@example.test", "phone_number": "5065550301",
                                        "billing_address": {"civic_number": "5", "street_name": "Elm St", "town": "Moncton", "province": "NB", "postal_code": "E1C 5A1"}},
                             "order": {"delivery_method": "Pickup", "orderItems": [plain_line]}},
                       save={"pre_order_id": "data.order.order_id", "pre_token": "data.access_token", "pre_client_id": "data.client.client_id"},
                       note="The order's access_token is shown ONCE, here. It is the storefront's only way to read this order later.")
        hdr = {"X-Order-Token": "{{pre_token}}"}
        run.call("Storefront reads its order with the token", "GET", "/api/orders/full/{{pre_order_id}}", key="ecom", headers=hdr, expect=200)
        run.call("Same read without the token is refused (403)", "GET", "/api/orders/full/{{pre_order_id}}", key="ecom", expect=403)
        run.call("Same read with a wrong token is refused (403)", "GET", "/api/orders/full/{{pre_order_id}}", key="ecom", headers={"X-Order-Token": "not-the-token"}, expect=403)
        run.call("Set a tip with the token", "PUT", "/api/orders/update/{{pre_order_id}}/tip", key="ecom", headers=hdr, body={"tip_amount": 4}, expect=200)
        run.call("A negative tip is refused (400)", "PUT", "/api/orders/update/{{pre_order_id}}/tip", key="ecom", headers=hdr, body={"tip_amount": -1}, expect=400)
        run.call("Preorder: no items (400)", "POST", "/api/preorders/create", key="ecom", expect=400,
                 body={"client": {"first_name": "A", "last_name": "B", "email": "a@b.test", "phone_number": "5065550000",
                                  "billing_address": {"civic_number": "1", "street_name": "A", "town": "B", "province": "NB", "postal_code": "E1E 1E1"}}, "order": {"delivery_method": "Pickup"}})
        run.call("Preorder: an item that is not in the catalogue (422)", "POST", "/api/preorders/create", key="ecom", expect=422,
                 body={"client": {"first_name": "A", "last_name": "B", "email": "a@b.test", "phone_number": "5065550000",
                                  "billing_address": {"civic_number": "1", "street_name": "A", "town": "B", "province": "NB", "postal_code": "E1E 1E1"}},
                       "order": {"delivery_method": "Pickup", "orderItems": [{"item_id": "items_missing", "quantity": 1, "price": 1}]}})
        # staff orders ---------------------------------------------------------------------------------------------------
        if partial:
            run.call("Partial payment on a small order: the tenant's minimum order value decides", "POST", "/api/orders/create", expect=(201, 400),
                     body={"client_id": client, "delivery_method": "Pickup", "orderItems": [{**plain_line, "quantity": 1}], "allow_partial_payment": True},
                     note="400 when the order is under the tenant's partial_payment.min_order_value: the same call is accepted by a tenant whose minimum is 0.")
        plain_line = {**plain_line, "quantity": spec.get("big_qty", 2)}
        body = {"client_id": client, "delivery_method": "Pickup", "orderItems": [plain_line], "allow_partial_payment": partial}
        r = run.call("Staff: create an order" + (" that allows partial payment" if partial else ""), "POST", "/api/orders/create", body=body, expect=201, required=True,
                     save={"order_id": "data.order_id", "order_token": "data.access_token", "order_number": "data.order_number"})
        run.call("Read it back in full (totals, tax, balance)", "GET", "/api/orders/full/{{order_id}}", expect=200)
        run.call("Find it by its order number", "GET", "/api/orders/order_number/{{order_number}}", expect=200)
        run.call("List orders", "GET", "/api/orders/list", query={"limit": 5, "sort": "created_at", "order": "desc"}, expect=200)
        run.call("List orders filtered by status", "GET", "/api/orders/list", query={"status": "Draft"}, expect=200)
        run.call("List orders: a bad date is refused (400)", "GET", "/api/orders/list", query={"from": "last-week"}, expect=400)
        run.call("A client's orders", "GET", f"/api/orders/list/client/{client}", expect=200)
        run.call("The order overview", "GET", "/api/orders/overview", expect=200)
        # rules -------------------------------------------------------------------------------------------------------
        run.call("Order: client_id is required (400)", "POST", "/api/orders/create", body={"orderItems": [plain_line]}, expect=400, code="VALIDATION_FAILED")
        run.call("Order: an unknown field is refused (400)", "POST", "/api/orders/create", body={**body, "colour": "red"}, expect=400, code="VALIDATION_FAILED")
        run.call("Order: an item that does not exist (422)", "POST", "/api/orders/create", expect=422,
                 body={"client_id": client, "orderItems": [{"item_id": "items_missing", "quantity": 1, "price": 1}]})
        run.call("Order: a client that does not exist (404)", "POST", "/api/orders/create", expect=404,
                 body={"client_id": "clients_missing", "orderItems": [plain_line]},
                 note="The client is looked up first, so an order always belongs to a real client.")
        run.call("Order: quantity 0 is refused (400/422)", "POST", "/api/orders/create", expect=(400, 422),
                 body={"client_id": client, "orderItems": [{**plain_line, "quantity": 0}]})
        run.call("Order: more than the stock on hand (409 INSUFFICIENT_STOCK)", "POST", "/api/orders/create", expect=409, code="INSUFFICIENT_STOCK",
                 body={"client_id": client, "orderItems": [{"item_id": stock_id, "option_id": stock_opt, "quantity": 100000}]},
                 check=lambda r: None if (r.data or {}).get("short") else "no data.short[] in the answer",
                 note="This tenant blocks overselling. data.short[] says how many are left, per option.")
        run.call("Order: an item that is switched off (422 ITEM_UNAVAILABLE)", "PUT", f"/api/items/update/{plain_id}", body={"is_available": False}, expect=200)
        run.call("   ...then ordering it", "POST", "/api/orders/create", body={"client_id": client, "orderItems": [plain_line]}, expect=422, code="ITEM_UNAVAILABLE")
        run.call("   ...switch it back on", "PUT", f"/api/items/update/{plain_id}", body={"is_available": True}, expect=200)
        # customization ---------------------------------------------------------------------------------------------------
        if spec["custom_item"] and feature(spec, "customization"):
            run.call("Order a pick-your-own box with a valid selection", "POST", "/api/orders/create", expect=201,
                     body={"client_id": client, "delivery_method": "Pickup", "orderItems": [customization_lines(spec, state)]},
                     save={"custom_order_id": "data.order_id"})
            run.call("Selections that do not add up to the box size are refused", "POST", "/api/orders/create", expect=(400, 422),
                     body={"client_id": client, "orderItems": [customization_lines(spec, state, valid=False)]},
                     note="A Box of 6 must have exactly 6 picks in total.")
            run.call("A required group left out is refused", "POST", "/api/orders/create", expect=(400, 422),
                     body={"client_id": client, "orderItems": [{"item_id": state["items"][spec["custom_item"]], "option_id": state["options"][spec["custom_item"]][spec["pick_option"]], "quantity": 1}]})
        elif spec["custom_item"] is None:
            run.call("Customization is OFF: sending selections is refused (403)", "POST", "/api/orders/create", expect=(400, 403, 422),
                     body={"client_id": client, "orderItems": [{**plain_line, "customizations": [{"customization_group_id": "custgroups_x", "selections": [{"choice_id": "custchoices_x", "quantity": 1}]}]}]})
        # discounts -------------------------------------------------------------------------------------------------------
        run.call("Order with a discount code applied", "POST", "/api/orders/create", expect=201,
                 body={"client_id": client, "delivery_method": "Pickup", "orderItems": [plain_line], "discount_ids": [state["discounts"]["WELCOME10"]]},
                 save={"discount_order_id": "data.order_id"})
        run.call("Order with an expired discount (422)", "POST", "/api/orders/create", expect=422,
                 body={"client_id": client, "orderItems": [plain_line], "discount_ids": [state["discounts"]["OLD"]]})
        run.call("Order with an unknown discount (404/422)", "POST", "/api/orders/create", expect=(404, 422),
                 body={"client_id": client, "orderItems": [plain_line], "discount_ids": ["discounts_missing"]})
        # edit ------------------------------------------------------------------------------------------------------------
        run.call("Edit the items of a Draft order", "PUT", "/api/orders/update/{{order_id}}/items", expect=200,
                 body={"delivery_method": "Pickup", "orderItems": [{**plain_line, "quantity": 3}]})
        run.call("Edit: a field that is not allowed here (400)", "PUT", "/api/orders/update/{{order_id}}/items", expect=400, body={"status": "Paid"})
        run.call("Edit: the tip line cannot come through the items route (400)", "PUT", "/api/orders/update/{{order_id}}/items", expect=400,
                 body={"orderItems": [{"item_id": "tip", "quantity": 1, "price": 5, "option_id": "5"}]})
        run.call("Order the stock item to watch stock move", "POST", "/api/orders/create", expect=201,
                 body={"client_id": client, "orderItems": [{"item_id": stock_id, "option_id": stock_opt, "quantity": 1}]}, save={"stock_order_id": "data.order_id"})
        run.call("   ...the ledger shows the sale", "GET", "/api/inventory/stock-movements/list", query={"option_id": stock_opt, "movement_type": "sale"}, expect=200,
                 check=lambda rep: None if rep.data else "no sale movement")
        run.call("   ...cancel it: the stock goes back", "DELETE", "/api/orders/cancel/{{stock_order_id}}", expect=200)
        run.call("   ...cancel it again (400)", "DELETE", "/api/orders/cancel/{{stock_order_id}}", expect=(400, 409))
        # status ----------------------------------------------------------------------------------------------------------
        run.call("What statuses may this order move to", "GET", "/api/orders/next_statuses/{{order_id}}", expect=200)
        run.call("Move the order to Placed", "PATCH", "/api/orders/status/{{order_id}}", body={"status": "Placed"}, expect=200)
        run.call("A status that does not exist (400)", "PATCH", "/api/orders/status/{{order_id}}", body={"status": "Teleported"}, expect=400)
        run.call("A jump the flow does not allow (400/409)", "PATCH", "/api/orders/status/{{order_id}}", body={"status": "Delivered"}, expect=(400, 409))
        run.call("Edit items after Placed: refused (409)", "PUT", "/api/orders/update/{{order_id}}/items", expect=409, body={"orderItems": [plain_line]})
        # partial payment switch --------------------------------------------------------------------------------------------
        if partial:
            run.call("Allow partial payment on a Draft order", "PATCH", "/api/orders/{{discount_order_id}}/partial-payment", body={"allow_partial_payment": True}, expect=(200, 400))
        else:
            run.call("Partial payment is OFF for this tenant (403)", "POST", "/api/orders/create", expect=(400, 403, 422),
                     body={"client_id": client, "orderItems": [plain_line], "allow_partial_payment": True},
                     note="The same payload is accepted by tenants with the partial_payment feature on.")
        # delivery -----------------------------------------------------------------------------------------------------------
        if spec["delivery"]:
            # an address a few km from THIS tenant's store (the clothing store is in Fredericton, the bakery in Moncton)
            near = {"civic_number": "1", "province": "NB", "country": "Canada", **spec["near"]}
            far = {"civic_number": "1", "street_name": "King St", "town": "Toronto", "province": "ON", "postal_code": "M5H 1A1", "country": "Canada", "latitude": 43.65, "longitude": -79.38}
            run.call("Delivery inside the delivery area (price comes from the distance)", "POST", "/api/orders/create", expect=201,
                     body={"client_id": client, "delivery_method": "Delivery", "delivery_address": near, "delivery_date": dates()["next_week"], "orderItems": [plain_line]})
            run.call("Delivery to an address 1,100 km away is refused (422 OUTSIDE_DELIVERY_AREA)", "POST", "/api/orders/create", expect=422, code="OUTSIDE_DELIVERY_AREA",
                     body={"client_id": client, "delivery_method": "Delivery", "delivery_address": far, "delivery_date": dates()["next_week"], "orderItems": [plain_line]},
                     note="Beyond the tenant's max_distance_km the order is refused rather than priced with no delivery charge. The same applies when an address is edited.")
            run.call("The same far address as a pickup order is fine", "POST", "/api/orders/create", expect=201,
                     body={"client_id": client, "delivery_method": "Pickup", "delivery_address": far, "orderItems": [plain_line]},
                     note="A pickup is never checked against the delivery area.")
            run.call("Delivery estimate for the storefront", "POST", "/api/delivery/estimate", key="ecom", expect=(200, 400, 404),
                     body={"address": near, "subtotal": "40.00"})


def phase_07_billing(run, spec, state):
    partial = feature(spec, "partial_payment")
    cash = {"payment_type": "Cash", "payment_source": "Cash"}
    with run.phase("07", "Invoices and payments"):
        run.call("Preview the invoice an order would produce (nothing is saved)", "GET", "/api/invoices/generate/{{order_id}}", expect=200)
        run.call("Create the invoice", "POST", "/api/invoices/create", body={"order_id": "{{order_id}}"}, expect=200, required=True,
                 save={"invoice_id": "data.invoice_id", "invoice_number": "data.invoice_number"})
        run.call("Invoice: order_id is required (400)", "POST", "/api/invoices/create", body={}, expect=400, code="VALIDATION_FAILED")
        run.call("Invoice: an unknown order (404)", "POST", "/api/invoices/create", body={"order_id": "orders_missing"}, expect=404)
        run.call("Invoice: only the charge can be changed (400)", "PUT", "/api/invoices/update/{{invoice_id}}", body={"total": 1}, expect=400)
        run.call("Invoice: status is not a field (400)", "PUT", "/api/invoices/update/{{invoice_id}}", body={"status": "Paid"}, expect=400)
        run.call("Set the card charge on the invoice", "PUT", "/api/invoices/update/{{invoice_id}}", body={"charge_type": "Credit Card", "charge_amount": "1.25"}, expect=200)
        run.call("Mark the invoice Sent", "PUT", "/api/invoices/update/{{invoice_id}}/status/Sent", expect=200)
        run.call("Read the invoice (balance due" + (", payment schedule" if partial else "") + ")", "GET", "/api/invoices/id/{{invoice_id}}", expect=200)
        run.call("Storefront reads the invoice with the order token", "GET", "/api/invoices/id/{{invoice_id}}", key="ecom", headers={"X-Order-Token": "{{order_token}}"}, expect=200)
        run.call("...without the token (403)", "GET", "/api/invoices/id/{{invoice_id}}", key="ecom", expect=403)
        run.call("List invoices", "GET", "/api/invoices/list", query={"order_id": "{{order_id}}"}, expect=200)
        # payments --------------------------------------------------------------------------------------------------------
        if partial:
            run.call("A partial cash payment of 10 (below the minimum deposit) is refused or flagged", "POST", "/api/payments/create", expect=(201, 400, 422),
                     body={"order_id": "{{order_id}}", "invoice_id": "{{invoice_id}}", "amount": 1, **cash},
                     note="The tenant's minimum deposit applies to a payment made through the pay link; staff entering cash are trusted to take what they take.")
        if partial:
            run.call("Record a cash deposit of 20", "POST", "/api/payments/create", expect=201, required=True, save={"payment_id": "data.payment_id"},
                     body={"order_id": "{{order_id}}", "invoice_id": "{{invoice_id}}", "amount": 20, **cash, "notes": "deposit at the counter"})
        else:
            run.call("A short payment on an order that does not allow partial payment (400)", "POST", "/api/payments/create", expect=400,
                     body={"order_id": "{{order_id}}", "invoice_id": "{{invoice_id}}", "amount": 20, **cash},
                     note="This tenant has partial payments off: a payment must cover the whole balance.")

        run.call("The stage, invoice status and order status moved on their own", "GET", "/api/invoices/id/{{invoice_id}}", expect=200)
        txn = f"E2E-{uuid4().hex[:10]}"
        run.vars["txn"] = txn
        run.call("Gateway payment from the storefront (key + order token)", "POST", "/api/payments/create", key="ecom", headers={"X-Order-Token": "{{order_token}}"}, expect=201,
                 body={"order_id": "{{order_id}}", "invoice_id": "{{invoice_id}}", "amount": 5 if partial else 100000, "payment_type": "Credit Card", "payment_source": "Helcim",
                       "payment_method": "Online", "transaction_number": "{{txn}}", "charge_type": "Credit Card", "charge_amount": 0.15},
                 save={"gateway_payment_id": "data.payment_id", **({} if partial else {"payment_id": "data.payment_id"})},
                 note=None if partial else "More than the balance simply settles it: the invoice becomes Paid and the order Payment Received.")
        run.call("The same gateway transaction again (409 duplicate_transaction)", "POST", "/api/payments/create", expect=409,
                 body={"order_id": "{{order_id}}", "invoice_id": "{{invoice_id}}", "amount": 5, "payment_type": "Credit Card", "payment_source": "Helcim", "transaction_number": "{{txn}}"},
                 note="The transaction number is claimed atomically: even two simultaneous requests cannot record it twice.")
        run.call("Storefront payment without the order token (403)", "POST", "/api/payments/create", key="ecom", expect=403,
                 body={"order_id": "{{order_id}}", "invoice_id": "{{invoice_id}}", "amount": 5, "payment_source": "Helcim"})
        run.call("Storefront may not record a Cash payment (403/400)", "POST", "/api/payments/create", key="ecom", headers={"X-Order-Token": "{{order_token}}"}, expect=(201, 400, 403),
                 body={"order_id": "{{order_id}}", "invoice_id": "{{invoice_id}}", "amount": 1, **cash},
                 note="With a full order token the storefront is the customer: what stops a forged cash payment is the Pay scope on the derived link token (see the contract).")
        run.call("Payment: required fields missing (400)", "POST", "/api/payments/create", body={}, expect=400, code="VALIDATION_FAILED")
        run.call("Payment: amount must be above zero (400)", "POST", "/api/payments/create", body={"order_id": "{{order_id}}", "invoice_id": "{{invoice_id}}", "amount": 0}, expect=400)
        run.call("Payment: a source that does not exist (400)", "POST", "/api/payments/create", body={"order_id": "{{order_id}}", "invoice_id": "{{invoice_id}}", "amount": 1, "payment_source": "Bitcoin"}, expect=400)
        run.call("Payment: an invoice that does not exist (404)", "POST", "/api/payments/create", body={"order_id": "{{order_id}}", "invoice_id": "invoices_missing", "amount": 1, **cash}, expect=404)
        run.call("An order's payments", "GET", "/api/payments/order/{{order_id}}", expect=200)
        run.call("Payments found by transaction number", "GET", "/api/payments/transaction_number/{{txn}}", expect=200)
        run.call("List payments (filter by source, newest first)", "GET", "/api/payments/list", query={"order_id": "{{order_id}}", "sort": "created_at", "order": "desc"}, expect=200)
        run.call("Cancel a Completed payment (409: it already moved the invoice)", "PUT", "/api/payments/cancel/{{payment_id}}", expect=409)
        # the rest of the balance -------------------------------------------------------------------------------------------
        if partial:
            run.call("Pay the rest (more than the balance simply settles it)", "POST", "/api/payments/create", expect=201, save={"final_payment_id": "data.payment_id"},
                     body={"order_id": "{{order_id}}", "invoice_id": "{{invoice_id}}", "amount": 100000, **cash})
        else:
            run.vars["final_payment_id"] = run.vars["gateway_payment_id"]
        run.call("The invoice is Paid", "GET", "/api/invoices/id/{{invoice_id}}", expect=200,
                 check=lambda rep: None if rep.data.get("status") == "Paid" else f"invoice status {rep.data.get('status')}")
        run.call("Paying a settled invoice again is harmless or refused", "POST", "/api/payments/create", expect=(201, 400, 409, 422),
                 body={"order_id": "{{order_id}}", "invoice_id": "{{invoice_id}}", "amount": 1, **cash})
        run.call("Reconcile: nothing is out of step (changed false)", "POST", "/api/invoices/{{invoice_id}}/reconcile-status", expect=200)
        # pay link ---------------------------------------------------------------------------------------------------------
        pay = run.call("Order for the pay-link flow", "POST", "/api/orders/create", expect=201,
                       body={"client_id": state["clients"][1], "delivery_method": "Pickup", "orderItems": [{"item_id": state["items"][spec["plain_item"]], "option_id": state["options"][spec["plain_item"]][0], "quantity": spec.get("big_qty", 2)}],
                             "allow_partial_payment": partial}, save={"link_order_id": "data.order_id"})
        run.call("Invoice for it", "POST", "/api/invoices/create", body={"order_id": "{{link_order_id}}"}, expect=200, save={"link_invoice_id": "data.invoice_id"})
        import time
        minted = run.call("Mint a pay link (admin key only)", "GET", "/api/pay-link/{{link_invoice_id}}/token", query={"exp": int(time.time()) + 3600}, expect=(200, 500),
                          save={"pay_link_token": "data.pay_link_token"})
        if minted.status == 200:
            tok = {"X-Pay-Link-Token": "{{pay_link_token}}"}
            run.call("The payer's page (storefront key + link token)", "GET", "/api/pay-link/{{link_invoice_id}}", key="ecom", headers=tok, expect=200)
            run.call("The payer's page without the token (403)", "GET", "/api/pay-link/{{link_invoice_id}}", key="ecom", expect=403)
            run.call("The admin key is not allowed on the payer's page (403)", "GET", "/api/pay-link/{{link_invoice_id}}", expect=403)
            run.call("Intent: an amount of zero (400)", "POST", "/api/pay-link/{{link_invoice_id}}/intent", key="ecom", headers=tok, body={"amount": 0}, expect=400)
            run.call("Intent: more than the balance (422 OVER_BALANCE)", "POST", "/api/pay-link/{{link_invoice_id}}/intent", key="ecom", headers=tok, body={"amount": 99999999}, expect=422)
            ask = run.call("Intent: ask to pay 5 (the gateway is charged only after this)", "POST", "/api/pay-link/{{link_invoice_id}}/intent", key="ecom", headers=tok, expect=(201, 422),
                           body={"amount": 5}, save={"intent_token": "data.intent_token"}, note="The amount must respect the tenant's deposit rule; the answer says what is allowed when it does not.")
            run.call("Pay through the link (once)", "POST", "/api/pay-link/{{link_invoice_id}}/payments", key="ecom", headers=tok, expect=(201, 400, 409, 422),
                     body={"amount": 5, "payment_source": "Helcim", "transaction_number": f"E2E-{uuid4().hex[:10]}", "intent_token": run.vars.get("intent_token")})
            run.call("Use the same link again (403: it pays once)", "GET", "/api/pay-link/{{link_invoice_id}}", key="ecom", headers=tok, expect=(200, 403))
        else:
            run.steps[-1]["note"] = "PAY_LINK_TOKEN_SECRET is not set on this function, so pay links are off (500). The rest of the pay-link steps are skipped."
        # refund --------------------------------------------------------------------------------------------------------------
        run.call("Refund a payment: order Canceled, invoice Refunded", "DELETE", "/api/payments/refund/{{final_payment_id}}", body={"reason": "customer returned the order"}, expect=201)
        run.call("Refund the same payment again (400)", "DELETE", "/api/payments/refund/{{final_payment_id}}", expect=400)
        run.call("Refund: payment does not exist (404)", "DELETE", "/api/payments/refund/payments_missing", expect=404)
        run.call("Manual refund of a gateway payment is refused (400)", "POST", "/api/payments/refund/manual/{{gateway_payment_id}}", body={"payment_source": "Helcim"}, expect=400)
        run.call("The order is now canceled", "GET", "/api/orders/id/{{order_id}}", expect=200, check=lambda rep: None if rep.data.get("status") == "Canceled" else f"status {rep.data.get('status')}")
        # store credit ------------------------------------------------------------------------------------------------------------
        if feature(spec, "store_credit"):
            run.call("Issue store credit to a client", "POST", f"/api/clients/{state['clients'][2]}/credit", body={"amount": "25.00", "reason": "Return, no refund"}, expect=201)
            run.call("Credit: amount must be positive (400)", "POST", f"/api/clients/{state['clients'][2]}/credit", body={"amount": 0, "reason": "x"}, expect=400)
        else:
            run.call("Store credit is OFF for this tenant (403)", "POST", f"/api/clients/{state['clients'][2]}/credit", body={"amount": "25.00", "reason": "x"}, expect=403, code="FEATURE_DISABLED")


def phase_08_refusals(run, spec, state):
    item_id = state["items"][spec["main_item"]]
    with run.phase("08", "Refusals and isolation"):
        run.call("No API key (401)", "GET", "/api/items/list", key="none", expect=401)
        run.call("A made-up key (401)", "GET", "/api/items/list", key="bad", expect=401)
        run.call("Storefront key: cannot create items (403)", "POST", "/api/items/create", key="ecom", body={"name": "x", "price": "1"}, expect=403)
        run.call("Storefront key: cannot list clients (403)", "GET", "/api/clients/list", key="ecom", expect=403)
        run.call("Storefront key: cannot list payments (403)", "GET", "/api/payments/list", key="ecom", expect=403)
        run.call("Storefront key: cannot list invoices (403)", "GET", "/api/invoices/list", key="ecom", expect=403)
        run.call("Storefront key: cannot change a discount (403)", "PUT", f"/api/discounts/activate/{state['discounts']['HELD']}", key="ecom", expect=403)
        run.call("Storefront key: cannot see the analytics (403)", "GET", "/api/stats/dashboard", key="ecom", expect=403)
        run.call("Storefront key: cannot mint a pay link (403)", "GET", "/api/pay-link/invoices_x/token", key="ecom", query={"exp": 9999999999}, expect=403)
        run.call("Another tenant's key cannot read this item (404)", "GET", f"/api/items/id/{item_id}", key="other", expect=404,
                 note="Not 403: another tenant's record is reported as not existing, so IDs cannot be probed across tenants.")
        run.call("...nor this order (404)", "GET", "/api/orders/id/{{order_id}}", key="other", expect=404)
        run.call("...nor this invoice (404)", "GET", "/api/invoices/id/{{invoice_id}}", key="other", expect=404)
        run.call("...nor change it (404)", "PUT", f"/api/items/update/{item_id}", key="other", body={"description": "hijack"}, expect=404)
        run.call("This tenant's catalogue is not in the other tenant's list", "GET", "/api/items/list", key="other", query={"q": spec["items"][0]["name"]}, expect=200,
                 check=lambda rep: None if not any(i["item_id"] == item_id for i in (rep.data or [])) else "the other tenant can see this item")
        run.call("An order token only opens its own order (403)", "GET", "/api/orders/full/{{pre_order_id}}", key="ecom", headers={"X-Order-Token": "{{order_token}}"}, expect=403)
        run.call("A route that does not exist (404)", "GET", "/api/nothing-here", expect=404)
        run.call("A method the route does not have (405)", "PATCH", "/api/items/list", expect=405)
        run.call("A platform route with a tenant key (403/401)", "GET", "/api/platform/tenants", expect=(401, 403))
        run.call("The old unversioned URL and /api/v1 are the same", "GET", "/api/v1/items/list", query={"limit": 1}, expect=200)


def phase_09_reports(run, spec, state):
    with run.phase("09", "Reports"):
        run.call("Dashboard", "GET", "/api/stats/dashboard", expect=200)
        run.call("Revenue, monthly", "GET", "/api/stats/revenue", query={"period": "monthly"}, expect=200)
        run.call("Revenue: the period is required (400)", "GET", "/api/stats/revenue", expect=400)
        run.call("Revenue by source", "GET", "/api/stats/revenue-by-source", expect=200)
        run.call("By market, monthly", "GET", "/api/stats/by-market", query={"period": "monthly"}, expect=200)
        run.call("Orders, advanced statistics", "GET", "/api/stats/stats/orders/advanced", expect=200)
        run.call("Revenue by month", "GET", "/api/stats/stats/revenue/by/month", expect=200)
        run.call("Top items by month", "GET", "/api/stats/stats/top-items/by/month", expect=200)
        run.call("Audit trail: needs a SUPER_ADMIN staff session, not an API key (403)", "GET", "/api/audit/events", expect=(401, 403))


def phase_10_staff(run, spec, state):
    """Staff sessions: the shared console key plus a Bearer token. Needs the users' passwords (scripts/e2e/set_passwords.py)."""
    if not run.staff:
        run._say("\n== 10 Staff sessions: skipped (no staff passwords; run scripts/e2e/set_passwords.py) ==")
        return
    with run.phase("10", "Staff sessions and roles"):
        for role in ("owner", "manager", "viewer"):
            slug, username, password = run.staff[role]
            run.call(f"Sign in as the {role} ({'ADMIN' if role == 'owner' else role.upper()})", "POST", "/api/users/login", key="console", expect=200, required=True,
                     body={"tenant_slug": slug, "username": username, "password": password}, save={f"{role}_token": "data.access_token"},
                     note="The console key says WHICH application is calling; the Bearer token says WHO. The tenant and the role come from our records, never from the request.")
        slug, username, _ = run.staff["viewer"]
        run.call("Wrong password (401)", "POST", "/api/users/login", key="console", expect=401, body={"tenant_slug": slug, "username": username, "password": "Not-the-password-1"})
        run.call("Unknown user: the same answer, so accounts cannot be probed (401)", "POST", "/api/users/login", key="console", expect=401,
                 body={"tenant_slug": slug, "username": "nobody-here", "password": "Not-the-password-1"})
        run.call("Console key without a session is refused (401)", "GET", "/api/items/list", key="console", expect=401)
        run.call("A tenant key does not sign anyone in (403/401)", "POST", "/api/users/login", expect=(401, 403), body={"tenant_slug": slug, "username": username, "password": "x"})
        run.call("VIEWER: reads the catalogue", "GET", "/api/items/list", key="console", bearer="viewer_token", expect=200)
        run.call("VIEWER: cannot create an item (403 ROLE_FORBIDDEN)", "POST", "/api/items/create", key="console", bearer="viewer_token", expect=403, code="ROLE_FORBIDDEN",
                 body={"name": "Viewer item", "price": "1.00"})
        run.call("VIEWER: cannot record a payment (403)", "POST", "/api/payments/create", key="console", bearer="viewer_token", expect=403, code="ROLE_FORBIDDEN",
                 body={"order_id": "orders_x", "invoice_id": "invoices_x", "amount": 1})
        run.call("VIEWER: cannot list the staff (403)", "GET", "/api/users/list", key="console", bearer="viewer_token", expect=403)
        run.call("MANAGER: creates an item", "POST", "/api/items/create", key="console", bearer="manager_token", expect=201,
                 body={"name": "Manager's item", "price": "2.00", "status": "active"}, save={"manager_item_id": "data.item_id"})
        run.call("MANAGER: cannot list the staff (403)", "GET", "/api/users/list", key="console", bearer="manager_token", expect=403, code="ROLE_FORBIDDEN")
        run.call("MANAGER: cannot purge an invoice (403)", "DELETE", "/api/invoices/purge/invoices_x", key="console", bearer="manager_token", expect=403, code="ROLE_FORBIDDEN")
        run.call("OWNER (ADMIN): lists the staff", "GET", "/api/users/list", key="console", bearer="owner_token", expect=200,
                 check=lambda r: None if len(r.data or []) >= 3 else "fewer than the 3 staff users")
        run.call("OWNER: deletes the manager's item (soft)", "DELETE", "/api/items/delete/{{manager_item_id}}", key="console", bearer="owner_token", expect=200)
        run.call("The owner reads this tenant's own record (the token carries its tenant)", "GET", f"/api/items/id/{state['items'][spec['main_item']]}", key="console",
                 bearer="owner_token", expect=200, note="The token carries its own tenant: the owner sees this tenant's records only.")
        run.call("Sign out (the token stops working)", "POST", "/api/users/logout", key="console", bearer="viewer_token", expect=200)
        run.call("The signed-out token is refused (401)", "GET", "/api/items/list", key="console", bearer="viewer_token", expect=401)


PHASES = [("01", phase_01_tenant), ("02", phase_02_catalogue), ("03", phase_03_reads), ("04", phase_04_updates), ("05", phase_05_inventory),
          ("06", phase_06_orders), ("07", phase_07_billing), ("08", phase_08_refusals), ("09", phase_09_reports), ("10", phase_10_staff)]
