"""
The catalogue of each example tenant: categories, library groups, items with options and opening stock, markets,
discounts and clients. Plain data; scripts/e2e/scenarios.py loads it and the scenarios refer to it by name.

An item option has a price and, when stock is tracked, an opening count (`initial_quantity`) and a low-stock level.
`capacity` makes a "pick your own" option: the quantities chosen in its customization group must add up to it.
"""
from datetime import datetime, timedelta


def dates():
    now = datetime.now()
    day = lambda d: (now + timedelta(days=d)).strftime("%Y-%m-%d")           # noqa: E731
    stamp = lambda d: (now + timedelta(days=d)).strftime("%Y-%m-%dT%H:%M")   # noqa: E731
    return {"today": day(0), "in_10_days": day(10), "in_6_months": day(180), "next_week": day(7),
            "start_dt": stamp(-1), "end_dt": stamp(60), "past_start_dt": stamp(-30), "past_end_dt": stamp(-2)}


def location(civic, street, town, postal, lat, lon):
    # latitude and longitude given: used as they are (geocode_source "payload"), so no outside geocoding call is made
    return {"civic_number": civic, "street_name": street, "town": town, "province": "NB", "postal_code": postal,
            "country": "Canada", "latitude": lat, "longitude": lon}


def address(civic, street, town, postal):
    return {"civic_number": civic, "street_name": street, "town": town, "province": "NB", "postal_code": postal, "country": "Canada"}


def tracked(name, price, stock, low, **extra):
    return {"name": name, "price": price, "status": "active", "track_inventory": True, "initial_quantity": stock,
            "low_stock_threshold": low, **extra}


def untracked(name, price, **extra):
    return {"name": name, "price": price, "status": "active", **extra}


def discounts(d, prefix):
    return [
        {"code": f"{prefix}WELCOME10", "name": "Welcome 10%", "description": "10% off the whole order", "scope": "order", "type": "percent",
         "discount_value": 10, "status": "active", "start_datetime": d["start_dt"], "end_datetime": d["end_dt"]},
        {"code": f"{prefix}FIVEOFF", "name": "$5 off 3 or more", "description": "$5 off an order of 3 or more items", "scope": "order",
         "type": "fixed", "discount_value": 5, "min_quantity": 3, "status": "active", "start_datetime": d["start_dt"], "end_datetime": d["end_dt"]},
        {"code": f"{prefix}HELD", "name": "Held back", "description": "Created inactive: switched on later", "scope": "order", "type": "percent",
         "discount_value": 20, "status": "inactive", "start_datetime": d["start_dt"], "end_datetime": d["end_dt"]},
        {"code": f"{prefix}OLD", "name": "Finished sale", "description": "Ended two days ago", "scope": "order", "type": "percent",
         "discount_value": 15, "status": "active", "start_datetime": d["past_start_dt"], "end_datetime": d["past_end_dt"]},
    ]


def clients(prefix):
    return [
        {"first_name": "Amelie", "last_name": f"{prefix}Arsenault", "email": f"amelie.{prefix.lower()}@example.test", "phone_number": "5065550201",
         "client_type": "individual", "billing_address": address("12", "Church St", "Moncton", "E1C 4Z8")},
        {"first_name": "Benoit", "last_name": f"{prefix}Brun", "email": f"benoit.{prefix.lower()}@example.test", "phone_number": "5065550202",
         "client_type": "individual", "billing_address": address("48", "Main St", "Dieppe", "E1A 1A1")},
        {"first_name": "Cora", "last_name": f"{prefix}Catering", "email": f"cora.{prefix.lower()}@example.test", "phone_number": "5065550203",
         "client_type": "business", "billing_address": address("7", "Water St", "Saint John", "E2L 1G3")},
    ]


