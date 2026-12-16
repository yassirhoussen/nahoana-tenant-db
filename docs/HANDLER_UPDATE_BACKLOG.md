# Handler update backlog

**Rule (owner, 2026-12-09):** `nahoana-tenant-db` has no customer yet, so a handler may be left broken or
inconsistent while a phase is built. Instead of fixing handlers phase by phase, **each phase flags here
every handler it leaves un-updated**, and **all of them are updated together after the last phase**, to
the standard in [`new/API_HANDLER_STANDARD.md`](new/API_HANDLER_STANDARD.md) and the class specified in [`new/BASE_HANDLER_SPEC.md`](new/BASE_HANDLER_SPEC.md). That update is its own piece of
work (the "handler pass"), done once, against the final design.

How to use this file:
- A phase that changes something a handler depends on (a model, a business-logic signature, auth, a
  response rule) **adds a row** instead of editing the handler, unless the edit is needed for the code to
  run at all.
- Rows are deleted when the handler pass has updated the handler (same rule as `TODO.md`).
- Contract changes that follow from the pass go in `API_CONTRACT.md` as one new major version.

## A. Flagged for every handler (the standard's baseline)

All of `src/handlers/*.py` (8,600 lines) predates the standard. Measured 2026-12-09 (counts per file of
`str(e)` placed in a response message / `except Exception` blocks / unvalidated `request.get_json()`):

| File | Lines | `str(e)` in message | `except Exception` | `get_json()` unchecked |
|---|---|---|---|---|
| `order_management.py` | 1634 | 25 | 30 | 10 |
| `item_management.py` | 1315 | 26 | 28 | 17 |
| `analytics.py` | 1092 | 19 | 15 | 0 |
| `discount_management.py` | 411 | 11 | 14 | 4 |
| `market_management.py` | 396 | 7 | 9 | 2 |
| `notification_management.py` | 370 | 4 | 7 | 3 |
| `category_management.py` | 336 | 11 | 12 | 4 |
| `preorder_management.py` | 301 | 4 | 5 | 1 |
| `pay_link_management.py` | 246 | 1 | 1 | 1 |
| `delivery_management.py` | 75 | 0 | 1 | 1 |
| `admin_management.py`, `order_tracking.py` | 65, 8 | 0 | 0 | 0 |
| `user_management.py`, `tenant_management.py` | 462, 56 | 0 | 9, 0 | 0 (done in Phase 4) |

Typical problems the pass fixes everywhere: internal error text returned to the caller (`str(e)`), broad
`except Exception` that turns a bug into a `400`/`500` with a vague message, `request.get_json()` without
a body check or field allowlist (mass assignment: fixed for users only), mixed route naming
(`/create`, `/list`, `/id/<id>`, `/get/by/...`), inconsistent status codes, handler-local pagination
and filtering code, validation inside the handler, and the role/feature/order-token checks written by hand
in each handler.

## B. Handlers flagged by a specific phase

