# Backend/storefront request — tenant-configurable order self-service tiers

**Audience:** whoever implements the `sw-db-lambda` and `sw-ecom-lambda` /
`sw-shop-front-lambda` sides of this; also required reading for anyone
extending `sw-admin-console`'s order-view link token feature further.

**Drafted:** 2026-08-14. Extends `docs/ORDER_VIEW_LINK_TOKEN_REQUEST.md` and
its two implementation plans
(`docs/archive/ORDER_VIEW_LINK_TOKEN_DB_LAMBDA_IMPLEMENTATION_PLAN.md`,
`docs/ORDER_VIEW_LINK_TOKEN_SHOPFRONT_CONSUMPTION_PLAN.md`) — read those
first. This doc assumes the read-only, single-live, cancellation-revoked
order-view link token described there is implemented.

## The problem

The order-view link token was deliberately hardened to **read-only**
(§ security review, `ORDER_VIEW_LINK_TOKEN_DB_LAMBDA_IMPLEMENTATION_PLAN.md`'s
amendment) — a mailed, unrevoked-until-superseded credential should not be
able to write a payment record. That's still the right default. But it
means every tenant, regardless of how much they trust letting customers
self-serve, gets the same maximally-cautious behavior: a customer can view
their order online, but paying (and any future self-service capability)
always requires a call to staff.

Real tenants want different points on this spectrum:
- A small, low-volume tenant may prefer everything to go through a phone
  call — no online payment at all, full control.
- Most tenants want the obvious win: let the customer pay online without
  tying up staff time, but still handle add/remove-item requests personally
  (fraud/pricing/inventory judgment calls staff want to keep).
- A future, higher-volume tenant may eventually want full self-service:
  customer manages their own order (add/remove items) and pays, no staff
  involvement unless something goes wrong.

## Design — three tiers, selected via `FEATURES.ORDER_SELF_SERVICE_MODE`

| Mode | Customer can, via the emailed order-view link | Requires staff |
|---|---|---|
| `staff_only` | Nothing — no link is sent at all | Everything, including payment |
| `pay_only` (default) | View order/invoice/payment history, submit a payment | Any item/delivery/other change |
| `full_self_service` | Same as `pay_only` today — **no additional capability exists yet** | Item changes, until a future phase ships |

This is a `sw-admin-console`-side tenant config flag
(`FEATURES.ORDER_SELF_SERVICE_MODE`, `src/config/env.js`) — it decides, at
"Send by Email" time, whether to mint an order-view link token at all, and
if so, what **scope** to request for it. It is not itself a backend
feature flag; the backend doesn't need to know which tenant is in which
mode, only which scope a given mint request is asking for.

### Confirmed by manual test (2026-08-14): interaction with partial payment

Live-tested against a real partial-payment order (`test_orders_6e302f`,
`allow_partial_payment: true`): "Send by Email" produces the standing
order-view link (itemized invoice + "Pay Now" → full balance); "Send
Balance Reminder" produces a *separate* email with its own "Pay Now" →
the computed next installment amount only (`$654.00 of $2180.00`, in the
test). **Confirmed intentional, not a conflict** — the two are
complementary:

- The order-view link ("Send by Email") is the **standing, general-purpose**
  entry point — view the order, pay any amount up to the current
  `balance_due`, at any time, across repeat visits. Not tied to the
  installment schedule at all.
- The balance-reminder pay-link ("Send Balance Reminder") is a **staff-
  triggered, one-shot nudge** for a specific installment amount, separate
  from and unaffected by this feature.

Both ultimately reduce the same `order.balance_due` — a customer using
either (or both, at different times) just converges on the same remaining
balance. No double-charging risk, no need to gate the order-view link's
`pay` scope on `allow_partial_payment`: **it stays available regardless**,
consistent with what the codebase already does today (this doc's earlier
draft had left this as an open question; resolved by this test rather than
by further design speculation).

### What `full_self_service` is meant to eventually cover

Confirmed scope (from the same test, describing the intended full
self-service experience — **none of this is built yet**, on any repo):
customer can, from the same standing order-view link, without staff
involvement:
- Add or remove line items, change item quantities, swap products.
- Change the delivery/pickup date.
- Add a tip.
- (Implicitly) pay the resulting new total, via the same `pay` capability
  `pay_only` already grants.