# ----------------------------------------------------------------------------------------------------------------------
BAKERY = {
    "tenant": "bakery", "prefix": "BKY", "client_tag": "Bk",
    "categories": [
        {"name": "Macarons", "description": "French macarons, boxed", "sort_order": 0},
        {"name": "Cakes", "description": "Celebration cakes, made to order", "sort_order": 1},
        {"name": "Bread & Viennoiserie", "description": "Baked every morning", "sort_order": 2},
        {"name": "Seasonal Gifts", "description": "Gift boxes", "sort_order": 3},
    ],
    "groups": [
        {"key": "flavors", "name": "Macaron Flavors", "type": "slot_fill", "is_required": True,
         "choices": [{"name": "Madagascar Vanilla"}, {"name": "Pistachio"}, {"name": "Raspberry"}, {"name": "Salted Caramel", "price_modifier": "0.50"},
                     {"name": "Dark Chocolate"}, {"name": "Lemon"}]},
        {"key": "cake_flavor", "name": "Cake Flavor", "type": "multi_select", "is_required": True,
         "choices": [{"name": "Vanilla Bean"}, {"name": "Chocolate"}, {"name": "Red Velvet", "price_modifier": "4.00"}]},
        {"key": "extras", "name": "Cake Extras", "type": "multi_select", "is_required": False,
         "choices": [{"name": "Candles"}, {"name": "Gift Box", "price_modifier": "3.00"}]},
    ],
    "items": [
        {"key": "macarons", "name": "Macaron Box", "category": "Macarons", "sku": "BKY-MAC", "description": "Pick your own flavours",
         "is_taxable": True, "groups": ["flavors"],
         "options": [tracked("Box of 6", "18.00", 40, 10, capacity=6), tracked("Box of 12", "32.00", 25, 8, capacity=12)]},
        {"key": "cake", "name": "Celebration Cake", "category": "Cakes", "sku": "BKY-CAKE", "description": "Made to order, 48 hours notice",
         "is_taxable": True, "groups": ["cake_flavor", "extras"],
         "options": [untracked("6 inch", "38.00"), untracked("8 inch", "55.00"), untracked("10 inch", "78.00")]},
        {"key": "croissant", "name": "Butter Croissant", "category": "Bread & Viennoiserie", "sku": "BKY-CRO", "description": "All butter",
         "is_taxable": True, "options": [tracked("Each", "3.50", 60, 12)]},
        {"key": "sourdough", "name": "Sourdough Loaf", "category": "Bread & Viennoiserie", "sku": "BKY-SOUR", "description": "48-hour ferment",
         "is_taxable": False, "options": [tracked("Loaf", "9.00", 15, 5)]},
        {"key": "gift", "name": "Holiday Gift Box", "category": "Seasonal Gifts", "extra_category": "Macarons", "sku": "BKY-GIFT",
         "description": "Macarons and shortbread, ribboned", "is_taxable": True, "options": [tracked("Medium", "45.00", 12, 3)]},
    ],
    "markets": lambda d: [
        {"name": "Moncton Farmers Market", "status": "Active", "market_type": "seasonal", "start_date": d["today"], "end_date": d["in_6_months"],
         "operation_days": [5], "hours": "7:00am - 1:00pm", "cutoff_day": 4, "cutoff_hour": 18,
         "location": location("120", "Main St", "Moncton", "E1C 1B1", 46.0878, -64.7782),
         "notes": ["Pickup at the stand by the east door"]},
        {"name": "Dieppe Pop-up", "status": "Active", "market_type": "pop-up", "start_date": d["today"], "end_date": d["in_6_months"],
         "operation_days": [2], "hours": "10am - 4pm", "location": location("1", "Champlain St", "Dieppe", "E1A 1P1", 46.0839, -64.6879)},
        {"name": "Winter Market (closed)", "status": "Inactive", "market_type": "seasonal", "start_date": d["today"], "end_date": d["in_6_months"],
         "operation_days": [6], "location": location("20", "Main St", "Sackville", "E4L 4A1", 45.8961, -64.3687)},
    ],
    "main_item": "macarons", "stock_item": "sourdough", "plain_item": "croissant", "custom_item": "macarons", "pick_option": 0,
    "delivery": True, "near": {"street_name": "Main St", "town": "Moncton", "postal_code": "E1C 1B1", "latitude": 46.09, "longitude": -64.78},
}

