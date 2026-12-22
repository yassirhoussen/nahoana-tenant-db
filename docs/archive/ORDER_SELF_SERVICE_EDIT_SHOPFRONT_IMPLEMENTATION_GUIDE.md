# `sw-shop-front-lambda` implementation guide — full-scope order self-service edits

**Status:** the `sw-db-lambda` side is implemented — PR
[#23](https://github.com/yassirhoussen/sw-db-lambda/pull/23), branch
`feature/order-self-service-edit`, not yet merged to `main`. This guide is
the concrete, code-level handoff for the `sw-shop-front-lambda` side: what
exists today (traced directly against `src/controller/OrderController.js`
and `src/views/public/js/order-view.js`), exactly what has to change, and
one real bug this tracing found in the existing error-handling path that
blocks the new backend's error responses from ever reaching the browser.

**Companion docs:** `docs/archive/ORDER_SELF_SERVICE_EDIT_DB_LAMBDA_IMPLEMENTATION_PLAN.md`
(the backend design/rationale), `docs/archive/ORDER_SELF_SERVICE_TIERS_BFF_INTEGRATION_GUIDE.md`
(the earlier read/pay-scope handoff — same structure, this is its sequel),
and this repo's own `docs/ORDER_VIEW_LINK_TOKEN_SHOPFRONT_CONSUMPTION_PLAN.md`
§9 (flags this exact gap at a design level; this doc is the follow-through).

---

## 1. What's now available on `sw-db-lambda`

| Capability | Endpoint | Required scope |
|---|---|---|
| Item add/remove/quantity/product changes, pickup↔delivery switch, promo code | `PUT /api/orders/update/<order_id>/items` | `full` |
| Tip | `PUT /api/orders/update/<order_id>/tip` | `pay` (also satisfied by `full`) |

Both also accept the **admin key**, and both also accept the **real
`access_token`** — `order_access_allowed()` checks the real token first,
unconditionally, before any scope logic runs, so a checkout-session
customer with their own `access_token` can call either endpoint too, not
just a mailed `full`/`pay`-scope link holder. **This means you do not need
to know or care which credential `window.ORDER_TOKEN` actually is** — call
the new endpoints the same way regardless, whether the visitor arrived via
checkout (`access_token`) or a mailed link (`t`). One code path, not two.

## 2. What exists today, traced directly

Confirmed by reading the actual source, not inferred:

- **`submitEdit()`** (`OrderController.js:362`) — item/delivery edits
  (including tip, folded into `orderItems` as the `tip` sentinel line) —
  builds `editBody` and calls `this.edit(...)` → `Order.UPDATE` →
  **general** `PUT /orders/update/<order_id>`.
- **`applyPromo()`** (`OrderController.js:745`) — same pattern, also via
  `this.edit(...)` → `Order.UPDATE`.
- **`edit()`** (`OrderController.js:574`) — the shared internal call both
  of the above use. Sends `{...orderData, order_id: orderId}` as the
  request body to `Order.UPDATE`, unmodified.
- **The tip control** (`order-view.js:929`) posts directly to
  `/order/edit/${orderData.order_id}` — i.e. `submitEdit()` — with a
  payload built the same way as a full item edit, just with the `tip`
  sentinel line added/removed in `orderItems`.

**None of this reaches the new endpoints.** Every one of these calls the
general `PUT /orders/update/<order_id>` today, which — per the backend
plan's §4 "what must NOT change" — stays real-`access_token`/admin-key-only
forever, at any scope. A visitor authenticated only via a `t` link (no
stored `access_token`) gets `403` on all of these today, and will continue
to after `sw-db-lambda`'s PR #23 merges, until this repo is updated. **This
is not a deploy-ordering hazard** — nothing currently working breaks either
way; the new routes just sit unused until wired up.

## 3. Exact payload transformation required — the part most likely to be gotten wrong

`editBody` (built in `submitEdit()`) and `applyPromo()`'s inline body both
send:

```js
{
  client_id, delivery_method, delivery_date, same_as_billing,
  delivery_address, delivery_note, orderItems, order_total, status, notes,
  discount_ids  // applyPromo only
}
```

The new `PUT .../items` endpoint has a **strict allowlist** — `client_id`,
`same_as_billing`, `order_total`, `status`, and `notes` are **not** on it,
and an unrecognized field gets a flat `400 "Unsupported field(s): ..."`,
**not** silently ignored the way the general endpoint has always treated
extra fields. **Do not point the existing `editBody` construction at the
new endpoint as-is — it will `400` on every single call.** Build a new,
narrower body:

```js
{
  orderItems,        // unchanged — but see §4, tip sentinel is now rejected here
  delivery_method,
  delivery_date,
  delivery_address,
  delivery_note,
  discount_ids       // omit entirely if not changing it — present+empty clears, absent leaves unchanged
}
```

`order_id` is tolerated if present (the backend ignores it, reading the URL
param instead) but isn't required in the body at all — the URL already has
it.

`client_id`, `same_as_billing`, `order_total`, `status`, `notes` are **not
needed** by the new endpoint — none of them were ever read by the backend
handler this replaces either (confirmed: the general endpoint's actual
handler in `order_management.py` never touches `client_id`/`status`/`notes`
— they were always dead weight in the outgoing payload, just never
rejected). Dropping them is not a functional loss.

## 4. Tip: use the new dedicated endpoint, don't fold it into `orderItems` anymore

The new `PUT .../tip` endpoint takes exactly:

```js
{ "tip_amount": 12.50 }   // 0 removes the tip line
```

`order_id` is tolerated in the body too (found live-testing: an initial
version of this endpoint rejected it with `400`, unlike `/items`, which
already tolerated it from day one — fixed to match). Not required either
way — the URL param is authoritative.

**The new `/items` endpoint now rejects a `tip` sentinel line in
`orderItems` outright (`400`), even for the admin key** — tip has exactly
one entry point from here on. This means:

- The tip control (`order-view.js:895-937`) should stop building a full
  `orderItems` array with a `tip` line spliced in, and instead `PUT` to
  `/api/orders/update/<order_id>/tip` (via whatever this repo's proxy
  route to that path ends up being — see §6) with just `{ tip_amount }`.
  This is a strict simplification of that function — no need to
  reconstruct `existingItems`, `delivery_method`, `delivery_date`, etc. at
  all for a tip-only change.
- `submitEdit()`'s `isTipOnlyEdit` detection block
  (`OrderController.js:393-408`) becomes **dead code** once the tip
  control stops routing through `submitEdit()` — nothing else in this
  repo constructs a `tip` sentinel line for `orderItems` today (confirmed:
  the only two write sites are the tip control itself and, downstream,
  `submitEdit()`/`applyPromo()`, neither of which add a tip line on their
  own). Safe to delete once the tip control is migrated, not before.

**You do not need to preserve an existing tip when calling `PUT
.../items`.** An earlier version of `/items` replaced `orderItems`
wholesale, which — combined with the endpoint's own rule that a caller can
never include a `tip` line in that payload — meant an item or delivery edit
silently wiped whatever tip was set moments earlier via `PUT .../tip`.
Found live-testing against `test-sw-db-lambda` (tip added, then an
unrelated item edit erased it) and fixed server-side in the same PR: any
existing tip line is now carried forward automatically across an
`orderItems` replace. No client-side handling needed — just don't include
`tip` in the `/items` payload, same as already documented above.

## 5. Real bug found while tracing this: `edit()` collapses every error into a flat 500

`OrderController.js:574`'s `edit()`:

```js
if (!updateResponse || updateResponse.status >= 400 || updateResponse.error)
    return !muted ? res.status(500).json({ error: "Failed to update order" })
        : { error: "Failed to update order" };
```

**Any** non-2xx response from `sw-db-lambda` — `400`, `403`, `404`, `409`,
`422` — becomes a generic `500 "Failed to update order"`, with the real
status code and message discarded. This is a **pre-existing** bug, not
something PR #23 introduces, but PR #23 makes it materially worse: the new
endpoints deliberately distinguish `409` ("order is no longer editable —
show a fresh read-only view, don't let the customer retry blindly") from
`422` (validation failure — fixable, let them correct and resubmit) from
`400` (malformed request). If `edit()` (or whatever replaces it for the new
endpoints) keeps collapsing everything to `500`, none of that distinction
reaches the browser, and the customer sees a generic failure regardless of
which case actually happened.

**Recommended fix, in scope for this same change:** whichever function ends
up calling the new endpoints (a new method, or a rewritten `edit()`) should
propagate `updateResponse.status` and the real `error`/`message` body
through to the browser response, rather than flattening to `500`. This
matters most for `409` specifically — the storefront needs to distinguish
"transient failure, safe to retry" from "the order changed underneath you,
reload and show read-only" per the backend plan's verification checklist.

## 6. Route wiring

`sw-admin-console`'s `routes.js` already has:
```js
EDIT_ORDER_ITEM: { METHOD: "PUT", ROUTE: "/api/orders/update/{{order_id}}/items" }
```
This repo needs the equivalent config entry pointing at the same URL (no
change needed on `sw-db-lambda`'s side — the route already exists and now
accepts a `full`-scope token too), plus a **new** entry for the tip
endpoint:
```js
UPDATE_TIP: { METHOD: "PUT", ROUTE: "/api/orders/update/{{order_id}}/tip" }
```
(naming/placement is this repo's own convention to follow — not
prescribed here).

Both routes are already present in `sw-db-lambda`'s `ECOM_ALLOWED_ROUTES`
(PR #23) — no coordination needed there.

## 7. Response shape — what actually needs to be read

Both new endpoints return:
```json
{
  "message": "...",
  "data": {
    "order_id": "...",
    "order_total": "434.66",
    "balance_due": "434.66",
    "orderItems": [...],        // /items only
    "discount_ids": [...],      // /items only
    "delivery_method": "...",   // /items only
    "delivery_date": "...",     // /items only
    "tip_amount": "...",        // /tip only
    "summary": {
      "pre_discount_total": "...", "discounted_subtotal": "...",
      "discount_total": "...", "tax": "...",
      "total_before_charge": "...", "total_after_charge": "...",
      "balance_due": "..."
    }
  }
}
```

**Why `summary.discount_total` was added specifically:** traced
`applyPromo()`'s existing success path — it reads
`updateResult.data?.summary?.discount_total` to build the "Promo code
applied — $X off" response (`OrderController.js:800`). The new endpoint's
response was originally narrower and would have silently broken this
(`appliedDiscount` always `null`/`undefined`) — fixed on the `sw-db-lambda`
side before merge, so `applyPromo()`'s existing read of that field works
unchanged once pointed at the new endpoint.

Beyond that: `submitEdit()`'s and `applyPromo()`'s HTTP responses to the
*browser* both already set `reload: true` and don't otherwise forward
`updateResult.data` field-by-field — the browser does a full page reload
(`reloadOrderView()`) and re-fetches fresh order state via
`Order.GET_FULL` afterward regardless. So beyond `summary.discount_total`,
no other field-level compatibility work should be needed.

## 8. What NOT to change

- **`GET /o/:order_id` page load / `Order.GET_FULL`** — untouched, no
  change on either side.
- **The general `PUT /orders/update/<order_id>` endpoint** — stays exactly
  as it is; not being deprecated, just no longer the target for these three
  flows. Don't remove `Order.UPDATE` from `routes.js` — nothing here
  requires it.
- **`/pay-balance/:invoice_id`** (`X-Pay-Link-Token` flow) — entirely
  separate, unrelated to this change.

## 9. Verification (browser-level, once wired up)

1. Edit items on a Draft order via a mailed `full`-scope link (no stored
   `access_token`) → succeeds (previously `403`).
2. Same, via a real checkout `access_token` → still succeeds, unchanged
   behavior from the customer's point of view.
3. Apply a promo code the same way (both credential types) → succeeds,
   `discount_total` renders correctly in the confirmation message.
4. Add/change/remove a tip via a `pay`-scope-only link (tenant in
   `pay_only` mode, no `full`) → succeeds on the new `/tip` endpoint even
   though the same visitor would `403` on `/items`.
5. Attempt an item edit with a `pay`-scope-only link → `403` (matches the
   scope table in §1 — `pay` does not satisfy `/items`'s `full` requirement).
6. Record a payment against the order (staff flow), then retry any of the
   above → `409` from the backend; confirm the browser shows something
   more specific than a generic failure (depends on §5's fix landing).
7. Pickup→delivery switch through the new endpoint, both credential types
   → same delivery validation (address shape, distance, date) as before.
