"""
Reproduces a real two-order scenario reported against the client_id ownership fix
on POST /api/preorders/create (src/handlers/preorder_management.py).

No local DynamoDB available in this environment, so DAO calls are mocked rather
than run against a real table. Run directly:

    python3 tests/test_preorder_client_identity.py

Order 1 (captured from prod logs): new client created —
    client_id=clients_884c3c, email=yhabd@duck.com, phone_number=5068981684

Order 2 (captured from prod logs): same client_id sent back, but with a
DIFFERENT email (yhabd_123@duck.com) and the SAME phone_number. Because
client_identity_matches() matches on email OR phone, the phone match alone is
enough to reuse clients_884c3c — this is the intended "OR" semantics (matching
either identifier is sufficient proof of the same person), not a regression.
The stored email is not overwritten (pre-existing, separately-tracked
limitation — client fields are ignored on reuse).

A third case is added for contrast: both email and phone mismatch, which must
fall back to creating a brand new client rather than attaching to the wrong
owner (the actual IDOR this fix closes).
"""
import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, ".")

from quart_app import app
from src.handlers import preorder_management as pm

EXISTING_CLIENT = SimpleNamespace(
    client_id="clients_884c3c",
    email="yhabd@duck.com",
    phone_number="5068981684",
    to_dict=lambda: {
        "client_id": "clients_884c3c",
        "email": "yhabd@duck.com",
        "phone_number": "5068981684",
        "first_name": "Romy",
        "last_name": "Lai",
    },
)

ORDER1_PAYLOAD = {
    "client": {
        "first_name": "Romy",
        "last_name": "Lai",
        "email": "yhabd@duck.com",
        "phone_number": "5068981684",
        "billing_address": {
            "civic_number": "665", "country": "Canada", "postal_code": "E3B 1K4",
            "province": "NB", "street_name": "George St", "town": "Fredericton",
        },
    },
    "order": {
        "delivery_method": "Pickup - Boyce Farmers Market — Fredericton",
        "delivery_date": "2026-07-25",
        "delivery_address": {
            "civic_number": "665", "country": "Canada", "postal_code": "E3B 1K4",
            "province": "NB", "street_name": "George St", "town": "Fredericton",
        },
        "delivery_note": "",
        "orderItems": [{"item_id": "items_dd0765", "option_id": "itemoptions_3ad8d3", "quantity": 1, "price": 50}],
        "order_total": 50,
        "order_status": "Draft",
    },
}

# Order 2: same client_id, phone matches, email does NOT match on file.
ORDER2_PAYLOAD_PHONE_MATCH = {
    "client": {
        "first_name": "Romy",
        "last_name": "Lai",
        "email": "yhabd_123@duck.com",
        "phone_number": "5068981684",
        "billing_address": {
            "civic_number": "4", "country": "Canada", "postal_code": "E5B 8A6",
            "province": "NB", "street_name": "Market Lane", "town": "Kingston",
        },
        "client_id": "clients_884c3c",
    },
    "order": {
        "delivery_method": "Pickup - Kingston Farmers Market",
        "delivery_date": "2026-07-25",
        "delivery_address": {
            "civic_number": "4", "country": "Canada", "postal_code": "E5B 8A6",
            "province": "NB", "street_name": "Market Lane", "town": "Kingston",
        },
        "delivery_note": "qwertyu",
        "orderItems": [{"item_id": "items_c52cae", "option_id": None, "quantity": 5, "price": 0}],
        "order_total": 0,
        "order_status": "Draft",
    },
}

