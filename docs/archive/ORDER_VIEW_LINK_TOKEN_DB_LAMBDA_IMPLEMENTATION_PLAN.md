# `sw-db-lambda` implementation plan — order-view link token

**Audience:** whoever implements this in `sw-db-lambda`.

**Companion docs:** `docs/ORDER_VIEW_LINK_TOKEN_REQUEST.md` (the design
rationale — read that first) and
`docs/ORDER_VIEW_LINK_TOKEN_SHOPFRONT_CONSUMPTION_PLAN.md` (the
`sw-ecom-lambda` side that consumes the endpoint below). This doc is the
concrete route/handler implementation plan derived from the request doc.

> **Amendment (security hardening pass, 2026-08-14):** the original request
> doc's requirement 6 ("no single-use / single-live constraint required")
> and its inclusion of `POST /payments/create` in the derived-token-
> acceptable endpoint set have both been revised below, after a review
> flagged that the original design gave a mailed, unrevoked, indefinitely-
> reusable bearer credential the ability to *write* a payment record, with
> no cap on how many such credentials could be simultaneously live for one
> order. The request doc itself is **not** updated — treat this plan as the
> current source of truth where the two disagree, and update the request
> doc's requirements section to match if it's ever revisited.

> **Amendment 2 (tenant self-service tiers, 2026-08-14):**
> `docs/ORDER_SELF_SERVICE_TIERS_REQUEST.md` supersedes this plan's token
> shape, validator signature, and mint-endpoint contract below — the token
> gains an embedded `scope` claim (`"<exp>.<scope>.<hmac_hex>"`, 3 segments,
> **not** the 2-segment `"<exp>.<hmac_hex>"` shown in this plan's code
> blocks), and `POST /payments/create` becomes conditionally reachable when
> the token's scope is `pay`. Everything else in this plan — the
> `Order.active_order_link_exp` field, supersession, cancellation
> revocation, the fail-closed default, the `MAX_ORDER_LINK_TTL_SECONDS`
> cap, log redaction — is unchanged and still applies exactly as written
> below. Read that doc for the updated pseudocode rather than trying to
> patch the 2-segment examples below in your head; this plan is kept as
> historical record of the read-only-only design, not rewritten in place.

> **Amendment 3 (payment-source guard, 2026-08-18):** `sw-db-lambda`'s
> review of Amendment 2 found that satisfying the `pay`-scope token check
> alone is not sufficient authorization to write a payment —
> `POST /payments/create` places no restriction on caller-supplied
> `payment_source`/`payment_method`, unlike the existing pay-link flow's
> equivalent endpoint. `POST /payments/create` now also requires a
> handler-level guard (`payment_source ∈ {Helcim, Square}`, forced
> `payment_method = Online`), applied only when the request authenticated
> via the derived token. See
> `docs/ORDER_SELF_SERVICE_TIERS_REQUEST.md`'s "Payment-source restriction
> on `POST /payments/create`" section for the concrete pseudocode — not
> repeated here, same "kept as historical record" convention as Amendment 2.

## Context

`sw-admin-console`'s plain "Send by Email" invoice action
(`InvoiceController.sendEmail`) needs to link to `sw-ecom-lambda`'s
`/o/:order_id` order-view page. That page calls this backend with the
**ecom** key, which per `API_CONTRACT.md` v4.7's `X-Order-Token` rule
`403`s unless the request also carries a token that hashes to
`order.access_token_hash`. `sw-admin-console` always calls this backend
with the **admin** key and never captures a checkout `access_token` — for
orders it creates itself (staff-entered Draft orders), no such token was
ever minted at all. As designed today, every "Pay Now" link on a plain
invoice email lands on the storefront's existing "Link Not Valid" page.

Unlike the pay-link design (`PAY_LINK_ORDER_TOKEN_REQUEST.md`,
`PAY_LINK_DB_LAMBDA_IMPLEMENTATION_PLAN.md`), this is not a new, narrow
endpoint namespace — it's still a **derived token accepted as a second form
of the existing `X-Order-Token`**, for **read-only** order/invoice access.
It is **not** a full stand-in for the real `access_token`: unlike the real
token, the derived form does **not** unlock `POST /payments/create` or any
other write endpoint (see "Read-only scope" below) — a customer who wants
to actually submit a payment while authenticated only via an emailed link
still needs either the real checkout `access_token` or a dedicated,
narrower payment capability (e.g. the existing pay-link flow), not this
one. It is single-*live* per order (see "Supersession" below) but still
multi-*use* while live — repeat visits work, but minting a fresh one
retires the previous one, unlike the original unlimited-both design.

## New config

