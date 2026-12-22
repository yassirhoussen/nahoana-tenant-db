# `sw-db-lambda` implementation plan — order self-service `full`/`pay`-scope edits

**Audience:** whoever implements this in `sw-db-lambda`.

**Companion docs:** `docs/ORDER_SELF_SERVICE_EDIT_REQUEST.md` (original design
rationale for the item-edit slice — read that first, then read the "Scope
expanded" note below, since this doc now covers more than that one did),
`docs/ORDER_SELF_SERVICE_TIERS_REQUEST.md` (scope hierarchy, token format —
`read`/`pay` already shipped), `docs/archive/ORDER_SELF_SERVICE_TIERS_BFF_INTEGRATION_GUIDE.md`
(what actually shipped in PR #19 — the 2-value validator this plan extends
to 3).

> **Revision note (this version):** an earlier draft of this doc scoped
> `full` to item add/remove/quantity/product changes only, deliberately
> leaving pickup/delivery-method changes and tip capture unaddressed (both
> ride a different, general update endpoint this doc kept closed). A
> `sw-db-lambda` code review of that draft confirmed several implementation
> issues (§2's price-trust gap, missing `ECOM_ALLOWED_ROUTES` entry, a
> reinvented payment-lock guard that would have silently diverged from the
> existing one, pseudocode referencing classes that don't exist in this
> codebase) — all fixed below. Product then decided pickup/delivery
> switching and tip capture should ship in the same rollout rather than as
> later follow-ups, and — a further revision on top of that — that **tip
> specifically should be reachable at `pay` scope, not gated behind
> `full`**: a `pay_only` tenant already lets the customer pay online, and
> letting them also add a tip before paying is a narrower, lower-risk
> capability than item/delivery editing, not something that should require
> the wider `full` tier. Item add/remove/quantity/product changes and
> pickup/delivery switching stay `full`-only — only tip moved. This is
> reflected by splitting tip into its own endpoint (§3b) rather than folding
> it into the `full`-only items/delivery endpoint (§3a) — see §3b for why a
> single endpoint with mixed per-field scope requirements was rejected.

> **Revision note 2 (this version, 2026-08-19):** a further `sw-db-lambda`
> review of §5's price-trust fix raised an open question — should
> `_build_validated_order_item()`'s catalog-price override be conditional
> (derived-token callers only) or unconditional? Resolved: **unconditional.**
> Checked `sw-admin-console`'s order-edit UI directly — no workflow submits
> an arbitrary plain-item price, so nothing legitimate depends on the old
> behavior. Price flexibility for staff moves to a brand-new, **admin-
> console-only** mechanism instead: a reserved discount-sentinel `item_id`
> (same architectural pattern as the existing tip sentinel) that carries a
> caller-supplied price/amount and is **never** accepted from any derived
> token, `full` included — see §5b. Separately, `discount_ids` (promo-code
> entry, distinct from the sentinel above — an existing mechanism, not a new
> one) is now part of §3a's `full`-scope allowlist, so a customer returning
> via a mailed link can apply a promo code post-creation, matching what
> `sw-shop-front-lambda` already lets a customer do at initial checkout with
> the real `access_token`. Also fixed in this pass: §3a/§3b's pseudocode
> called a nonexistent `InvoiceLogic.resync(invoice_id)` — the real function
> is `InvoiceLogic.resync_invoice_fields(order_id)` (different name **and**
> different argument), `await`ed, per the already-shipped
> `POST /invoices/<invoice_id>/resync` handler.

**Status (updated 2026-12-15): built.** `full` scope, `PUT /orders/update/<id>/items` and `PUT .../tip` exist in this repo. The text below is the original pre-build status: `full` was reserved but not issuable — the live mint endpoint
(`GET /api/orders/<order_id>/link-token`) `400`s on `scope=full` (PR #19 /
integration guide §3). `sw-admin-console`'s `full_self_service` tenant mode
already mints `pay`-scope tokens as a placeholder
(`FULL_SELF_SERVICE_CAPABILITY_LIVE = false` in `src/services/orderLink.js`)
and will start requesting real `full` scope once this plan ships. Confirmed
live against a real `full_self_service` order (`test_orders_b19231`):
today's `pay`-scope-only link correctly `403`s when the customer tries to
add a tip — expected under the current (pre-this-plan) design, and the
reason tip capture is in scope here rather than deferred.

## What this plan covers, and at which scope

Per the target capability described in `ORDER_SELF_SERVICE_TIERS_REQUEST.md`
("customer can change pickup↔delivery, add/remove products, and add tips")
— **this plan covers all three**, plus promo-code entry, split across two
new endpoints at two different required scopes:

| Capability | Endpoint | Required scope |
|---|---|---|
| Add/remove/swap items, change quantities | §3a `PUT /orders/update/<order_id>/items` | `full` |
| Pickup↔delivery switch, delivery date/address/note | §3a `PUT /orders/update/<order_id>/items` | `full` |
| Apply a promo code (`discount_ids`) | §3a `PUT /orders/update/<order_id>/items` | `full` |
| Tip | §3b `PUT /orders/update/<order_id>/tip` | `pay` (also satisfied by `full`, via the hierarchy) |

`pay`-scope tokens (today's `pay_only` tenants, and any `full_self_service`
tenant before `FULL_SELF_SERVICE_CAPABILITY_LIVE` flips) get tip access
immediately once §3b ships — no dependency on `full` becoming issuable at
all. `full`-scope tokens get all three item/delivery/promo capabilities
plus tip, automatically via the scope hierarchy — no special-casing needed
on the tip endpoint for a `full`-scope caller.

**Promo-code entry is customer self-service, but promo-code *creation* is
not.** `discount_ids` on §3a lets a `full`-scope caller attach an existing,
active discount to their own Draft order (same validation `POST
/orders/create` already applies: exists, `is_active`, max one entry) — this
extends today's checkout-time-only promo entry (which requires the real
`access_token`) to the mailed-link return-visit case. It does **not** let a
customer create, activate, or discover a discount — `GET
/api/discounts/lookup?code=<str>` (already ecom-key-reachable, no order
token needed) remains the only way a customer resolves a code to an id;
this endpoint only accepts an id the caller already has.

