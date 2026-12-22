"""
The three example tenants of the end-to-end scenarios: a bakery, a clothing company and a brewery.

    python3 scripts/e2e/tenants.py            # writes deploy/tenants/e2e.json (tenants, settings and staff users)

Then, with the real scripts (they ask you to type the table prefix before writing anything):

    python3 scripts/provision_all.py --env-file .env.test --tenants-file deploy/tenants/e2e.json deploy/tenants/e2e.keys.json

Every tenant sends NO email (order confirmation and update are off, and the addresses are on the reserved .test domain),
so a run never mails anybody. The three differ on purpose: different features on or off, so the same call is a success
for one tenant and a refusal for another.

    bakery    customization on (pick-your-own boxes), partial payment with due dates, delivery, several categories
    clothing  store credit on, customization OFF, partial payment OFF (size and colour are item options)
    brewery   partial payment (keg deposits), customization on (mix your six), no delivery, inventory blocks overselling
"""
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(REPO, "deploy", "tenants", "e2e.json")


def address(street, city, lat, lon, postal):
    return {"street_name": street, "city": city, "state": "NB", "postal_code": postal, "country": "Canada",
            "latitude": lat, "longitude": lon}


def branding(*, tid, tagline, color, light):
    """The tenant's branding record (TenantBranding), shown before sign-in so the e2e scenarios can read it."""
    domain = f"{tid}.example.test"
    return {"logo_url": f"https://{domain}/logo.png", "login_hero_url": f"https://{domain}/hero.jpg", "tagline": tagline,
            "primary_color": color, "light_color": light, "background_color": "#ffffff", "public_mode": "full"}


def settings(*, tid, name, tagline, color, light, street, city, lat, lon, postal, prefix, features, partial=None,
             inventory=None, delivery=True, timezone="America/Moncton"):
    domain = f"{tid}.example.test"
    out = {
        "store": {"name": name, "email": f"hello@{domain}", "phone": "+1-506-555-0100", "website": f"https://{domain}",
                  "address": address(street, city, lat, lon, postal)},
        "tax": {"name": "HST", "components": [{"name": "HST", "rate": "0.15"}],
                "regions": [{"region": "ON", "components": [{"name": "HST", "rate": "0.13"}]}],
                "delivery_taxable": False, "tip_taxable": False, "ships_internationally": False,
                "international_no_tax_confirmed": False},
        "delivery": {"base_price": "6.00", "per_km_price": "0.55", "max_distance_km": "50" if delivery else "0",
                     "free_delivery_threshold": "250.00", "default_price": "15.00"},
        "email": {"sender": f"ya.nahoana+e2e-{tid}@gmail.com", "orders_group": f"orders@{domain}", "prep_group": f"prep@{domain}", "send_order_confirmation": False,
                  "send_order_update": False, "custom_product_subject": "Custom Order Inquiry"},
        "urls": {"shop": f"https://shop.{domain}"},
        "locale": {"timezone": timezone, "locales": ["en-CA", "fr-CA"], "currency": "CAD", "country": "CA", "default_region": "NB"},
        "features": features,
        "links": {"pay_link_expiry_seconds": 604800, "order_view_expiry_seconds": 604800},
        "markets": {"default_type": "seasonal", "default_country": "Canada"},
        "limits": {"admin_requests_per_minute": 600, "ecom_requests_per_minute": 300, "emails_per_day": 50,
                   "staff_emails_per_day": 20, "geocodes_per_day": 200},
        "order_number_prefix": prefix,
    }
    if partial:
        out["partial_payment"] = partial
    if inventory:
        out["inventory"] = inventory
    return out