`ORDER_LINK_TOKEN_SECRET` — required env var, `sw-db-lambda` only. Never
shared with `sw-admin-console` or `sw-ecom-lambda` (same isolation as
`PAY_LINK_TOKEN_SECRET` — neither of those two repos ever needs to compute
or verify this HMAC themselves, only carry the opaque token string). Load
and fail the same way `X_API_KEY_ADMIN`/`X_API_KEY_ECOM`/
`PAY_LINK_TOKEN_SECRET` already are.

`MAX_ORDER_LINK_TTL_SECONDS` — optional env var, default `604800` (7 days).
Same role as `MAX_PAY_LINK_TTL_SECONDS`: caps the `exp` the mint endpoint
will accept, so the admin caller can't mint an arbitrarily long-lived link.
Must be added to `src/config/config.py`'s config table alongside the other
`*_TTL_SECONDS` entries — do not leave it as a hardcoded literal in the
handler.

## DB schema change — one nullable field, for supersession

`Order.active_order_link_exp` — new nullable integer (unix seconds) field.
Written only by the mint endpoint (overwrite semantics — always replaces
whatever was there, exactly like the pay-link design's
`Invoice.active_pay_link_exp`). Read by the validator to confirm the
presented token is the **most recently minted** one for that order.

This is the one deliberate schema addition needed to cap how many
derived-token bearer credentials can be simultaneously valid for a single
order at **one** (the latest), rather than unbounded (one per every
"Send by Email" click, each independently valid for its own full 14-day
window, as the original no-supersession design would have allowed). It
trades away the original requirement 6 ("resending never invalidates a
prior link") in exchange for a real cap on outstanding live credentials —
a customer who re-requests their invoice (or has it re-sent by staff)
simply gets a link that supersedes the old one, matching how the pay-link
flow already behaves for its own token.

Still no consumption ledger, unlike the pay-link design's
`pay_link_consumption` table — this token is still meant to be usable
repeatedly (page revisits) while it remains the live one, not burned on
first use.

**Revocation on cancellation — required, mirrors the pay-link precedent.**
The pay-link design revokes `Invoice.active_pay_link_exp` the instant an
order becomes `Canceled`, via `_revoke_pay_link_if_canceled()` in
`order_management.py` (called from `DELETE /orders/cancel/<id>`,
`PATCH /orders/status/<id>`, and `PATCH /orders/<id>/override-status`) —
"an issued link must not outlive the order it pays." This plan initially
omitted the equivalent for `active_order_link_exp`, which would have let a
mailed, read-capable link keep returning full order/invoice/payment data
for up to `MAX_ORDER_LINK_TTL_SECONDS` after cancellation. Fix: extend
`_revoke_pay_link_if_canceled()` (or add a sibling call alongside it at the
same three call sites) to also null `order.active_order_link_exp` when
`order.status` transitions to `Canceled`. Cheap to add since the call sites
and the "order just went Canceled" check already exist for the pay-link
case — this is one more field write in the same branch, not new
infrastructure.

## Extend the existing `X-Order-Token` validator — read endpoints only

**Read-only scope.** The existing `X-Order-Token` gate covers both reads
(`GET /orders/full/<id>`, `GET /orders/id/<id>`, `GET /invoices/id/<id>`,
`GET /payments/order/<id>`) and writes (`PUT /update/<id>`,
`POST /invoices/create`, `POST /payments/create`,
`POST /notifications/order-confirmation`). The derived order-view link
token is accepted **only on the read group**. The real `access_token`
continues to work on all of them, unchanged — this restriction applies
only to the new derived form.

This means the validator needs a mode flag, and every read handler in the
list above needs one line added at its existing call site (the only
handler-level change this plan requires — everything else, including all
four write handlers, stays a zero-touch internals-only change):

**Default is fail-closed, not fail-open.** `allow_derived` defaults to
`False`. Read handlers must opt in explicitly; a write endpoint added later
that forgets to touch this call site inherits the safe (derived-token-
rejected) behavior automatically, rather than silently inheriting
write-capable derived-token access if the default had been `True`. This
matches the codebase's existing default-deny convention (`ECOM_ALLOWED_ROUTES`
is default-deny for the same reason) rather than introducing a default-allow
exception.

```
function validate_order_token(request, order, allow_derived=False):
    provided = request.headers.get("X-Order-Token")
    if not provided:
        return 403

    # Existing form — real checkout-issued access_token. Untouched,
    # evaluated first (cheapest, most common case), works regardless
    # of allow_derived.
    if sha256(provided) == order.access_token_hash:
        return True

    if not allow_derived:
        return 403   # write endpoints: derived token never accepted

    # New form — derived order-view link token, "<exp>.<hmac_hex>".
    # Read endpoints only.
    parts = provided.split(".", 1)
    if len(parts) == 2:
        exp_str, hmac_hex = parts
        if exp_str.isdigit():
            exp = int(exp_str)
            if exp > current_unix_time():
                # Supersession — only the most-recently-minted token is live.
                if order.active_order_link_exp == exp:
                    expected = hmac_sha256(
                        key=ORDER_LINK_TOKEN_SECRET,
                        message=f"{order.order_id}:{exp}",
                    )
                    if constant_time_equals(expected, hmac_hex):
                        return True   # derived token validated

    return 403
```