This is a substantially larger feature than adding payment to an existing
read-only token — it needs real new backend surface: recomputing
`order_total`/`balance_due` after an edit, respecting the existing
payment-lock rule that already blocks *staff* from editing items once a
deposit is paid (see `CLAUDE.md`'s "Order-create auto-set & edit lock" —
the customer-facing version of this needs the equivalent guard, probably
stricter), a cart-editing UI on the storefront, and almost certainly its
own `edit` scope (distinct from `pay`) with its own endpoint(s) rather than
silently folding into the existing `PUT /update/<id>` or
`EDIT_ORDER_ITEM`-style admin routes. It overlaps with the still-open
`OPS11`/`OPS12` backlog tickets (`TODO.md`) around post-payment order
overrides, which were scoped for staff-initiated changes, not customer-
initiated ones — those tickets are a useful reference for the business
rules (e.g. what happens to the installment schedule when the total
changes mid-order) but don't cover the customer-facing self-service angle
this doc describes.

Rather than block shipping `pay_only` on designing all of that up front,
`full_self_service` is accepted as a valid config value now (so a tenant
can opt in ahead of the capability existing, without a second config
migration later) and silently behaves identically to `pay_only` until it
does. This is documented, not hidden — see `services/orderLink.js`'s
`SCOPES`/`FULL_SELF_SERVICE_CAPABILITY_LIVE`/`scopeForSelfServiceMode`.

**The `full` scope's design is now specified** in
`docs/ORDER_SELF_SERVICE_EDIT_REQUEST.md` — v1 covers item add/remove/
quantity/product changes only, gated on the order having zero payments
(reusing the same rule `sw-admin-console`'s own staff-facing item edit
already enforces). Delivery-date/method changes and tip capture remain
explicitly out of scope there too (blocked on the still-unbuilt `OPS11`
and `SP13` tickets respectively). `sw-admin-console` will flip
`FULL_SELF_SERVICE_CAPABILITY_LIVE` to `true` once that doc's `sw-db-lambda`
and `sw-ecom-lambda` requirements are confirmed live — no other code
change needed on this side at that point.

## Design — scope embedded in the order-view link token

The token gains a **scope claim**, checked by the backend validator
alongside everything the hardened plan already checks (expiry,
supersession, HMAC, cancellation revocation):

```
token = "<exp>.<scope>.<hmac_hex>"
hmac_hex = HMAC-SHA256(`${order_id}:${scope}:${exp}`, ORDER_LINK_TOKEN_SECRET)
scope ∈ { "read", "pay" }   # "full" reserved, not issued by any caller yet
```

Scope is a **claim embedded in and covered by the signature**, not a
separate lookup — same reasoning as `exp` being embedded rather than
looked up (`ORDER_VIEW_LINK_TOKEN_DB_LAMBDA_IMPLEMENTATION_PLAN.md`).
Tampering with the scope segment breaks the HMAC exactly like tampering
with `exp` does.

**Hierarchy:** `pay` implies `read` — a `pay`-scope token satisfies both a
`read`-required check and a `pay`-required check. A `read`-scope token
satisfies only `read`-required checks.

### Validator change (extends, doesn't replace, the hardened plan)

Only `POST /payments/create` changes its check; the other three write
endpoints (`PUT /update/<id>`, `POST /invoices/create`,
`POST /notifications/order-confirmation`) are **unaffected** — they keep
rejecting the derived token outright regardless of scope, since no scope
grants access to them yet:

```
function validate_order_token(request, order, required_scope=None):
    # required_scope=None means "reject every derived token" — the three
    # write endpoints above still call it this way, unchanged from the
    # hardened plan.
    provided = request.headers.get("X-Order-Token")
    if not provided:
        return 403

    if sha256(provided) == order.access_token_hash:
        return True   # real access_token — always full access, unaffected

    if required_scope is None:
        return 403    # no derived-token form grants access here

    parts = provided.split(".", 2)
    if len(parts) == 3:
        exp_str, scope, hmac_hex = parts
        if exp_str.isdigit() and scope in ("read", "pay"):
            exp = int(exp_str)
            if exp > current_unix_time() and order.active_order_link_exp == exp:
                expected = hmac_sha256(
                    key=ORDER_LINK_TOKEN_SECRET,
                    message=f"{order.order_id}:{scope}:{exp}",
                )
                if constant_time_equals(expected, hmac_hex):
                    if required_scope == "read" or scope == required_scope:
                        return True   # pay-scope satisfies read-required too

    return 403
```