CLOTHING = {
    "tenant": "clothing", "prefix": "CLO", "client_tag": "Cl",
    "categories": [
        {"name": "Tops", "description": "T-shirts, shirts and knits", "sort_order": 0},
        {"name": "Bottoms", "description": "Jeans and trousers", "sort_order": 1},
        {"name": "Outerwear", "description": "Hoodies and jackets", "sort_order": 2},
        {"name": "Accessories", "description": "Toques, scarves, socks", "sort_order": 3},
    ],
    "groups": [],      # customization is OFF for this tenant: creating a group is refused (a scenario step shows it)
    "items": [
        {"key": "tee", "name": "Classic Tee", "category": "Tops", "sku": "CLO-TEE", "description": "Organic cotton, unisex", "is_taxable": True,
         "options": [tracked("Black / S", "28.00", 20, 5), tracked("Black / M", "28.00", 30, 5), tracked("Black / L", "28.00", 25, 5),
                     tracked("White / M", "28.00", 15, 5)]},
        {"key": "hoodie", "name": "Harbour Hoodie", "category": "Outerwear", "extra_category": "Tops", "sku": "CLO-HOOD", "description": "Heavy fleece",
         "is_taxable": True, "options": [tracked("Grey / M", "68.00", 12, 3), tracked("Grey / L", "68.00", 10, 3), tracked("Navy / L", "68.00", 8, 3)]},
        {"key": "jeans", "name": "Raw Denim Jeans", "category": "Bottoms", "sku": "CLO-JEAN", "description": "Straight fit", "is_taxable": True,
         "options": [tracked("32x32", "119.00", 6, 2), tracked("34x32", "119.00", 6, 2)]},
        {"key": "toque", "name": "Wool Toque", "category": "Accessories", "sku": "CLO-TOQ", "description": "Made in Nova Scotia", "is_taxable": True,
         "options": [tracked("One size", "24.00", 40, 10)]},
        {"key": "gift", "name": "Gift Card", "category": "Accessories", "sku": "CLO-GIFT", "description": "Never expires", "is_taxable": False,
         "options": [untracked("$50", "50.00"), untracked("$100", "100.00")]},
    ],
    "markets": lambda d: [
        {"name": "Fredericton Boyce Market", "status": "Active", "market_type": "seasonal", "start_date": d["today"], "end_date": d["in_6_months"],
         "operation_days": [5], "hours": "7:30am - 1:00pm", "cutoff_day": 4, "cutoff_hour": 18,
         "location": location("665", "George St", "Fredericton", "E3B 1K4", 45.9636, -66.6431)},
    ],
    "main_item": "tee", "stock_item": "jeans", "plain_item": "toque", "custom_item": None, "pick_option": 1,
    "delivery": True, "near": {"street_name": "Queen St", "town": "Fredericton", "postal_code": "E3B 1A5", "latitude": 45.97, "longitude": -66.64},
}

BREWERY = {
    "tenant": "brewery", "prefix": "BRW", "client_tag": "Br",
    "categories": [
        {"name": "Core Beers", "description": "Year-round", "sort_order": 0},
        {"name": "Seasonal & Limited", "description": "Small batches", "sort_order": 1},
        {"name": "Kegs", "description": "20 litre kegs, deposit applies", "sort_order": 2},
        {"name": "Merch", "description": "Glassware and apparel", "sort_order": 3},
    ],
    "groups": [
        {"key": "mix", "name": "Mix Your Six", "type": "slot_fill", "is_required": True,
         "choices": [{"name": "Harbour Lager"}, {"name": "Fundy Pale Ale"}, {"name": "Tidal IPA", "price_modifier": "1.00"}, {"name": "Dark Rum Stout"}]},
    ],
    "items": [
        {"key": "lager", "name": "Harbour Lager", "category": "Core Beers", "sku": "BRW-LAG", "description": "Crisp, 4.8%", "is_taxable": True,
         "options": [tracked("4-pack 473ml", "14.00", 80, 20), tracked("Case of 24", "62.00", 30, 6)]},
        {"key": "mixpack", "name": "Mix-Your-Six Pack", "category": "Core Beers", "sku": "BRW-MIX", "description": "Choose any six cans", "is_taxable": True,
         "groups": ["mix"], "options": [tracked("6 cans", "24.00", 50, 10, capacity=6)]},
        {"key": "ipa", "name": "Tidal IPA", "category": "Seasonal & Limited", "extra_category": "Core Beers", "sku": "BRW-IPA", "description": "West coast style, 6.5%",
         "is_taxable": True, "options": [tracked("4-pack 473ml", "17.00", 40, 10)]},
        {"key": "keg", "name": "Harbour Lager Keg", "category": "Kegs", "sku": "BRW-KEG", "description": "20 litres, tap hire extra", "is_taxable": True,
         "options": [tracked("20L keg", "180.00", 6, 2)]},
        {"key": "glass", "name": "Tasting Glass", "category": "Merch", "sku": "BRW-GLS", "description": "Set of 4", "is_taxable": True,
         "options": [tracked("Set of 4", "32.00", 25, 5)]},
    ],
    "markets": lambda d: [
        {"name": "Taproom Pickup Window", "status": "Active", "market_type": "seasonal", "start_date": d["today"], "end_date": d["in_6_months"],
         "operation_days": [3, 4, 5], "hours": "3pm - 9pm", "cutoff_day": 2, "cutoff_hour": 12,
         "location": location("8", "Water St", "Saint John", "E2L 1G3", 45.2733, -66.0633)},
    ],
    "main_item": "lager", "stock_item": "keg", "plain_item": "glass", "custom_item": "mixpack", "pick_option": 0, "big_qty": 4,
    "delivery": False,
}

DATA = {"bakery": BAKERY, "clothing": CLOTHING, "brewery": BREWERY}