- Call `validate_order_token(request, order, allow_derived=True)` from the
  four read handlers (`GET /orders/full/<id>`, `GET /orders/id/<id>`,
  `GET /invoices/id/<id>`, `GET /payments/order/<id>`) — this is now the one
  line to add per *read* handler, since the default flipped.
- Call `validate_order_token(request, order)` (default `allow_derived=False`)
  from the four write handlers (`PUT /update/<id>`, `POST /invoices/create`,
  `POST /payments/create`, `POST /notifications/order-confirmation`) — no
  change to their call sites at all; they already call the shared validator
  today and inherit the safe default with zero edits. A derived token on
  these routes falls straight to `403` before the HMAC branch is even
  reached.

Both accepted forms still return the identical `True`/allow result on the
read endpoints — those handlers need zero awareness of which form was
presented, same as originally designed. The write endpoints are the only
place a caller now needs to say which mode it's calling in.

Constant-time comparison for the HMAC check, same as every other HMAC
verification in this codebase (`PAY_LINK_TOKEN_SECRET`,
`ORIGIN_VERIFY_SECRET`, etc.) — do not use a plain `==`/string-equality
check on the hex digest.

**Logging.** Do not log the raw `X-Order-Token` header value (either form)
in access logs, error logs, or request-tracing/APM output. If this repo's
logging middleware currently logs all request headers verbatim, add
`X-Order-Token` (and `X-Pay-Link-Token`, if not already excluded) to
whatever header-redaction list it supports — same handling as would apply
to an `Authorization` header.

## New endpoint — mint a link token for an order

### `GET /api/orders/<order_id>/link-token?exp=<unix_ts>`

- **Auth:** admin key only. `403` for the ecom key — this route accepts no
  `X-Order-Token` at all, the admin-key check is the only gate (same
  pattern as `GET /api/pay-link/<invoice_id>/token`).
- **Handler logic:**
  ```
  order = OrderDAO.get_by_id(order_id)          # 404 if missing
  exp = int(request.args["exp"])                 # 400 if missing/non-numeric
  if exp <= current_unix_time() or exp > current_unix_time() + MAX_ORDER_LINK_TTL_SECONDS:
      return 400   # sanity bound — don't trust caller's exp blindly;
                    # MAX_ORDER_LINK_TTL_SECONDS suggested 7 days (matches
                    # the pay-link mint endpoint's own default window —
                    # tightened from an earlier 30-day proposal during
                    # security review; sw-admin-console should request no
                    # more than this)

  token_hmac = hmac_sha256(
      key=ORDER_LINK_TOKEN_SECRET,
      message=f"{order_id}:{exp}",
  )
  order_link_token = f"{exp}.{token_hmac}"

  order.active_order_link_exp = exp   # supersedes prior value, if any
  OrderDAO.save(order)                # NOT OrderDAO.update() — that method
                                       # was removed as dead/broken (see
                                       # CLAUDE.md "Removed / Dead Code");
                                       # save() is the one write path

  return 200, { "message": "Order-view link token issued", "data": { "order_link_token": order_link_token } }
  ```