| Handler / area | Flagged by | What it needs in the pass |
|---|---|---|
| All routes: role + feature + order-token checks | Phase 4 | The route table (`src/config/route_roles.py`), `@require_feature` and `order_access_allowed()` are three separate mechanisms. The standard declares role, feature and access rule on the route itself. |
| `order_management.py` `PATCH /orders/status/<id>`, `analytics.py` `GET /stats/dashboard` | Phase 4 | Role-dependent behaviour is inline (`g.get("role")`). Move to the standard's per-role response/guard mechanism. |
| `order_management.py`, `preorder_management.py`, `item_management.py` (order/item create and update payloads) | Phase 4 | Feature gates are built only where a route is dedicated to the feature (`store_credit`, `partial_payment`, `customization` writes, the `sort_order` bulk-reorder routes, the `order_self_service_mode` cap on link tokens). Still open: `partial_payment` / `customization` checks on order create/update payloads, and `sort_order` on plain update routes (not gated on purpose: an edit form round-trips the field). The standard's per-route `feature=` declaration covers all of them. |
| `client_management.py` (store credit issued / redeemed, merged), `order_management.py` (canceled, status advanced, edited, partial-payment setting), `invoice_management.py` (status changed, reconciled) | Phase 4B (audit log) | The audit framework is built (`src/utils/audit.py`, `BaseDAO.save_with(obj, *ops)`, `transact_write` ops) and wired for authentication, passwords, users, payments and audit access. These handlers save several records one by one, so their audit record can't yet share a transaction with the action. In the pass, each runs its writes through the unit of work (`ctx.uow`, see `new/BASE_HANDLER_SPEC.md` section 7), which adds the audit op. Event types already exist in `AuditType`. Also: tenant settings changed / suspended / reactivated come with the Phase 7 platform API. |
| `order_management.py`, `preorder_management.py`, `invoice_management.py`, `notification_management.py`, `payment_management.py` (emails) | Phase 5 (localization) | Tax as a list of named components (replaces the single rate), currency, locale and time zone in summaries, invoices and emails; contract change in order summary and invoice shapes. |
| All handlers | Phase 6 (observability, limits) | Per-tenant rate limit and the tenant-tagged log line come from the standard's request lifecycle, not per handler; handlers lose their ad-hoc `logger.error(..., exc_info=True)` blocks. |
| New `platform_*` handlers | Phase 7 (tenant lifecycle) | Written to the standard from the start; the platform key's routes (`/api/platform/*`) get the same envelope, errors and tests. |
| `payment_management.py`, `notification_management.py`, `order_management.py` | Phase 8 (metering) | Usage counters hook into the business-logic choke points; handlers stay unchanged if the standard's layering is followed. |
| `client_management.py`, `order_management.py`, `item_management.py`, `user_management.py` | Phase 4 follow-up 4.Q6 (record-level permissions, later) | Record filters per role. Not designed yet. |
| `pay_link_management.py`, `order_management.py` link-token routes | Phase 4 | Mint endpoints are admin-only by being absent from the ecom allowlist; the standard declares the caller kinds per route. |

Ported 2026-12-14 (rows above kept only for what the port did not close): clients, invoices and payments are
on declared routes (`new/CLIENT_INVOICE_PAYMENT_HANDLERS.md`). Phase 5 for them was closed 2026-12-16 (below). (The `Caller` type and the atomic audit events are done, see the end of this file.)

## C. Things deliberately left broken or inconsistent now

None yet. Add a line here whenever a phase knowingly leaves a handler failing (so nobody debugs it twice).


## Handler pass: progress

| Handler | Status |
|---|---|
| `category_management.py` | Done: [CATEGORY_BASE_HANDLER.md](new/CATEGORY_BASE_HANDLER.md) |
| `discount_management.py` | Done 2026-12-13: [DISCOUNT_BASE_HANDLER.md](new/DISCOUNT_BASE_HANDLER.md) |
| `market_management.py` | Done 2026-12-13: [MARKET_BASE_HANDLER.md](new/MARKET_BASE_HANDLER.md) |
| `delivery_management.py` | Done 2026-12-13: [DELIVERY_TRACKING_HANDLERS.md](new/DELIVERY_TRACKING_HANDLERS.md) |
| `order_tracking.py` | Done 2026-12-13 (was a stub): same doc |
| `admin_management.py` | Dropped 2026-12-13 (410-only, deprecated) |
| `order_management.py` | Done 2026-12-14: [ORDER_PREORDER_HANDLERS.md](new/ORDER_PREORDER_HANDLERS.md) |
| `preorder_management.py` | Done 2026-12-14: same doc |
| `item_management.py` | Done 2026-12-14: [ITEM_HANDLER.md](new/ITEM_HANDLER.md) (the `search` route-rule cleanup is closed) |
| `analytics.py` | Done 2026-12-14: [ANALYTICS_HANDLER.md](new/ANALYTICS_HANDLER.md) (the duplicate report families are merged: only `/stats/stats/...` remains) |
| `notification_management.py`, `pay_link_management.py` | Done 2026-12-14: [PAY_LINK_NOTIFICATION_HANDLERS.md](new/PAY_LINK_NOTIFICATION_HANDLERS.md) |

**Every handler is now ported** (2026-12-14). Audit events for every write are done (`AUDIT_COVERAGE_REQUEST.md`).
The Phase 4 `Caller` type is done (`src/utils/caller.py`; handlers call `Caller.current()`), and the refund and
reconcile cascades are one transaction with their events. Closed 2026-12-16: the customer-facing wording left from Phase 5 (the
inquiry confirmation email is in the tenant's languages; money already goes through `format_money()` everywhere), and the client
merge's event (marking the secondaries merged and the event are one transaction; the record moves stay separate and are undone on failure).
Nothing is left open from section B.
