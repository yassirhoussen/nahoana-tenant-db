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

## A. What is still open (measured 2026-12-16)

The handler pass is finished for every domain resource. Counts per file of `str(e)` placed in a response / `except Exception` / bare
`request.get_json()` (the 2026-12-09 table this replaces had 8,600 lines and 200+ hits; `order_management.py` was 1,634 lines, now 376 on `BaseHandler`):

| File | Lines | Style | `str(e)` | `except Exception` | `get_json` | Status |
|---|---|---|---|---|---|---|
| All domain handlers (orders, items, clients, invoices, payments, categories, discounts, markets, delivery, tracking, notifications, pay-link, preorders, analytics, customization groups, inventory, stock counts) | 30 to 537 | `BaseHandler` / `NhBlueprint` | 0 (one `NotFound(str(e))` in `invoice_management.py:157`) | 0, except two guarded body reads in `item_management.py` and one in `payment_management.py` (`except Exception` around `get_json` on purpose, to answer `400` on a bad body) | 0 (those three) | Done |
| `user_management.py` | 484 | plain Quart `Blueprint`, hand-written responses | 0 | **9** | **3** | **Open: the one real leftover.** Port to `BaseHandler` / `NhBlueprint` with `parse_body` schemas (login, OTP, reset-password, create, update, bulk). Security-sensitive (auth), so it needs its own spec and the existing `tests/test_users_*` coverage kept green. |
| `platform_tenants.py` | 338 | plain `Blueprint` (platform key) | 0 | 0 | 1 | Left as is: a small bespoke platform API with its own tests; port only if it grows. |
| `tenant_management.py`, `audit_management.py` | 58, 160 | plain `Blueprint` | 0 | 0 | 0 | Left as is: two read routes each, no validation to share. |

## B. Historical: handlers flagged by a specific phase (before the port)

These rows were written while the handlers were un-ported. The port, the `Caller` type, per-route `feature=` / role declarations, audit events and the
payload feature gates closed them (see "Handler pass: progress" below). They are kept only as the record of what each phase asked for; do not treat any as open
unless it also appears in section A. Still future and owned elsewhere: Phase 4 follow-up 4.Q6 (record-level permissions per role, not designed) and
Phase 8 usage metering (its own repository, `docs/FUTURE_RELEASES.md`).

| Handler / area | Flagged by | What it needs in the pass |
|---|---|---|
| All routes: role + feature + order-token checks | Phase 4 | The route table (`src/config/route_roles.py`), `@require_feature` and `order_access_allowed()` are three separate mechanisms. The standard declares role, feature and access rule on the route itself. |
| `order_management.py` `PATCH /orders/status/<id>`, `analytics.py` `GET /stats/dashboard` | Phase 4 | Role-dependent behaviour is inline (`g.get("role")`). Move to the standard's per-role response/guard mechanism. |
| `order_management.py`, `preorder_management.py`, `item_management.py` (order/item create and update payloads) | Phase 4 | Feature gates are built only where a route is dedicated to the feature (`store_credit`, `partial_payment`, `customization` writes, the `sort_order` bulk-reorder routes, the `order_self_service_mode` cap on link tokens). Still open: `partial_payment` / `customization` checks on order create/update payloads, and `sort_order` on plain update routes (not gated on purpose: an edit form round-trips the field). The standard's per-route `feature=` declaration covers all of them. |
| `client_management.py` (store credit issued / redeemed, merged), `order_management.py` (canceled, status advanced, edited, partial-payment setting), `invoice_management.py` (status changed, reconciled) | Phase 4B (audit log) | The audit framework is built (`src/services/audit.py`, `BaseDAO.save_with(obj, *ops)`, `transact_write` ops) and wired for authentication, passwords, users, payments and audit access. These handlers save several records one by one, so their audit record can't yet share a transaction with the action. In the pass, each runs its writes through the unit of work (`ctx.uow`, see `new/BASE_HANDLER_SPEC.md` section 7), which adds the audit op. Event types already exist in `AuditType`. Also: tenant settings changed / suspended / reactivated come with the Phase 7 platform API. |
| `order_management.py`, `preorder_management.py`, `invoice_management.py`, `notification_management.py`, `payment_management.py` (emails) | Phase 5 (localization) | Tax as a list of named components (replaces the single rate), currency, locale and time zone in summaries, invoices and emails; contract change in order summary and invoice shapes. |
| All handlers | Phase 6 (observability, limits) | Per-tenant rate limit and the tenant-tagged log line come from the standard's request lifecycle, not per handler; handlers lose their ad-hoc `logger.error(..., exc_info=True)` blocks. |
| New `platform_*` handlers | Phase 7 (tenant lifecycle) | Written to the standard from the start; the platform key's routes (`/api/platform/*`) get the same envelope, errors and tests. |
| `payment_management.py`, `notification_management.py`, `order_management.py` | Phase 8 (metering) | Usage counters hook into the business-logic choke points; handlers stay unchanged if the standard's layering is followed. |
| `client_management.py`, `order_management.py`, `item_management.py`, `user_management.py` | Phase 4 follow-up 4.Q6 (record-level permissions, later) | Record filters per role. Not designed yet. |
| `pay_link_management.py`, `order_management.py` link-token routes | Phase 4 | Mint endpoints are admin-only by being absent from the ecom allowlist; the standard declares the caller kinds per route. |

Ported 2026-12-14 (rows above kept only for what the port did not close): clients, invoices and payments are
on declared routes (`new/CLIENT_INVOICE_PAYMENT_HANDLERS.md`). Phase 5 for them was closed 2026-12-16 (below). (The `Caller` type and the atomic audit events are done, see the end of this file.)

## C. Things deliberately left broken or inconsistent now

None. Add a line here whenever a phase knowingly leaves a handler failing (so nobody debugs it twice).
Fixed 2026-12-16: `OrderLogic.itemized_lines` swallowed every exception (including a tenant with no tax rate or an unknown tax region) and priced the order at nothing, behind a malformed `logger.error` call that itself raised; it now logs correctly and re-raises `TenantSettingsError` / `TaxRegionError` so a misconfigured tenant fails the request.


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
The Phase 4 `Caller` type is done (`src/core/security/caller.py`; handlers call `Caller.current()`), and the refund and
reconcile cascades are one transaction with their events. Closed 2026-12-16: the customer-facing wording left from Phase 5 (the
inquiry confirmation email is in the tenant's languages; money already goes through `format_money()` everywhere), and the client
merge's event (marking the secondaries merged and the event are one transaction; the record moves stay separate and are undone on failure).
Section B is history; the only open item is `user_management.py` (section A).
