# Doc gap — `Completed` order status never reached `CLAUDE.md` or `TODO.md`

**Audience:** whoever's cleaning up docs after `feature/new-status-completed`.
**Drafted:** 2026-07-17, discovered while auditing branch state after PR #12
merged and while starting unrelated work on `feature/orders-delivery-date-filter-sort`.

## The gap

PR #12 ("feat: add Completed order status for picked-up pickup orders",
commit `39c3d8c`) introduced `OrderStatus.COMPLETED` as a new terminal
status parallel to `Delivered`, specific to the pickup flow. Its own commit
touched:

```
API_CONTRACT.md
src/business_logic/order_logic.py
src/handlers/analytics.py
src/handlers/order_management.py
src/handlers/payment_management.py
src/models/constants.py
```

`API_CONTRACT.md` got a proper v4.9 revision-history entry plus updates to
the order-status enum, transition-graph, and refund-eligibility sections.
Neither `CLAUDE.md` nor `TODO.md` was touched by that commit — `CLAUDE.md`'s
"Order Flow" section still only had a generic one-liner pointing at
`OrderStatus` with no mention of the `Delivered`/`Completed` terminal-status
split, and `TODO.md` had no landed-feature entry for the change at all
(every other feature of comparable size — the API-key scoping work, the
Lambda env-var sync tooling — has one).

This violates the repo's own documentation-sync convention (see "Documentation
Sync Rule" in `CLAUDE.md`): a change affecting endpoints/flows documented in
`CLAUDE.md` should update `CLAUDE.md` in the same change. It didn't cause any
runtime bug — `API_CONTRACT.md` was accurate — but left `CLAUDE.md` silently
out of date about a status split that changes how `Delivered`-adjacent logic
(refund eligibility, item-update/cancel blocking, dashboard `status_counts`)
should be read.

## Requested change

- Add a short note to `CLAUDE.md`'s "Order Flow" section documenting that
  `Delivered` and `Completed` are both terminal, flow-specific, and never
  both applicable to the same order — with a pointer to where the
  refund-eligibility and blocking behavior lives.
- Add a `__FIXED__` landed-feature entry to `TODO.md`, matching the existing
  pattern used for other shipped features of this size (e.g. "Lambda env var
  sync/diff tooling").
- Do **not** touch `API_CONTRACT.md`'s content or bump its version — it was
  already correct; this is purely `CLAUDE.md`/`TODO.md` catching up.

## Not requested

- No code change — `OrderStatus.COMPLETED` and its handling are unchanged,
  already correct and already shipped in PR #12.
- No new `API_CONTRACT.md` revision-history row, since nothing in the
  contract itself changed.

## Resolution

Added the "Terminal statuses" paragraph to `CLAUDE.md`'s "Order Flow"
section and a `## \`Completed\` order status for pickup orders
(feature/new-status-completed) __FIXED__` entry to `TODO.md`, both
cross-referencing `API_CONTRACT.md` §Orders for the full status enum and
transition rules. Since this was docs-only with no functional change,
pushed directly to `main` (commit `5012e85`) rather than going through a
feature branch/PR, per explicit direction.
