# Tenant time zone in cutoffs and "today", and international units (request, 2026-12-15)

## Request (owner)
1. Time zone: when an order is created and its cutoff is decided, use the **tenant's** time zone: the tenant processes the order. A tenant in France with a customer in Vancouver has a large time difference; the tenant's clock decides.
2. Units: distances and measures are international standards (km, m, cm, kg, ...).
3. Feature flags specific to a tenant belong in `tenant_settings` (answer below).

## Gap found
`locale.timezone` was stored and validated but unused. "Now" and "today" came from the server clock (`datetime.now()`, UTC on Lambda) in: the market ordering cutoff (`market_logic.is_past_cutoff`), market message dates, the "delivery date can't be in the past" rule (`OrderLogic.validate_delivery_date`), the date in order and invoice numbers (`generate_human_number`), and the analytics' "today", day, hour and month buckets (`filters.py`, `analytics_logic.py`). A tenant outside the server's zone had cutoffs and days decided in the wrong zone.

## Change
- `src/utils/tenant_time.py`: `tenant_now()` (the tenant's wall clock, naive), `tenant_today()`, `to_tenant_local(dt)` (a server-stamped timestamp as the tenant's wall clock; a naive value is read as the server's local time). No tenant in context (script, unit test) means UTC. An unreadable stored zone falls back to UTC rather than breaking an order.
- Used by the five places above. `delivery_date`, `cutoff_hour` and market dates are the tenant's wall clock by definition and are compared as they are; `created_at` and other server timestamps are unchanged in storage.
- Units: SI only, no setting (5.D10). Nothing to build: distances are already `distance_km` / `max_distance_km`. The roadmap line "distance units from settings" is dropped.
- Feature flags: every flag is already a tenant setting (`settings.features`: `customization`, `partial_payment`, `store_credit`, `sort_order`, `order_board`, `prep_sheet`, `order_calendar`, `order_self_service_mode`), and `partial_payment` has its own block (`settings.partial_payment`). Nothing is read from the environment for them. If a feature needs its own settings block (as `partial_payment` has), name the settings and it is added.

## Acceptance
- `tests/test_tenant_time.py` (frozen clock, no database): at one instant Paris and Los Angeles tenants get their own now and today; a Friday 08:00 cutoff is past in Paris (08:30) and not past in Los Angeles (Thursday 23:30); a delivery date of 08:00 that day is refused in Paris and accepted in Los Angeles; the order number carries the tenant's day; no tenant means UTC.
- The rest of the suite passes unchanged.
- Docs: Phase 5 record (5.D9, 5.D10), `API_CONTRACT.md` 7.30, `CLAUDE.md`.
