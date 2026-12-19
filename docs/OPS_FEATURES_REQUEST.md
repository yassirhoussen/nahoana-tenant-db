# Operations features: bulk status, prep queue, business hours, waitlist

Request (from TODO.md ideas), implemented together. Contract: V2-0.0.3. Offline check: `tests/test_ops_features.py`.

## Gaps and changes

| Feature | Gap | Change |
|---|---|---|
| Bulk order status | Staff changed one order at a time. | `PATCH/PUT/POST /api/orders/bulk-status` (MANAGER): `order_ids[]` (max 100) + `status`. Each order goes through `order_service.change_status`, so every rule and audit event still applies. Partial success: `updated[]` and `errors[]` (with `error_code`), HTTP 200. |
| Prep queue | The kitchen had no view separate from order management. | `GET /api/orders/prep-queue?date&delivery_method&prep_status` (VIEWER): active orders for the day (Confirmed ... Ready for delivery) sorted by delivery date and order number, with items and `counts`. `PATCH/PUT/POST /api/orders/<id>/prep-status` (VIEWER) sets `pending -> in_prep -> ready` (`Order.prep_status`, separate from `OrderStatus`, audited as `order_prep_status_changed`). 409 if the order is not in a queue status. Both gated by the `order_board` tenant feature. |
| Business hours | Markets had no opening times. | `Market.weekly_hours[]` (`day`, `closed`, `open`, `close`, HH:MM, tenant timezone). `GET /api/markets/<id>/hours` (VIEWER, storefront key allowed) returns the hours and `open_now`; `PUT/POST` (MANAGER, audited) replaces them. Validation: a day once, closed days carry no times, close after open. `weekly_hours` is not writable through create/update. |
| Waitlist | A sold-out item lost the customer. | New table `Waitlist` (index `ItemIdIndex`). `POST /api/items/<id>/waitlist` (storefront key or MANAGER): idempotent per item, option and email; 409 while in stock; 1000 waiting per item at most. `GET .../waitlist` (VIEWER, `?status`). `POST .../restock-notify` (MANAGER, `dry_run`): one email per waiting entry through the tenant's email settings and daily cap; a failed send stays waiting. Gated by the `waitlist` tenant feature (off by default). |

## Acceptance criteria
- Roles, storefront-key access, tenant isolation and feature gates are enforced (`tests/test_ops_features.py`).
- Contract regenerated (`scripts/build_contract.py`), route tables in `API_CONTRACT.md` current.
- New table is created by `POST /api/platform/setup-db`: run it on each environment after deploy.

## Feature flags (per tenant, all off by default)
`bulk_order_status` (bulk status), `order_board` (prep queue and prep status), `market_hours` (both hours routes), `waitlist` (all three waitlist routes). Off: `403 FEATURE_DISABLED`. Reference: `docs/TENANT_FEATURE_FLAGS_REFERENCE.md`.