**Still explicitly out of scope:** the admin-only "virtual discount
product" mechanism described in §5 (a manual, open-price line item staff
can add to reduce an order's total outside the discount-code system) — this
is **never** reachable via any derived token, `full` included; see §5 and
§3a's payload rules for the explicit rejection this requires. Also out of
scope: any field on the general `PUT /orders/update/<order_id>` endpoint
not explicitly allowlisted in §3a/§3b (e.g. client billing-address edits,
admin-only status overrides), and editing an order that already has a
payment recorded (§4).

## 1. Extend the validator — 2-value flat check → 3-value ranked hierarchy

**Shipped today** (PR #19, per the integration guide):

```
function validate_order_token(request, order, required_scope=None):
    provided = request.headers.get("X-Order-Token")
    if not provided:
        return 403
    if sha256(provided) == order.access_token_hash:
        return True
    if required_scope is None:
        return 403
    parts = provided.split(".", 2)
    if len(parts) == 3:
        exp_str, scope, hmac_hex = parts
        if exp_str.isdigit() and scope in ("read", "pay"):
            exp = int(exp_str)
            if exp > current_unix_time() and order.active_order_link_exp == exp:
                expected = hmac_sha256(key=ORDER_LINK_TOKEN_SECRET, message=f"{order.order_id}:{scope}:{exp}")
                if constant_time_equals(expected, hmac_hex):
                    if required_scope == "read" or scope == required_scope:
                        return True
    return 403
```

**Extend to:**

```
SCOPE_HIERARCHY = ["read", "pay", "full"]   # ascending

def scope_satisfies(token_scope, required_scope):
    return SCOPE_HIERARCHY.index(token_scope) >= SCOPE_HIERARCHY.index(required_scope)

def validate_order_token(request, order, required_scope=None):
    provided = request.headers.get("X-Order-Token")
    if not provided:
        return 403
    if sha256(provided) == order.access_token_hash:
        return True   # real access_token — always full access, unaffected
    if required_scope is None:
        return 403    # write endpoints that never accept a derived token, unchanged

    parts = provided.split(".", 2)
    if len(parts) != 3:
        return 403
    exp_str, scope, hmac_hex = parts
    if not exp_str.isdigit() or scope not in SCOPE_HIERARCHY:
        return 403
    exp = int(exp_str)
    if exp <= current_unix_time():
        return 403
    if order.active_order_link_exp != exp:
        return 403   # superseded

    expected = hmac_sha256(key=ORDER_LINK_TOKEN_SECRET, message=f"{order.order_id}:{scope}:{exp}")
    if not constant_time_equals(expected, hmac_hex):
        return 403

    return scope_satisfies(scope, required_scope)
```

Behaviorally identical to the shipped function for every existing
`required_scope` value (`None`, `"read"`, `"pay"`) — the only change is the
equality check becomes a rank comparison, a strict generalization: `pay`
still satisfies `read`, `read` still fails `pay`. No existing call site
needs to change.

**Call sites — no change to the four read handlers or the three permanently-
closed write handlers** (`POST /invoices/create`, `POST /notifications/order-confirmation`,
and the general `PUT /orders/update/<order_id>` endpoint — see §4 for why
that last one stays closed even though delivery/tip fields conceptually
live on it today). The two new endpoints call this at two different
required scopes: §3a (`/items`) with `required_scope="full"`, §3b (`/tip`)
with `required_scope="pay"`.

## 2. Mint endpoint — accept `scope=full`

`GET /api/orders/<order_id>/link-token?exp=<unix_ts>&scope=<read|pay|full>`

```diff
- if scope not in ("read", "pay"):
+ if scope not in ("read", "pay", "full"):
      return 400
```

No other change to the mint handler — `exp` bounds, `active_order_link_exp`
overwrite-on-mint (scope-blind supersession, unchanged from PR #19), auth
(admin-key only), and response shape are all untouched.

## 3a. New endpoint — `PUT /api/orders/update/<order_id>/items` (`full` scope)

Route name is carried over from the original draft (kept for continuity —
rename if `/items` reads as misleading now that the payload also carries
delivery fields; implementer's call, not a hard requirement). This does
not exist on the ecom-key-reachable surface today — new exposure, not a
loosened check. **Tip does not go through this endpoint** — see §3b.

**Accepted payload — explicit allowlist, everything else ignored or
rejected:**

```
{
  "orderItems": [ ... ],       // item add/remove/quantity/product changes only.
                                 // Two sentinel item_ids are rejected (400) if
                                 // present, not silently accepted-and-ignored:
                                 //   - "tip" — see the note below; tip only
                                 //     ever goes through §3b.
                                 //   - the discount-sentinel item_id (see §5)
                                 //     — that mechanism is admin-console-only,
                                 //     never reachable via any derived token,
                                 //     full included. A full-scope caller
                                 //     including it is treated as a probe,
                                 //     same posture as any other
                                 //     non-allowlisted field below.
  "delivery_method": "...",     // optional — pickup<->delivery switch
  "delivery_date": "...",       // optional
  "delivery_address": { ... },  // optional — see risk note below
  "delivery_note": "...",       // optional
  "discount_ids": [ "..." ]     // optional — promo code entry. Same semantics
                                 // as PUT /orders/update/<order_id> today:
                                 // present+non-empty replaces the current
                                 // discount, present+empty clears it, absent
                                 // leaves it unchanged. Same validation as
                                 // POST /orders/create: max one entry (422),
                                 // must exist (404), must be is_active (422).
                                 // This only accepts a discount_id the caller
                                 // already resolved via GET
                                 // /api/discounts/lookup?code=<str> — it is
                                 // not a code-lookup endpoint itself.
}
```

**Why reject a tip sentinel here instead of just letting it through (a
`full`-scope caller could use it either way):** one endpoint, one required
scope, one meaning — if this endpoint silently accepted a tip line too,
"what scope does tip require" would depend on *which* endpoint a caller
happened to use, which is exactly the kind of implicit, per-field scope
logic §3b's design note argues against. §3b is the only place tip is
accepted, for every caller, `full`-scope included.

**Why reject the discount-sentinel item unconditionally, even for a
`full`-scope caller:** unlike tip (which every scope tier eventually gets,
just through a different endpoint), the discount-sentinel mechanism in §5
is a staff-only pricing tool with no customer-facing equivalent at any
scope — there is no companion endpoint that legitimately accepts it from a
derived token. Its price/amount field is caller-supplied by design (that's
the point — it's how staff apply an ad-hoc price reduction), so unlike a
real catalog item it can't be made safe by deriving the value server-side.
The only safe posture is: never accept it outside the admin key, full stop.

Any other top-level key in the request body (client billing fields, status
overrides, anything else the general update endpoint accepts) is **rejected
outright** (`400`), not silently dropped — a mailed-credential caller
sending an unexpected field is more likely to be a bug or a probe than a
legitimate request, and silent-drop would hide either.

**Handler:**

```
PUT /api/orders/update/<order_id>/items
Auth: admin key (existing, unchanged) OR X-Order-Token with required_scope="full"

Handler:
  order = OrderDAO.get_by_id(order_id)                    # 404 if missing
  if not (admin_key_present or validate_order_token(request, order, required_scope="full")):
      return 403

  unknown_fields = set(request.json.keys()) - ALLOWED_FIELDS
  if unknown_fields:
      return 400, { "message": f"Unsupported field(s): {', '.join(unknown_fields)}" }

  # Reuse the existing, already-correct lock check — do not introduce a second,
  # parallel notion of "is this order still editable". order.status != "Draft"
  # is the same guard the admin-facing item-edit path already enforces, and it
  # already implies "zero completed payments" in this codebase (every
  # successful payment moves status off Draft; nothing moves it back except an
  # admin-only override). Re-checked here, atomically, at write time — not just
  # whatever status the storefront saw when it loaded the edit UI.
  if order.status != "Draft":
      return 409, { "message": "This order can no longer be changed online." }

  # Item changes — reuse the same validated-item construction the
  # admin-facing route already has (see §5a/§5b below for the two changes
  # required in that shared function before it's safe to call from here:
  # unconditional catalog-price derivation, and rejecting the discount
  # sentinel for non-admin callers). apply_item_edit rejects both the tip
  # sentinel (item_id: "tip") and the discount sentinel (§5b) with a 400 —
  # tip only ever goes through §3b, discount-sentinel only ever via the
  # admin key.
  if "orderItems" in request.json:
      order = OrderLogic.apply_item_edit(order, request.json["orderItems"])

  # Delivery/pickup changes — reuse the same delivery/pickup validation the
  # admin-facing edit path (and this endpoint's own real-access_token sibling,
  # PUT /orders/update/<order_id>) already applies: market/date availability
  # for pickup, address-shape + date validation for delivery. Do not
  # reimplement this validation a third time.
  if any(k in request.json for k in ("delivery_method", "delivery_date", "delivery_address", "delivery_note")):
      order = OrderLogic.apply_delivery_edit(order, request.json)

  # Promo code — same present/absent/empty semantics as PUT /orders/update/<order_id>
  # today (CLAUDE.md "Discount IDs on orders"): present+non-empty replaces,
  # present+empty clears, absent leaves unchanged. Same validation POST
  # /orders/create already applies — reuse it, don't reimplement.
  if "discount_ids" in request.json:
      order = OrderLogic.apply_discount_ids(order, request.json["discount_ids"])
      # max one entry -> 422; discount not found -> 404; discount not
      # is_active -> 422 — same responses POST /orders/create already gives.

  # Same transaction as the writes above — order.status is re-checked once,
  # not once per field group, so a payment landing between the item write and
  # the delivery write can't leave the order half-updated.
  await InvoiceLogic.resync_invoice_fields(order.order_id)   # async — takes
  # order_id, not invoice_id; see §6 note. Named resync_invoice_fields in the
  # real codebase (invoice_management.py's /resync handler), not "resync" —
  # do not copy this pseudocode's earlier name/argument as literal code.

  summary = await OrderLogic.calculate_order_summary(order)   # async — see §6 note
  return 200, {
      "message": "Order updated",
      "data": {
          "order_id": order_id,
          "order_total": summary.order_total,
          "balance_due": summary.balance_due,
          "orderItems": order.orderItems,
          "discount_ids": order.discount_ids,
          "delivery_method": order.delivery_method,
          "delivery_date": order.delivery_date
      }
  }
```

**Delivery-address risk — accepted, not mitigated further, name it
explicitly.** A `full`-scope order-view link is, by design, a mailed,
forwardable credential (same class as the `pay`-scope restriction
established in PR #19). Someone other than the intended customer who
obtains the link (forwarded email, shared inbox, intercepted) could redirect
the delivery address on an unpaid order to themselves. This is a real,
new-with-this-plan risk surface — the same order-scoped read/pay actions
don't carry this specific risk (viewing/paying doesn't let you redirect
goods). Two considerations, not fully resolved here — flag for product/security
sign-off before shipping, don't treat as silently accepted by writing this
paragraph:
- The existing delivery validation (address-shape, date, `max_distance_km`)
  applies unchanged — this doesn't relax any existing check, it only extends
  *who* can trigger it.
- Consider whether staff-facing order views should surface "delivery address
  changed via customer link" distinctly (e.g. an audit note), so a redirected
  delivery is visible to a human before fulfillment, not just silently
  accepted. Not a hard requirement of this plan, but worth a decision before
  go-live given the fraud vector above.

**`ECOM_ALLOWED_ROUTES` — explicit line item, do not skip.**
`PUT /api/orders/update/<order_id>/items` is **not** in
`_DEFAULT_ECOM_ALLOWED_ROUTES` today. Without adding it there, `check_api_key()`'s
middleware `403`s the ecom key before the request ever reaches this handler
— all of §1's validator logic would be dead code in practice. Add the route
to that allowlist as part of this same change.

## 3b. New endpoint — `PUT /api/orders/update/<order_id>/tip` (`pay` scope)

**Design note — why a separate endpoint instead of a lower `required_scope`
on §3a for just the tip field:** mixing per-field scope requirements inside
one endpoint (e.g. "`pay` is enough if the payload only touches `tip`, but
`full` is required the moment `orderItems`/delivery fields are present")
means the auth decision depends on request *content*, not just the route —
easy to get wrong once, and every future field added to that endpoint has to
remember to re-derive the right minimum scope. A dedicated endpoint makes
the required scope a static property of the route, checked the same way
every other endpoint in this system already is.

**Accepted payload — deliberately minimal, no `orderItems` array at all:**

```
{ "tip_amount": 12.50 }
```

A `pay`-scope caller never gets to submit a raw `orderItems` array here —
the endpoint only ever accepts a bare numeric amount and builds/replaces the
tip line item server-side. This closes off any path for a `pay`-scope token
to smuggle a real item change in under cover of "it's just a tip update"
(which a shared `orderItems`-array payload would have made possible if this
endpoint reused §3a's shape).

```
PUT /api/orders/update/<order_id>/tip
Auth: admin key OR X-Order-Token with required_scope="pay"
      (real access_token already covered unconditionally by validate_order_token)

Handler:
  order = OrderDAO.get_by_id(order_id)                    # 404 if missing
  if not (admin_key_present or validate_order_token(request, order, required_scope="pay")):
      return 403

  tip_amount = request.json.get("tip_amount")
  if tip_amount is None or not is_number(tip_amount) or tip_amount < 0:
      return 400, { "message": "tip_amount must be a non-negative number" }
  # Sanity bound, not a hard security requirement — this isn't an
  # underpayment exploit the way §5's price-trust gap is (the customer is
  # setting their own discretionary tip, confirmed again at Pay Now), but a
  # server-side upper bound (e.g. tip_amount capped relative to order
  # subtotal) is cheap insurance against a fat-fingered or malformed request
  # producing a wildly wrong total. Exact bound left to whoever implements —
  # not specified here.

  if order.status != "Draft":
      return 409, { "message": "This order can no longer be changed online." }

  # Internally replaces or removes the tip sentinel line item (tip_amount == 0
  # removes it) — same sentinel shape sw-ecom-lambda already sends today for
  # real-access_token customers, just server-constructed here instead of
  # caller-supplied.
  order = OrderLogic.set_tip(order, tip_amount)

  await InvoiceLogic.resync_invoice_fields(order.order_id)   # async, order_id — see §3a/§6 note
  summary = await OrderLogic.calculate_order_summary(order)
  return 200, {
      "message": "Tip updated",
      "data": {
          "order_id": order_id,
          "order_total": summary.order_total,
          "balance_due": summary.balance_due,
          "tip_amount": tip_amount
      }
  }
```

**`ECOM_ALLOWED_ROUTES` — same requirement as §3a, don't forget the second
route.** `PUT /api/orders/update/<order_id>/tip` also needs adding to
`_DEFAULT_ECOM_ALLOWED_ROUTES` — easy to add the items route and forget this
one since they're introduced in the same plan; called out separately here
so it isn't missed.

## 4. What must NOT change

- **`PUT /orders/update/<order_id>`** (the general, pre-existing update
  endpoint — different route from both new endpoints above) — **no change.**
  That endpoint's field surface is broader than §3a/§3b's explicit
  allowlists (client billing address, discounts, and whatever else it
  accepts today) and none of it has been reviewed for a mailed-credential
  caller. Real `access_token`/admin key keep using it exactly as today; a
  derived token — `full` included — never gets access to it directly.
  §3a/§3b reimplement only the specific fields they explicitly allowlist,
  via the same underlying logic, not by opening this endpoint itself.
- `POST /invoices/create`, `POST /notifications/order-confirmation` — no
  change, unaffected by `full`/`pay` scope existing.
- The four **read** endpoints — unaffected; `full` and `pay` both already
  satisfy `read` via the hierarchy.
- `POST /payments/create` — unaffected; still gated on `pay` (which `full`
  also satisfies) — this plan doesn't touch it, just notes that a `pay`-scope
  token was always able to reach it, same as it can now also reach §3b.
- Real `access_token` / admin key — completely unaffected at any scope.
- **The discount-*sentinel* mechanism (§5)** — never part of either new
  endpoint's allowlist, at any scope. `full`-scope §3a explicitly `400`s if
  it appears in `orderItems` (see §3a's payload rules). This is the one
  piece of order pricing that stays admin-console-only, permanently — not a
  temporary gap to close later.
- **Discount-*code* entry (`discount_ids`)** — unlike the sentinel above,
  this **is** part of §3a's allowlist for `full`-scope callers (see §3a).
  Listed here only to avoid confusion with the bullet above: two different
  mechanisms, one customer-facing, one not.

## 5. Must-fix before this ships to the ecom key — price trust gap, and the discount-sentinel mechanism

This applies to §3a only — §3b's tip endpoint never calls
`_build_validated_order_item()` or accepts an `orderItems` array at all, so
it isn't exposed to any of this.

### 5a. Real catalog items — price is now always server-derived, unconditionally

`_build_validated_order_item()` (the function §3a's item-edit path reuses)
today only derives price from the item master when `option_id` **and**
`customizations` are both present. For a plain item with no option, it
trusts the client-supplied `price` field outright. That's fine for the
admin key today only because nothing currently depends on it — **confirmed**
by checking `sw-admin-console`'s order-edit UI (`lineitem_builder.js`):
every submitted line price is computed client-side from `item.price` /
`option.price` (the catalog), never operator-typed. There is no legitimate
admin-console workflow that relies on submitting an arbitrary plain-item
price.

**Resolved: the fix is unconditional, not gated to derived-token callers.**
`_build_validated_order_item()` must derive price from the item master
server-side for every real catalog item, customized or not, regardless of
which auth form the caller used. This tightens the existing admin-facing
path too (confirmed safe to do, per the above) — there is no remaining path
for *any* caller to set an arbitrary price on a real catalog item after
this ships. Price flexibility for staff moves entirely to §5b below.

### 5b. New: admin-only "virtual discount product" (open-price sentinel)

Product decision, resolved during `sw-db-lambda`'s review of this plan:
instead of leaving any door open for a real item's price to be
caller-supplied, staff who need to apply an ad-hoc price reduction (a
negotiated deal, a goodwill credit, anything the discount-code engine
doesn't already model) add a **new sentinel line item** to the order —
same architectural pattern as `OrderLogic.TIP_SENTINEL`, a reserved
`item_id` (name TBD — e.g. `OrderLogic.DISCOUNT_SENTINEL`) that bypasses
the catalog lookup entirely and carries a caller-supplied
price/amount field, exactly like the tip sentinel already does.

**The critical property that makes this safe: it is created by
`sw-admin-console` only, never by `sw-shop-front-lambda`, and is never
accepted from any derived `X-Order-Token` — not `read`, not `pay`, not
`full`.** Unlike tip (open to every scope tier, just through a dedicated
endpoint), there is no customer-facing equivalent of this mechanism at any
scope. `_build_validated_order_item()` must recognize this sentinel
`item_id`, skip catalog-price derivation for it exactly like it already
skips it for `item_id == "tip"`, **and additionally reject it outright
(`400`) whenever the caller is not the admin key** — see §3a's payload
rules for where this check needs to live (the same function is reachable
from both the admin-only general update endpoint and the derived-token
`full`-scope `/items` endpoint, so the auth-type check has to happen
wherever `orderItems` is validated, not just at the route level).

**Open items for whoever implements this, not resolved here:**
- Exact reserved `item_id` value and taxability default (mirrors
  `TIP_TAXABLE`'s pattern — a `DISCOUNT_TAXABLE`-style config, or always
  non-taxable, is a product call).
- Whether the amount is a flat reduction, a percentage, or either — the tip
  sentinel precedent is a flat amount; a percentage-based version would need
  its own resolution logic in `itemized_lines()`.
- Sign convention (does staff enter a positive "amount to reduce by," or a
  negative line price directly) — pick whichever is less error-prone for
  the admin-console UI to construct.

## 6. Implementation notes (not design decisions — flagging for whoever builds this)

- **`OrderLogic.apply_item_edit` / `OrderLogic.apply_delivery_edit` /
  `OrderLogic.apply_discount_ids` / `OrderLogic.set_tip` are not drop-in
  calls.** Per this codebase's actual shape (Handlers → Business Logic
  (`OrderLogic`, `InvoiceLogic`) → DAO), the current item-edit and
  discount-validation logic lives inline inside the admin-facing handlers
  (`update_order_items`, `create_order`), not extracted into functions both
  auth paths can call. Making §3a/§3b actually reuse existing logic (rather
  than duplicate it) requires first extracting that inline logic — real, if
  modest, refactor work, not a rename exercise. Same applies to whatever
  inline delivery-validation and tip-line-construction logic exists in the
  admin/real-access_token path today — `set_tip` in particular may not exist
  as a named function anywhere yet if tip is currently built inline wherever
  `submitEdit`'s equivalent lives server-side; confirm before assuming it's
  a rename.
- **`InvoiceLogic.resync_invoice_fields` is the real function name — not
  `InvoiceLogic.resync`.** It's `await`ed today in the existing `POST
  /invoices/<invoice_id>/resync` handler and takes an **order_id**, not an
  invoice_id — §3a/§3b's pseudocode above already reflects this, called out
  again here since an earlier draft of this plan had both the name and the
  argument wrong.
- **`calculate_order_summary` and `resync_invoice_fields` are both async**
  and part of the geocoding call chain this codebase has already flagged as
  a recurring source of missed-await bugs when a new caller joins the
  chain. No plan-level action needed, just make sure whoever wires §3a's and
  §3b's response construction awaits both correctly.
- **`tip_amount` should go through `safe_decimal()` before comparison or
  storage**, not a raw numeric/float comparison — this codebase's existing
  convention (CLAUDE.md's "Decimal serialization" note) exists specifically
  because raw floats sent to DynamoDB have already caused bugs once. §3b's
  `tip_amount < 0` check should be `safe_decimal(tip_amount) < 0` (or
  equivalent), not a bare Python comparison on whatever type the JSON body
  happened to deserialize to.

## 7. Verification

1. Mint: `GET /api/orders/<order_id>/link-token?exp=&scope=full` with the
   admin key → `200` + a token whose embedded scope is `full`. (End-to-end
   `full`-scope testing via a real minted link is blocked until
   `sw-admin-console` flips `FULL_SELF_SERVICE_CAPABILITY_LIVE`, but the
   mint call and everything downstream of it are testable directly against
   `sw-db-lambda` regardless. §3b's `pay`-scope tip capability has **no**
   such dependency — `pay_only` tenants already mint `pay`-scope tokens
   today, so tip testing against a real, currently-live link is possible
   the moment §3b ships, independent of `full` shipping at all.)
2. Hierarchy on §3a: `full`-scope token → succeeds on `/items`. `read`- and
   `pay`-scope tokens → both `403` on `/items` (this is the one endpoint
   `pay` does *not* satisfy, despite satisfying everything else `full`
   does — worth its own explicit check since it's the exception to the
   hierarchy's usual "higher always works" pattern from a caller's
   perspective).
3. Hierarchy on §3b: `pay`-scope token **and** `full`-scope token → both
   succeed on `/tip`. `read`-scope token → `403` on `/tip`.
4. **Ecom-key reachability:** confirm both
   `PUT /api/orders/update/<order_id>/items` and
   `PUT /api/orders/update/<order_id>/tip` are actually reachable with the
   ecom key (i.e. both were added to `ECOM_ALLOWED_ROUTES`) — a regression
   here would silently `403` every request before the validator even runs,
   and every other test in this list would still pass in isolation, masking
   it. Check both routes independently — adding one and forgetting the
   other is the likely failure mode given they ship together.
5. Item-edit success: order with `status == "Draft"`, `full`-scope token,
   `orderItems` in payload → `200`, items updated, response includes
   recomputed `order_total`/`balance_due`, linked invoice reflects the new
   total without a separate call.
6. **Tip sentinel rejected on `/items`:** `full`-scope token, `orderItems`
   containing an `item_id: "tip"` line → `400`, confirming §3a's payload
   note held in the actual implementation (tip must go through §3b even for
   a `full`-scope caller).
7. **Price-trust fix:** submit a plain (no `option_id`) real item with a
   client-supplied `price` far below its catalog price → confirm the
   catalog price is used, not the submitted one, regardless of auth form
   (admin key and `full`-scope token both).
7a. **Discount-sentinel rejected on `/items` for a `full`-scope token:**
    submit `orderItems` containing the discount-sentinel `item_id` with a
    `full`-scope token → `400`, no write. Repeat with the admin key → the
    sentinel line is accepted and its caller-supplied price/amount is
    applied as-is (confirms the rejection is auth-type-gated, not a blanket
    removal of the mechanism itself).
7b. **`discount_ids` success and validation on `/items`:** `full`-scope
    token, `{"discount_ids": ["<valid, active discount_id>"]}` on a Draft
    order with no existing discount → `200`, discount applied, reflected in
    `discounted_subtotal`/`discount_total` in a subsequent `GET
    /orders/full/<id>` call. Repeat with an unknown id → `404`; an inactive/
    expired id → `422`; two ids → `422`; `{"discount_ids": []}` on an order
    that already has a discount → discount cleared; `discount_ids` omitted
    entirely → existing discount (if any) left unchanged.
8. Delivery-switch success: `full`-scope token, payload with only
   `delivery_method`/`delivery_date`/`delivery_address` (pickup → delivery)
   → `200`, order's delivery fields updated, same address/date validation
   as the real-`access_token` path applies (reject an out-of-range address,
   a past date, etc., identically).
9. Tip success: `pay`-scope token, `{"tip_amount": 5.00}` on `/tip` → `200`,
   tip reflected in `order_total`. Repeat with a `full`-scope token → same
   result. Repeat with `tip_amount: 0` on an order with an existing tip →
   tip removed, `order_total` decreases accordingly.
10. Tip payload rejection: `pay`-scope token, `/tip` with a negative
    `tip_amount`, a non-numeric `tip_amount`, or an `orderItems` key present
    in the body → `400` on all three, no write.
11. Unknown-field rejection on `/items`: `full`-scope token, payload
    including a `discount_code` (or any other non-allowlisted field) →
    `400`, no partial write of the allowlisted fields either.
12. **Payment-lock rejection (critical case), both endpoints:** record a
    non-refunded payment against the order via the normal staff flow, retry
    an items/delivery edit on `/items` (`full`-scope token) and a tip update
    on `/tip` (`pay`-scope token) → `409` on both, nothing changed either
    way.
13. **Resync consistency:** confirm the invoice resync's own precondition
    (`order.status != "Draft"` on `POST /invoices/<invoice_id>/resync`) can
    never independently fail when either endpoint's own guard already
    passed — both endpoints now check the same condition, so this should be
    structurally impossible; verify it stays that way rather than assuming
    it.
14. **General endpoint stays closed:** `full`-scope token (and separately, a
    `pay`-scope token) against `PUT /orders/update/<order_id>` (the general
    endpoint, neither `/items` nor `/tip`) → `403` in both cases, confirming
    §4 held in the actual implementation.
15. Cross-order rejection: `full`-scope token minted for order A against
    order B's `/items` endpoint, and a `pay`-scope token minted for order A
    against order B's `/tip` endpoint → `403`/`404` in both cases.
16. Tamper/expiry/supersession: flip a hex char, past `exp`, and re-mint
    (any scope) superseding an earlier token → `403` on the next use of the
    old token, for both a superseded `full`-scope token (against `/items`)
    and a superseded `pay`-scope token (against `/tip`).
17. Real `access_token` and admin key: confirm both still reach `/items` and
    `/tip` directly and every other endpoint they already could — this plan
    is additive only.

## 8. Documentation sync (required before merge)

Add a revision-history row and both new endpoints
(`PUT /api/orders/update/<order_id>/items` — field allowlist including
`discount_ids`, `full` scope required; `PUT /api/orders/update/<order_id>/tip`
— `tip_amount` payload, `pay` scope required) to `API_CONTRACT.md`, copy to
`sw-admin-console/API_CONTRACT.md` and `sw-shop-front-lambda/API_CONTRACT.md`,
and update this repo's `CLAUDE.md` order-self-service section. Explicitly
note in that sync:
- **Which scope unlocks which capability** — `full` covers items,
  delivery/pickup switching, and promo-code entry; `pay` (and,
  transitively, `full`) covers tip — since this is the one place in the
  whole self-service design where the hierarchy's usual "higher scope, more
  access" pattern has an exception a reader could otherwise assume doesn't
  exist (`pay` reaching `/tip` but not `/items`, even though `full` reaches
  both).
- **The discount-sentinel mechanism (§5b) is admin-console-internal and
  intentionally undocumented in the public-facing sense** — it's not part
  of either new endpoint's contract, never accepted from any derived token,
  and has no `sw-ecom-lambda`/`sw-shop-front-lambda` touchpoint at all. It
  still needs an internal note in `CLAUDE.md` (so future readers understand
  why `orderItems` validation has an admin-only-item_id carve-out), but it
  is explicitly **not** something to add to `API_CONTRACT.md`'s customer-
  facing endpoint documentation, and not something to sync to
  `sw-shop-front-lambda` at all.

## 9. Known gap — `sw-shop-front-lambda` doesn't call either new endpoint yet

Flagging this so `sw-db-lambda` doesn't assume real end-to-end testing (a
browser hitting `/o/:order_id`, editing items, applying a promo, or adding a
tip through the actual page) is possible the moment this plan ships — it
isn't, until a separate `sw-shop-front-lambda` change lands.

Traced directly against this repo's current code: every customer-facing
write path on the order-view page — item edits ("Forgot something?"),
pickup/delivery switching, promo apply, and the tip control — funnels
through **one** shared internal call, `OrderController.edit()`, which hits
`Order.UPDATE`, i.e. the **general** `PUT /orders/update/<order_id>`
endpoint (§4's "must NOT change" endpoint). Specifically:
`OrderController.applyPromo()` builds a full order snapshot (`client_id`,
`delivery_method`, `delivery_date`, `delivery_address`, `orderItems`,
`discount_ids`, etc.) and calls `this.edit(...)` → `Order.UPDATE`, not the
new `/items` endpoint. `submitEdit()` (the item/delivery edit path) and the
tip control's fetch both do the same.

**Net effect:** none of this repo's existing UI can reach `/items` or `/tip`
today, at any scope. A `full`/`pay`-scope-only visitor (no real
`access_token`) still gets `403` on every one of these actions through the
current UI, even after this plan ships on `sw-db-lambda` — not because
anything in this plan is wrong, but because the consumer side hasn't been
built. That work is `sw-shop-front-lambda`'s own follow-up (rewiring
`applyPromo()`/`submitEdit()`/the tip control to target `/items`/`/tip` when
only a derived token is held), tracked separately from this doc. Verification
item 4 (ecom-key reachability) and items 5–17 can all be exercised directly
against `sw-db-lambda` (curl/Postman with a minted token) independent of
this gap — only a real browser-driven, page-level test is blocked on it.

**Not a deploy-ordering hazard — safe to ship independently.** Contrast this
with the earlier capacity-token rollout's "Coordinate the BFF deploy" item
in `TODO.md` (`__BLOCKED__`, since deploying that change first actively
broke the storefront by turning every order-scoped call into an immediate
`403`). This gap is different in kind: shipping `/items`/`/tip` on
`sw-db-lambda` **before** `sw-shop-front-lambda` catches up changes nothing
about current behavior — every existing customer action still goes through
`Order.UPDATE` exactly as it does today, still succeeds for a real-
`access_token` visitor exactly as it does today, and still `403`s for a
derived-token-only visitor exactly as it does today. The new endpoints
simply sit unused, reachable only via direct API calls (admin key, or a
manually-attached derived token), until the storefront is rewired to call
them. No sequencing constraint, no need to hold this plan back waiting on
`sw-shop-front-lambda`, and no risk of regressing existing traffic either
way.

**Tracking:** this follow-up is not yet tracked anywhere as of this
writing. Whoever picks up the `sw-shop-front-lambda` side should add an
entry to that repo's own `TODO.md` (or a short consumption-plan doc,
matching the pattern `docs/ORDER_VIEW_LINK_TOKEN_SHOPFRONT_CONSUMPTION_PLAN.md`
already set for the read/pay-scope rollout) referencing this section, so it
doesn't silently fall through once this plan merges.