Call sites:
- Four read handlers: `validate_order_token(request, order, required_scope="read")` — unchanged from the hardened plan except the parameter name/meaning shifts from a boolean to a scope string; any valid derived token (either scope) still passes.
- `POST /payments/create`: **changes** from `required_scope=None` (never accepted) to `validate_order_token(request, order, required_scope="pay")` — this is the one call site this doc actually asks to change relative to the hardened plan. Only a `pay`-scope token passes; a `read`-scope token still `403`s here.
- `PUT /update/<id>`, `POST /invoices/create`, `POST /notifications/order-confirmation`: **unchanged**, still `required_scope=None`.

### Payment-source restriction on `POST /payments/create` — required alongside the scope check

**Found during `sw-db-lambda`'s review of this doc, 2026-08-18.** Passing
`validate_order_token(..., required_scope="pay")` is **necessary but not
sufficient** authorization to write a payment. `POST /payments/create`
(`payment_management.py`) is the general-purpose payment endpoint — built
for staff manual entry and the real checkout `access_token`, both
comparatively trusted callers — and places no restriction on the caller-
supplied `payment_source`/`payment_method`/`status`. Whatever the caller
sends becomes the payment record, cascading the invoice to `Paid` and the
order to `Payment Received`.

A `pay`-scope order-view link token is a **mailed** credential — same risk
profile as any link that leaves the building (forwarded email, shared
inbox, screenshot). Left as originally proposed, a leaked one could POST
`{ "payment_source": "Cash", "status": "Completed", ... }` directly,
marking the order fully paid with no real money ever having moved through
a gateway. The existing duplicate-`transaction_number` check on
`create_payment` doesn't backstop this — there is no `transaction_number`
on a fabricated first-time payment for it to catch.

The system already has a pattern for exactly this trust distinction:
`POST /api/pay-link/<invoice_id>/payments`
(`pay_link_management.py:127`) — built for the *other* mailed, self-serve
credential (`X-Pay-Link-Token`) — already whitelists
`payment_source ∈ {Helcim, Square}` and hardcodes `payment_method: Online`
server-side, refusing to let that weaker credential assert a staff-only
judgment call like "paid by Cash." `POST /payments/create` needs the same
restriction, applied **only** when the request authenticated via the
derived pay-scope token — never for the real `access_token` or the admin
key, which remain exactly as trusted as they are today.

**Fix — a handler-level guard, mirroring Path B's check exactly, gated on
auth type.**

The gap in the original write-up of this fix: `order_access_allowed`
(the actual shipped function this doc calls `validate_order_token` for
readability) returns a plain bool today — both the real `access_token`
match and a valid derived-token match collapse to the same `True`. There is
no `auth_type` for a handler to branch on unless the return contract itself
changes. Resolved as follows:

**`order_access_allowed` returns a falsy/truthy-compatible tri-state, not a
bool**, so every existing call site (`if not order_access_allowed(...):
return 403`) keeps working unchanged — only the one call site that needs to
distinguish *which* credential matched has to look at the value instead of
just its truthiness:

```
def order_access_allowed(order, scope, request, required_scope=None):
    """
    Returns:
      None       — denied (falsy; existing call sites' `if not ...` still work)
      "admin"    — admin scope, unconditional
      "real"     — matched order.access_token_hash
      "derived"  — matched a valid, scope-satisfying derived order-view link token
    """
    if scope == "admin":
        return "admin"
    provided = request.headers.get("X-Order-Token")
    if not provided:
        return None
    if sha256(provided) == order.access_token_hash:
        return "real"
    if required_scope is None:
        return None
    # ... existing 3-segment parse / exp / supersession / HMAC checks ...
    if <derived token valid and scope-satisfying>:
        return "derived"
    return None
```

Call site in `POST /payments/create`:
```
auth = order_access_allowed(order, g.get("api_scope"), request, required_scope="pay")
if not auth:
    return error_response("Unauthorized", 403)

if auth == "derived":
    if payment_source not in _PAYABLE_PAYMENT_SOURCES:  # Helcim or Square only
        return error_response("payment_source must be Helcim or Square", 400)
    payment_data["payment_method"] = PaymentMethod.ONLINE  # forced, not from caller

payment, invoice, order = PaymentLogic.create_payment(data, order, invoice)  # unchanged
```