# Neither email nor phone matches on file — must NOT reuse clients_884c3c.
ORDER3_PAYLOAD_NO_MATCH = {
    "client": {
        "first_name": "Someone",
        "last_name": "Else",
        "email": "attacker@evil.com",
        "phone_number": "9998887777",
        "billing_address": {
            "civic_number": "1", "country": "Canada", "postal_code": "A1A 1A1",
            "province": "NB", "street_name": "Nowhere St", "town": "Moncton",
        },
        "client_id": "clients_884c3c",
    },
    "order": {
        "delivery_method": "Pickup - Kingston Farmers Market",
        "delivery_date": "2026-07-25",
        "delivery_address": {
            "civic_number": "1", "country": "Canada", "postal_code": "A1A 1A1",
            "province": "NB", "street_name": "Nowhere St", "town": "Moncton",
        },
        "delivery_note": "",
        "orderItems": [{"item_id": "items_c52cae", "option_id": None, "quantity": 1, "price": 0}],
        "order_total": 0,
        "order_status": "Draft",
    },
}


async def run_preorder_create(payload, api_scope="ecom"):
    """Runs preorder_create() with DAO/downstream calls mocked, DB-free."""
    with patch.object(pm, "ClientDAO") as mock_client_dao, \
         patch.object(pm, "create_order", new=AsyncMock(return_value=(
             {"message": "Order record successfully created",
              "data": {"order_id": "orders_test", "order_number": "test"},
              "access_token": "tok"},
             200,
         ))), \
         patch.object(pm, "full_order_payload", new=AsyncMock(return_value={"order": {}, "client": {}, "items": []})), \
         patch.object(pm, "send_order_confirmation", new=AsyncMock(return_value={"success": True})):

        mock_client_dao.get.return_value = EXISTING_CLIENT

        created_clients = []

        async def fake_create_client(data):
            new_id = f"clients_new_{len(created_clients)}"
            created_clients.append(new_id)
            return {"message": "client record successfully created",
                    "data": {**data, "client_id": new_id}}, 200

        with patch.object(pm, "create_client", new=AsyncMock(side_effect=fake_create_client)):
            async with app.test_request_context(
                "/api/preorders/create", method="POST", json=payload
            ):
                from quart import g
                g.api_scope = api_scope
                response = await pm.preorder_create()

        return response, created_clients


def _status_of(response):
    # success_response/error_response return (body, status) tuples in this codebase's
    # Quart handlers when awaited directly outside the full app dispatch cycle.
    body, status = response
    return status, body


async def main():
    failures = []

    # --- Order 1: brand-new client, no client_id sent ---
    response, created = await run_preorder_create(ORDER1_PAYLOAD)
    status, _ = _status_of(response)
    if status != 201 or len(created) != 1:
        failures.append(f"Order 1 (new client) failed: status={status}, created={created}")
    else:
        print("PASS: order 1 creates a new client (no client_id in payload)")

    # --- Order 2: same client_id, phone matches, email differs -> reuse, no new client ---
    response, created = await run_preorder_create(ORDER2_PAYLOAD_PHONE_MATCH)
    status, _ = _status_of(response)
    if status != 201 or created:
        failures.append(f"Order 2 (phone match) failed: status={status}, created={created}")
    else:
        print("PASS: order 2 reuses clients_884c3c via phone match despite differing email; no new client created")

    # --- Order 3: neither email nor phone matches -> must fall back to a new client ---
    response, created = await run_preorder_create(ORDER3_PAYLOAD_NO_MATCH)
    status, _ = _status_of(response)
    if status != 201 or len(created) != 1:
        failures.append(f"Order 3 (no match) failed: status={status}, created={created}")
    else:
        print("PASS: order 3 does NOT attach to clients_884c3c (no email/phone match); a new client is created instead")

    # --- Admin scope bypass: even a full mismatch reuses client_id unconditionally ---
    response, created = await run_preorder_create(ORDER3_PAYLOAD_NO_MATCH, api_scope="admin")
    status, _ = _status_of(response)
    if status != 201 or created:
        failures.append(f"Admin bypass failed: status={status}, created={created}")
    else:
        print("PASS: admin scope reuses client_id unconditionally, even on a full mismatch")

    if failures:
        print("\nFAILURES:")
        for f in failures:
            print(f" - {f}")
        sys.exit(1)
    print("\nAll cases passed.")


if __name__ == "__main__":
    asyncio.run(main())
