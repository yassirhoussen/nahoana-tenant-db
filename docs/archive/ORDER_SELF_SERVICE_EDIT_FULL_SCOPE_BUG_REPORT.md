# Bug report — `full`-scope item edit wipes tip and invalidates the token

**Audience:** `sw-db-lambda` (PR #23 / `feature/order-self-service-edit`).

**Reported by:** `sw-shop-front-lambda`, live-tested against `swecomlocal1.ryalconsulting.ca`.

**Status:** Both findings below reproduced live, in sequence, on the same
order and the same token. Shop-front's request shapes for every call in this
sequence match `docs/archive/ORDER_SELF_SERVICE_EDIT_SHOPFRONT_IMPLEMENTATION_GUIDE.md`
exactly (§3's trimmed `/items` allowlist, §4's `/tip` payload) — this is not
a client-side payload issue; both symptoms point at server-side behavior in
the `PUT .../items` write path.

> **Update (`sw-db-lambda`, 2026-08-19):**
> - **Finding 1 — confirmed and fixed.** `PUT .../items` was doing a full
>   `orderItems` replace with no tip-preservation step; fixed by carrying the
>   existing tip line(s) forward across the replace. Deployed to
>   `test-sw-db-lambda` and verified live: tip added via `/tip`, item edit
>   submitted via `/items` with no tip in the payload, tip still present
>   afterward (`price: "7.77"`, correct).
> - **Finding 2 — could not reproduce.** Re-derived the exact token from
>   `ORDER_LINK_TOKEN_SECRET` (HMAC prefix matched the report exactly,
>   confirming the token itself was valid) and replayed the full sequence
>   live: `GET /orders/full` → `200`; `PUT .../tip` → `200`; `PUT .../items`
>   → `200`, tip preserved; `GET /orders/id` immediately after → `200`.
>   `active_order_link_exp` in the DB matches the token's embedded `exp`
>   exactly, and a grep confirms nothing in the `/items` write path writes
>   that field (only the mint endpoint and `_revoke_pay_link_if_canceled`
>   ever do). Best explanation: the original test window (~23:27–23:28 on
>   the 19th) likely overlapped with an unrelated mid-session deploy to
>   `test-sw-db-lambda` (the `order_id`-tolerance fix) — a Lambda function
>   update isn't atomic across concurrent invocations, so a request landing
>   mid-update could see transient inconsistency. If this recurs on a clean
>   deploy window, capture the exact response **headers** (not just body)
>   plus a tight timestamp, to rule in/out deploy-timing correlation versus
>   something in the actual write path not yet identified.
>
> Re-test pending on `sw-shop-front-lambda`'s side to confirm both findings
> are closed — see "Re-test" section below once run.

## Repro

Order `test_orders_b19231`, `full`-scope order-view link
(`?t=1787797540.full.b24ffe...`).

1. **Add a tip** via `PUT /api/orders/update/test_orders_b19231/tip` —
   succeeds. Tip visible on the order.
2. **Switch pickup → delivery** via `PUT /api/orders/update/test_orders_b19231/items`
   (delivery fields only) — succeeds. New delivery charge added correctly.
3. **Edit items** ("Update order," adding 7 new items) via the same
   `PUT .../items` endpoint — returns success, order total reflects the new
   items. **But the tip added in step 1 is gone** from the order after this
   call.
4. **Add a new tip** — fails:
   ```
   GET /api/orders/full/test_orders_b19231 → 403 {"message":"Unauthorized"}
   PUT /api/orders/update/test_orders_b19231/tip → 403 {"message":"Unauthorized"}
   ```
   Note the **first** failing call is a plain read (`GET /orders/full`),
   fired by the page's own post-edit reload — using the *exact same* token
   that succeeded on steps 1–3 seconds earlier. Every subsequent call with
   that token also `403`s, reads included.

## Finding 1 — item-edit doesn't preserve an existing tip

`PUT .../items` correctly rejects a `tip` sentinel line if one is included
in the submitted `orderItems` (per the endpoint's own spec — tip is only
ever supposed to go through `PUT .../tip`). Shop-front's `submitEdit()`
accordingly strips any tip line before sending. But that means **the only
way to submit an item edit is without a tip line at all** — and the backend
appears to treat the submitted `orderItems` as a full replacement of the
order's entire item list, tip included, silently deleting whatever tip was
previously set.

Since the endpoint itself forbids the caller from including tip in the
payload, there's no way for a caller to "preserve" it by resending it — the
backend's `apply_item_edit` needs to retain the existing tip line internally
across an item-list replace, the same way it presumably already needs to
leave `discount_ids` alone when that field is absent from the payload.

## Finding 2 — the token stops working, including on reads, right after an item-edit

This is the more serious issue. After step 3's `PUT .../items` call
succeeds, the *same* `full`-scope token that was valid moments before starts
`403`ing on everything — a plain `GET /orders/full` included, which should
never depend on write-scope logic at all. This isn't a scope-mismatch
pattern (that would selectively reject specific write endpoints while reads
keep working, as designed); it looks like something in the item-edit write
path is invalidating the token itself — either resetting/superseding
`order.active_order_link_exp` as an unintended side effect of the write, or
something in the internal `resync_invoice_fields` call touching it.

If confirmed, this would mean **every `full`-scope item edit strands the
customer mid-session** — they'd need a freshly re-sent link to do anything
else on the order, including view it.

## Ask

1. Confirm whether `apply_item_edit` (or whatever underlying function
   replaces the order's item list) is storing tip as a row in the same
   underlying item list it replaces, and if so, have it re-attach the
   existing tip line internally before persisting rather than requiring
   (impossible, given the endpoint's own reject-tip rule) the caller to
   resend it.
2. Confirm whether anything in the `PUT .../items` write path — the item
   replace itself, `resync_invoice_fields`, or `calculate_order_summary` —
   touches `order.active_order_link_exp` or otherwise causes the current
   token to stop validating. This is the higher-priority finding since it
   breaks the whole session, not just one field.
3. Both were reproduced with a single sequential test, same order, same
   token, timestamps in the "Repro" section above (2026-08-19, ~23:27–23:28
   local). Happy to reproduce again with more granular logging on this side
   if that would help isolate which specific backend call in the sequence
   triggers the invalidation.

## Re-test (`sw-shop-front-lambda`, pending)

Repeating the exact repro sequence against a fresh `full`-scope link,
outside any known deploy window, to confirm both findings are closed:

1. Add a tip → `/tip` succeeds.
2. Edit items (add/remove) via "Update order" → `/items` succeeds.
3. Confirm the tip from step 1 is still present after the reload.
4. Confirm the token still works afterward — reload succeeds, a second tip
   change succeeds, no unexpected `403`s on reads or writes.

Result: _pending — update this section once run._