The four read handlers and the three untouched write handlers don't need to
change how they call this function — `if not order_access_allowed(...)`
still means exactly what it always meant, since `None` is the only falsy
return value. Only `POST /payments/create` inspects the specific string.

- **`PaymentLogic.create_payment` itself is not modified.** The guard is a
  pre-check in the handler — same layer, same place Path B's own
  restriction already lives — just conditional on how the caller
  authenticated rather than always-on. `create_payment`'s trust model
  stays uniform across every caller; it never learns which credential was
  used.
- **This was considered against redirecting pay-scope payment traffic
  through the pay-link namespace instead** (reusing Path B's protections
  by routing through it rather than extending Path A). Rejected: that
  would require a token-exchange mechanism (order-view token → pay-link
  token) that doesn't exist anywhere in the system today, contradicts this
  doc's own "no interaction between `PAY_LINK_TOKEN_SECRET` and
  `ORDER_LINK_TOKEN_SECRET`" principle (see the DB-lambda plan's "What must
  NOT change"), and would require real `sw-ecom-lambda` code changes on top
  of the new backend infrastructure. The handler-level guard is strictly
  narrower for the same outcome.
- **`sw-ecom-lambda`/`sw-shop-front-lambda` impact — smaller than a code
  change, but real at the doc level.** The storefront's payment UI is
  expected to only ever submit `Helcim`/`Square` (reusing its existing
  checkout gateway client), so this guard should never reject legitimate
  traffic. But `docs/ORDER_VIEW_LINK_TOKEN_SHOPFRONT_CONSUMPTION_PLAN.md`
  needs to say so explicitly — as of this writing neither BFF repo's copy
  of that doc mentions this restriction at all, and `sw-shop-front-lambda`'s
  own copy of it (as opposed to `sw-admin-console`'s) hasn't even picked up
  Amendment 2 yet. Do not assume "no code change" means "no doc change" —
  see the alignment note in that doc for the producer/consumer split this
  requires.

### Mint endpoint change

`GET /api/orders/<order_id>/link-token?exp=<unix_ts>&scope=<read|pay>` —
adds the `scope` query param (default `read` if omitted, for backward
compatibility with any caller that hasn't been updated — though
`sw-admin-console` always sends it explicitly). Reject `scope=full` (or any
value outside `{read, pay}`) with `400` — there is no capability to grant
for it yet; don't accept and silently downgrade it, since a caller
requesting `full` and getting `read` back for their money is a worse
failure mode than a loud, explicit rejection at mint time.

```
order = OrderDAO.get_by_id(order_id)          # 404 if missing
exp = int(request.args["exp"])                 # 400 if missing/non-numeric
scope = request.args.get("scope", "read")
if scope not in ("read", "pay"):
    return 400   # "full" or any other value — not a capability that exists yet
if exp <= current_unix_time() or exp > current_unix_time() + MAX_ORDER_LINK_TTL_SECONDS:
    return 400

token_hmac = hmac_sha256(
    key=ORDER_LINK_TOKEN_SECRET,
    message=f"{order_id}:{scope}:{exp}",
)
order_link_token = f"{exp}.{scope}.{token_hmac}"

order.active_order_link_exp = exp   # supersedes prior value, regardless of its scope
OrderDAO.save(order)

return 200, { "message": "Order-view link token issued", "data": { "order_link_token": order_link_token } }
```

Supersession is still keyed only by `active_order_link_exp` (not by scope)
— minting a new token of *any* scope for an order retires whatever was
live before, same as the hardened plan. A tenant switching from
`pay_only` to `staff_only` mid-flight doesn't need any special handling:
they simply stop minting new links; any already-issued `pay`-scope token
remains valid until its own `exp` or until superseded/cancelled, exactly
like today.

## Impact per repo

### `sw-db-lambda`
- Extend the token parser to the 3-segment `<exp>.<scope>.<hmac_hex>` shape
  (was 2-segment `<exp>.<hmac_hex>` in the hardened plan — this is a
  **breaking token-format change**; see "Rollout" below).
- Change `validate_order_token`'s signature from `allow_derived: bool` to
  `required_scope: str | None`, per the pseudocode above.
- Change `POST /payments/create`'s call site only, as described above.
- Extend the mint endpoint to accept and validate `scope`.
- No new DB field beyond what the hardened plan already added
  (`Order.active_order_link_exp`) — scope isn't persisted, only embedded in
  the token and re-derived by HMAC on each check, same as `exp`.

### `sw-ecom-lambda` / `sw-shop-front-lambda`
- `/o/:order_id` continues to treat `t` as opaque (no change to §1–§3 of
  the consumption plan) — the scope segment is inside the token string it
  already forwards verbatim, nothing new to parse here.
- The page's payment UI (§4 "known limitation" in the consumption plan) can
  now actually work for a `t`-only visitor **when the token happened to be
  minted with `pay` scope** — which it will be, whenever the sending
  tenant is in `pay_only` or `full_self_service` mode. A `read`-scope
  token (tenant in `staff_only` mode — though in practice `staff_only`
  means no link is ever sent, so this case is mostly theoretical/defensive)
  still `403`s on `POST /payments/create`, same "Link Not Valid"-style
  generic handling as any other rejected write.
- No way for this repo to know *in advance* which scope a given `t` token
  carries without attempting the call — don't try to branch UI on "is this
  a pay-capable link" ahead of time; just attempt the payment flow and
  handle a `403` the same generic way §5 of the consumption plan already
  describes. This keeps the repo not needing to parse the opaque token.

### `sw-admin-console` (this repo — already implemented)
- `src/config/env.js` — `FEATURES.ORDER_SELF_SERVICE_MODE`
  (`staff_only` | `pay_only` | `full_self_service`, default `pay_only`),
  hard-validated at cold start.
- `src/config/routes.js` — `ORDER.LINK_TOKEN` route gained `&scope={{scope}}`.
- `src/services/orderLink.js` — `SCOPES` const and `scopeForSelfServiceMode(mode)`,
  mapping the tenant mode to the scope requested at mint time (`null` for
  `staff_only`, meaning "don't mint at all").
- `src/controller/InvoiceController.js` (`sendEmail`) — skips minting
  entirely when the resolved scope is `null`; otherwise passes `scope` into
  the `Order.LINK_TOKEN` call. Same graceful-degradation-on-mint-failure
  behavior as before, unaffected by this change.
- `src/services/mailer.js` (`sendInvoice`) — new optional `selfServiceMode`
  param, rendering a mode-specific action line so the customer knows
  exactly what they can and can't do themselves:
  - `staff_only` (no `payUrl`): "To make changes to this order or arrange
    payment, please reply to this email or call us at {{phone}}."
  - `pay_only` / `full_self_service` (`payUrl` present): "You can view your
    order and pay securely online using the button below. Need to make a
    change to your order? Just reply to this email or call us at {{phone}}."
    Both modes render **identical** copy today — see the `PAY_CAPABLE_NOTICE`
    map's own comment for why, and where to change it once online item
    editing ships.
  - Neither line renders when `payUrl` is absent for an unrelated reason
    (mint failure, or the invoice is already paid/cancelled) — avoids
    implying "we won't let you pay" over a transient error, or telling a
    customer to "contact us to pay" an invoice that's already settled.

## Rollout — token format is a breaking change from the hardened plan

The 2-segment → 3-segment token format is **not backward compatible**: a
`sw-db-lambda` deploy of this doc's validator will reject any
already-issued 2-segment token from before this change (parses to the
wrong number of parts, falls straight to `403`). Given the hardened plan's
tokens are single-live and short-lived (≤ 7 days) with no persistence
requirement on the `sw-admin-console` side, this is an acceptable, self-
healing transition: any pre-existing 2-segment link a customer is holding
naturally stops working within 7 days regardless (either by its own `exp`,
or by the next resend superseding it) — no migration script or dual-format
support window is required. Deploy the 3-segment validator and mint
endpoint together, in the same release, on `sw-db-lambda`; there is no
requirement to sequence it relative to `sw-admin-console`'s already-shipped
`scope`-sending code (it already always sends `scope`, so it's compatible
with the 3-segment format from day one — the only thing that was ever
2-segment was the token `sw-db-lambda` had not yet built).