def users(tid):
    """One user per role. mfa none, so the sign-in scenario needs no emailed code. The set-password links land in
    .tenant-keys/test/<tenant>-set-password.txt (scripts/e2e/set_passwords.py turns them into passwords)."""
    return [
        {"username": f"{tid}-owner", "email": f"owner@{tid}.example.test", "role": "ADMIN", "first_name": "Olivia", "last_name": "Owner", "mfa": "none"},
        {"username": f"{tid}-manager", "email": f"manager@{tid}.example.test", "role": "MANAGER", "first_name": "Marc", "last_name": "Manager", "mfa": "none"},
        {"username": f"{tid}-viewer", "email": f"viewer@{tid}.example.test", "role": "VIEWER", "first_name": "Vera", "last_name": "Viewer", "mfa": "none"},
    ]


FEATURES_ON = {"customization": True, "partial_payment": True, "store_credit": False, "order_board": True, "prep_sheet": True,
               "order_calendar": True, "sort_order": True, "multi_category": True, "inventory": True,
               "shared_customization_groups": True, "payment_due_dates": True, "order_self_service_mode": "pay_only"}

TENANTS = [
    {"tenant_id": "bakery", "name": "Crumb & Co. Bakery", "slug": "e2e-bakery", "issue_keys": "admin,ecom", "label": "e2e scenarios",
     "settings": settings(tid="bakery", name="Crumb & Co. Bakery", tagline="Baked fresh every morning", color="#b5581a", light="#fdf0e4",
                          street="120 Main St", city="Moncton", lat=46.0878, lon=-64.7782, postal="E1C 1B1", prefix="BKY",
                          features=dict(FEATURES_ON),
                          partial={"min_deposit_percent": "30", "min_order_value": "0", "prep_gate_percent": "0", "schedule": ["30", "30", "40"]},
                          inventory={"block_on_insufficient_stock": True}),
     "branding": branding(tid="bakery", tagline="Baked fresh every morning", color="#b5581a", light="#fdf0e4"),
     "users": users("bakery")},
    {"tenant_id": "clothing", "name": "Northern Thread Apparel", "slug": "e2e-clothing", "issue_keys": "admin,ecom", "label": "e2e scenarios",
     "settings": settings(tid="clothing", name="Northern Thread Apparel", tagline="Made to be worn in the Maritimes", color="#1f4e79", light="#e8f0f8",
                          street="45 Queen St", city="Fredericton", lat=45.9636, lon=-66.6431, postal="E3B 1A5", prefix="CLO",
                          features={**FEATURES_ON, "customization": False, "partial_payment": False, "store_credit": True,
                                    "shared_customization_groups": False, "payment_due_dates": False},
                          inventory={"block_on_insufficient_stock": True}),
     "branding": branding(tid="clothing", tagline="Made to be worn in the Maritimes", color="#1f4e79", light="#e8f0f8"),
     "users": users("clothing")},
    {"tenant_id": "brewery", "name": "Tidewater Brewing Co.", "slug": "e2e-brewery", "issue_keys": "admin,ecom", "label": "e2e scenarios",
     "settings": settings(tid="brewery", name="Tidewater Brewing Co.", tagline="Small batches from the Bay of Fundy", color="#6b4a12", light="#f6efde",
                          street="8 Water St", city="Saint John", lat=45.2733, lon=-66.0633, postal="E2L 1G3", prefix="BRW",
                          features={**FEATURES_ON, "payment_due_dates": False},
                          partial={"min_deposit_percent": "50", "min_order_value": "100", "prep_gate_percent": "0", "schedule": ["50", "50"]},
                          inventory={"block_on_insufficient_stock": True}, delivery=False,
                          timezone="America/Vancouver"),   # the one e2e tenant outside the Moncton offset (date handling tests)
     "branding": branding(tid="brewery", tagline="Small batches from the Bay of Fundy", color="#6b4a12", light="#f6efde"),
     "users": users("brewery")},
]


def write(path=OUT):
    with open(path, "w") as fh:
        json.dump({"tenants": TENANTS}, fh, indent=2)
        fh.write("\n")
    return path


if __name__ == "__main__":
    sys.stdout.write(f"wrote {os.path.relpath(write(), REPO)} ({len(TENANTS)} tenants)\n")