- Now has **one DB write** — unlike the original no-supersession draft of
  this plan, minting overwrites `active_order_link_exp` (same overwrite
  semantics as the pay-link mint endpoint's `active_pay_link_exp`). Calling
  this twice for the same order (e.g. staff re-sends the invoice) returns a
  second, different token, and the **first** token stops validating
  immediately — it no longer matches `active_order_link_exp` — even though
  its own embedded `exp` hasn't passed yet. This is the intended
  containment: at most one derived-token credential is ever live per order
  at a time, no matter how many times the invoice has been sent.

## What must NOT change

- **Three of the four write endpoints** (`PUT /update/<id>`,
  `POST /invoices/create`, `POST /notifications/order-confirmation`):
  **zero handler-level code changes**, still true. They call the same
  shared validator function as before and inherit the safe default
  (`required_scope=None`) automatically; only that function's internals
  grow the scope-checked fallback branch, which they never reach.
- **`POST /payments/create` is the one exception**, per Amendments 2 and 3:
  it now (a) accepts the derived token when its scope is `pay`
  (Amendment 2), and (b) gains a handler-level guard restricting
  `payment_source`/`payment_method` when the request authenticated that way
  (Amendment 3) — two handler-level changes, not zero. See
  `docs/ORDER_SELF_SERVICE_TIERS_REQUEST.md` for both.
- The four **read** endpoints gain exactly one line each (the
  `allow_derived=True` argument at their existing validator call site) —
  no other change to their logic, DB writes, or response shapes.
- `access_token_hash` / the real checkout `access_token` issuance and
  storage: completely untouched. This is a second, independent way to
  obtain the same class of *read* access, not a replacement or modification
  of the first, and not an extension of the first's write capability either.
- No new response shape on any endpoint other than the one new mint
  endpoint above.
- No interaction with the pay-link design's `PAY_LINK_TOKEN_SECRET`,
  `active_pay_link_exp`, or `pay_link_consumption` — entirely separate
  credential, separate secret, separate endpoint, separate DB field
  (`active_order_link_exp` vs. `active_pay_link_exp`). Do not let the two
  implementations share code beyond "both are an HMAC-over-string-with-an-
  embedded-exp checked against a stored current value," which isn't worth
  abstracting for two call sites.

## Verification (once implemented in `sw-db-lambda`)

1. Mint: `GET /api/orders/<order_id>/link-token?exp=<future_ts>` with the
   admin key → `200` + an `order_link_token` string shaped `<exp>.<hex>`;
   confirm `order.active_order_link_exp` now equals that `exp` in DB.
2. Mint rejection: same call with the ecom key → `403`. Same call with a
   past `exp`, or `exp` beyond the max window → `400`.
3. Read access: `GET /orders/full/<order_id>` with the ecom key and
   `X-Order-Token: <minted order_link_token>` → `200`, same response shape
   as when a real `access_token` is presented. Repeat for
   `GET /invoices/id/<invoice_id>` (for an invoice on that order) and
   `GET /payments/order/<order_id>` — all read endpoints must accept the
   derived token identically to the real one.
4. **Write rejection (the key hardening change):** `POST /payments/create`,
   `PUT /update/<order_id>`, `POST /invoices/create`, and
   `POST /notifications/order-confirmation`, each called with the ecom key
   and a valid, unexpired, non-superseded `X-Order-Token: <order_link_token>`
   → `403` on all four. The derived token must never succeed on a write
   endpoint, even when it would validate fine on a read endpoint at the
   exact same moment.
5. Tamper rejection: flip a hex character in the token → `403`. Truncate
   the token (drop the `.` separator) → `403`.
6. Expiry: manually construct a token with a past `exp` (correct HMAC for
   that `order_id`/`exp` pair) → `403` — confirms expiry is enforced
   server-side, not just by the token having "looked" well-formed.
7. Cross-order rejection: mint a token for order A, present it against
   order B's read endpoints (with order B's `order_id` in the URL) → `403`
   (HMAC mismatch, since `order_id` is embedded in the signed message).
8. **Supersession (replaces the old "repeatability, no supersession"
   case):** call `GET /orders/full/<order_id>` with a still-unexpired token
   **multiple times** → `200` every time (still multi-use while it remains
   the live one). Then mint a **second** token for the same order (different
   `exp`) and retry the **first** token → `403`, even though its own
   embedded `exp` hasn't passed — it no longer matches
   `order.active_order_link_exp`. Confirm the **second** (latest) token
   works.
9. Real `access_token` unaffected: confirm a checkout-issued `access_token`
   for an order still works on both read **and** write endpoints exactly as
   before, independent of whether an order-view link token has also been
   minted for that same order.
10. Log redaction: trigger a request using each token form and confirm
    neither appears in plaintext in this repo's access/error logs or
    tracing output.
11. Cancellation revocation: mint a token, cancel the order (via any of
    `DELETE /orders/cancel/<id>`, `PATCH /orders/status/<id>`,
    `PATCH /orders/<id>/override-status`), then retry the same still-
    unexpired token against a read endpoint → `403`. Confirm
    `order.active_order_link_exp` is `None` in DB after cancellation.

## Documentation sync (required before merge)

Per this repo's "API Contract Sync" and "Documentation Sync Rule": add a
revision-history row and the new `GET /api/orders/<order_id>/link-token`
endpoint (plus the `X-Order-Token` derived-form note) to `API_CONTRACT.md`,
copy it to `sw-admin-console/API_CONTRACT.md` and
`sw-shop-front-lambda/API_CONTRACT.md`, and update this repo's `CLAUDE.md`
— the "Order Access Control" section and the Configuration table
(`ORDER_LINK_TOKEN_SECRET`, `MAX_ORDER_LINK_TTL_SECONDS`) — in the same
change that implements this plan.
