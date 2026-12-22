# BFF integration guide — order self-service tiers (scoped order-view link token)

**Status: shipped in `sw-db-lambda`, not yet merged to `main`.**
Branch `feature/order-self-service-tiers`, PR
[#19](https://github.com/yassirhoussen/sw-db-lambda/pull/19), on top of the
read-only order-view link token from PR #18 (`feature/order-view-link-token`,
merged into this branch, not yet into `main` either).

**Audience:** `sw-admin-console` and `sw-shop-front-lambda` engineers who
need to know exactly what changed on the backend and what each repo needs to
build or confirm against it.

**Design docs this implements** (for rationale/alternatives-considered —
this guide is the "what shipped and what to do about it" summary, not a
replacement for them): `docs/ORDER_VIEW_LINK_TOKEN_REQUEST.md`,
`docs/archive/ORDER_VIEW_LINK_TOKEN_DB_LAMBDA_IMPLEMENTATION_PLAN.md`,
`docs/ORDER_SELF_SERVICE_TIERS_REQUEST.md`.

---

## 1. What changed, in one paragraph

The order-view link token (`t` query param on `sw-ecom-lambda`'s
`/o/:order_id`, forwarded as the `X-Order-Token` header) now carries a
**scope claim** — `read` or `pay` — instead of being unconditionally
read-only. A `pay`-scope token can now complete `POST /payments/create`,
which a `read`-scope token still cannot. This lets a tenant configured for
self-service payment (`sw-admin-console`'s `FEATURES.ORDER_SELF_SERVICE_MODE
= "pay_only"`, the default) send one mailed link that lets the customer both
view **and pay** their order online, without staff involvement — while a
tenant that wants to keep payment staff-mediated (`"staff_only"`) either
sends no link at all or a `read`-only one that can never write anything.

## 2. Token format — breaking change from PR #18

| | PR #18 (read-only) | PR #19 (this doc) |
|---|---|---|
| Shape | `<exp>.<hmac_hex>` (2 segments) | `<exp>.<scope>.<hmac_hex>` (3 segments) |
| Signed message | `f"{order_id}:{exp}"` | `f"{order_id}:{scope}:{exp}"` |
| `scope` values | n/a | `read`, `pay` (`full` reserved, not issuable yet) |

**This is not backward compatible.** A pre-PR-19 2-segment token fails to
parse under the new validator (wrong segment count → straight `403`) the
moment `sw-db-lambda` deploys this change. This is accepted as a
self-healing transition, not a bug to work around: order-view link tokens
are single-live (re-minting retires the previous one) and capped at 7 days
(`MAX_ORDER_LINK_TTL_SECONDS`), so any 2-segment token in the wild ages out
or gets superseded within one resend cycle. **No BFF-side migration or
dual-format handling is required or expected.**

`t` remains fully opaque to both BFF repos in both formats — neither repo
ever parses it, decodes it, or needs to know its internal shape. This is
unchanged from PR #18.

## 3. Mint endpoint — `GET /api/orders/<order_id>/link-token`

```
GET /api/orders/<order_id>/link-token?exp=<unix_ts>&scope=<read|pay>
```

- **Auth:** admin key only (unchanged from PR #18) — absent from
  `ECOM_ALLOWED_ROUTES` on purpose, same as the pay-link mint endpoint.
- **New:** `scope` query param.
  - Omitted → defaults to `read` (fail-closed: an un-updated caller gets
    the narrower capability, not the wider one).
  - `read` or `pay` → accepted.
  - `full`, or any other value → **`400`**, not silently downgraded to
    `read`. There is no capability to grant for `full` yet — see
    `docs/ORDER_SELF_SERVICE_EDIT_REQUEST.md` for that future work.
- **Response `200`** (unchanged shape, new token format):
  ```json
  { "message": "Order-view link token issued", "data": { "order_link_token": "1799999999.pay.9f2c...e1" } }
  ```
- **Response `400`** — `exp` missing/non-numeric/out of range, **or** `scope`
  invalid.
- **Response `404`** — order not found.
- **Response `500`** — `ORDER_LINK_TOKEN_SECRET` not configured server-side.
- **Supersession is scope-blind**: minting any new token for an order
  (regardless of scope) immediately retires whatever token — of whatever
  scope — was previously live for that order. Re-minting a `read`-scope
  token after a `pay`-scope one was issued **downgrades** the order's live
  credential; there's no protection against a caller accidentally narrowing
  what a customer can do mid-flight. (`sw-admin-console` doesn't hit this in
  practice — it always requests the same scope for a given tenant's
  configured mode.)

## 4. Where a `pay`-scope token now works

| Endpoint | `read`-scope token | `pay`-scope token | Real `access_token` |
|---|---|---|---|
| `GET /orders/full/<id>` | ✅ | ✅ | ✅ |
| `GET /orders/id/<id>` | ✅ | ✅ | ✅ |
| `GET /invoices/id/<id>` | ✅ | ✅ | ✅ |
| `GET /payments/order/<id>` | ✅ | ✅ | ✅ |
| `POST /payments/create` | ❌ `403` | ✅ **(conditionally — see §5)** | ✅ |
| `PUT /orders/update/<id>` | ❌ `403` | ❌ `403` | ✅ |
| `POST /invoices/create` | ❌ `403` | ❌ `403` | ✅ |
| `POST /notifications/order-confirmation` | ❌ `403` | ❌ `403` | ✅ |

`pay` implies `read` — a `pay`-scope token is a strict superset of a
`read`-scope one, never narrower. Every write endpoint except
`POST /payments/create` is completely unaffected by this change, at any
scope — they were built before this feature and remain admin-key/real-token
only.

## 5. `POST /payments/create` — the one endpoint that changed behavior, with a catch

A `pay`-scope token satisfying the auth check is **necessary but not
sufficient**. This endpoint was built assuming a comparatively trusted
caller (staff manual entry, or the checkout-session-bound real
`access_token`) and places no restriction on caller-supplied
`payment_source`/`payment_method` — whatever the request body says becomes
the payment record. A `pay`-scope order-view link token is a **mailed,
forwardable** credential (same risk class as a link that leaves the
building via email — forwarded, shared inbox, screenshot), so it does not
get that same trust.

**When (and only when) a `POST /payments/create` call authenticates via a
`pay`-scope derived token** (not the real `access_token`, not the admin
key), the backend additionally:

1. Requires `payment_source` in the request body to be `"Helcim"` or
   `"Square"` — any other value → **`400`**, `"payment_source must be
   Helcim or Square"`.
2. Forces `payment_method` to `"Online"` server-side — silently overrides
   whatever the request body sent, no error raised.

This mirrors the restriction `POST /api/pay-link/<invoice_id>/payments`
already applies to its own mailed credential (`X-Pay-Link-Token`) — same
reasoning, same allowed-values set.

**Practical implication for whichever repo builds the payment-initiation
UI:** as long as that UI only ever submits `Helcim` or `Square` as
`payment_source` — which any legitimate checkout-gateway integration
already does — this restriction is invisible to normal use. It only ever
rejects a tampered or hand-crafted request. **Do not build any client-side
logic to pre-check or work around this** — just submit through the normal
gateway flow and let a `400`/`403` drive error UI, same posture as every
other rejected-write case.

### Full request/response example

Request (customer, via storefront, `pay`-scope `t` token, ecom key):
```http
POST /api/payments/create
X-API-KEY: <ecom key>
X-Order-Token: 1799999999.pay.9f2c...e1
Content-Type: application/json

{
  "order_id": "orders_abc123",
  "invoice_id": "invoices_xyz789",
  "amount": 434.66,
  "payment_source": "Helcim",
  "payment_type": "Credit Card",
  "transaction_number": "txn_48945781"
}
```
`payment_method` is not sent by the caller in this example — it doesn't
matter either way, since it's forced to `"Online"` server-side whenever the
`pay`-scope token path is taken.

Response `201` — identical shape to a real-`access_token` payment creation;
the caller does not need to branch on how it authenticated.

Rejection example — same request with `"payment_source": "Cash"`:
```json
{ "message": "payment_source must be Helcim or Square" }
```
→ `400`.

## 6. What each BFF repo needs to do

### `sw-admin-console` — producer side, already shipped

Confirmed already live in this repo (verified directly against source, not
just the design docs):
- `FEATURES.ORDER_SELF_SERVICE_MODE` (`staff_only`/`pay_only`/
  `full_self_service`, default `pay_only`) in `src/config/env.js`.
- `src/services/orderLink.js` — `SCOPES`, `scopeForSelfServiceMode(mode)`
  (`staff_only` → `null`/don't mint, `pay_only` → `SCOPES.PAY`,
  `full_self_service` → `SCOPES.PAY` until `FULL_SELF_SERVICE_CAPABILITY_LIVE`
  flips).
- `src/config/routes.js` — `ORDER.LINK_TOKEN` route already sends
  `&scope={{scope}}`.
- `src/controller/InvoiceController.js` (`sendEmail`) — skips minting for
  `staff_only`, passes `scope` otherwise.
- `src/services/mailer.js` (`sendInvoice`) — mode-specific action line
  already live (unconditionally, no flag) telling the customer whether they
  can pay online.

**Nothing further needed here for this change to work end-to-end** —
`sw-admin-console`'s half of this feature was built ahead of the backend
shipping it. **One live discrepancy to be aware of, not to fix in this
repo:** until `sw-db-lambda`'s PR #19 is deployed, every `&scope=pay` this
repo sends is silently ignored by the currently-deployed (PR #18-only)
backend, which mints an old-format read-only token regardless. Customers
are already receiving "pay securely online" emails today with no working
payment path behind them yet — this resolves itself the moment PR #19
ships, no `sw-admin-console` action required, but worth knowing if anyone
asks why a "Pay Now" link isn't working before this backend PR merges.

### `sw-shop-front-lambda` (`sw-ecom-lambda`) — consumer side, work still needed

This is where implementation work remains. Concretely:

1. **Build (or confirm/complete) a payment-initiation UI on `/o/:order_id`**
   that can fire `POST /payments/create` for a visitor authenticated only
   via `t` (no stored real `access_token`). Per this repo's own copy of
   `ORDER_VIEW_LINK_TOKEN_SHOPFRONT_CONSUMPTION_PLAN.md` as of this
   writing, this was previously an **open, undecided product question**
   (§4: "there may currently be no designed self-service payment path for a
   `t`-only visitor at all") — that question is now resolved: yes, build
   it, gated on scope per the table in §4 above.
2. **Only ever submit `Helcim` or `Square` as `payment_source`** on that
   call — reuse whichever gateway client this page's existing checkout flow
   already has. Do not add new payment sources to this specific flow
   without also updating `sw-db-lambda`'s `_PAYABLE_PAYMENT_SOURCES`
   allowlist first.
3. **Handle rejection generically.** A `403` (wrong/no scope, expired,
   superseded, tampered) or a `400` (payment_source wasn't Helcim/Square —
   should be structurally unreachable given point 2, but code defensively)
   both mean "this didn't work" — reuse the existing "Link Not Valid" /
   generic-failure handling this route already has for a bad `access_token`.
   **Do not** try to distinguish these cases in the UI or pre-validate scope
   client-side (impossible anyway — `t` is opaque; the only way to know if
   a link is pay-capable is to attempt the call and see).
4. **For a `read`-scope visitor** (tenant in `staff_only` mode — in
   practice rare, since that mode sends no link at all — or a token minted
   before a tenant reconfigured), decide the UX for "view only" vs.
   attempting payment and getting rejected. Options already on the table
   (not decided by `sw-db-lambda`, this repo's call): route to the existing
   `/pay-balance/:invoice_id` flow (`X-Pay-Link-Token`, if
   `allow_partial_payment` is true), hide the payment UI entirely for a
   detected-read-only session, or let the attempt fail and show a message.
5. **Sync this repo's own copy of
   `docs/ORDER_VIEW_LINK_TOKEN_SHOPFRONT_CONSUMPTION_PLAN.md`** against
   `sw-admin-console`'s copy (which already has Amendments 2 and 3
   reflecting this work) — this repo's copy is currently stale and, in
   places, actively tells implementers *not* to do what this guide now
   asks for. Don't implement against the stale copy.

## 7. Verification checklist (run against a `sw-db-lambda` deploy with PR #19 live)

1. Mint with `scope=pay` → token shaped `<exp>.pay.<hex>`; mint with no
   `scope` → token shaped `<exp>.read.<hex>`; mint with `scope=full` →
   `400`.
2. `pay`-scope token → succeeds on all four read endpoints **and**
   `POST /payments/create` with `payment_source: "Helcim"` or `"Square"`.
3. `pay`-scope token + `payment_source: "Cash"` (or any other value) on
   `POST /payments/create` → `400`, no payment created.
4. `read`-scope token → succeeds on all four read endpoints, `403` on
   `POST /payments/create` regardless of `payment_source`.
5. Confirm the saved `Payment` record's `payment_method` is `"Online"`
   after a successful derived-token payment, even if the request body sent
   something else or omitted it.
6. Real `access_token` and admin key → unaffected on every endpoint, at
   every "scope" (they don't carry one) — no `payment_source` restriction
   applies to them.
7. Re-mint a token with a different scope for the same order → the
   previous token (any scope) stops validating immediately, even before its
   own `exp`.
8. Tamper/expire/cross-order cases from PR #18's verification list still
   hold for the 3-segment format (flip a hex char, past `exp`, wrong
   `order_id` in the signed message).

## 8. Explicitly out of scope for this change

- **`full` scope / item editing.** Reserved, not issuable, `400` if
  requested. Separate future work — `docs/ORDER_SELF_SERVICE_EDIT_REQUEST.md`.
- **Any change to the pay-link namespace** (`/api/pay-link/...`,
  `X-Pay-Link-Token`, `PAY_LINK_TOKEN_SECRET`). Entirely separate credential
  system; this change reuses its `payment_source` restriction pattern but
  shares no code, secret, or DB field with it.
- **Any change to the real `access_token` / checkout flow.** Untouched.
