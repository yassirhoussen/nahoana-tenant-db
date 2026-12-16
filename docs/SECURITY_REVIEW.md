# Security Review — sw-db-lambda

**Date:** 2026-07-20
**Scope:** Full source review of `src/`, `quart_app.py`, `src/config/config.py` (excludes vendored `package/`, which is gitignored and not shipped from this repo). No code changes were made as part of this review — findings and proposed fixes only.

**Method:** Manual read-through of the auth middleware, config, all handler blueprints, DAO/service layer, and email templates, plus targeted greps for known-risky patterns (`setattr` loops, `print()`, `eval`/`exec`/`subprocess`, weak randomness, HTML escaping, CORS).

## Summary

| # | Finding | Severity |
|---|---|---|
| C1 | Hardcoded fallback API keys committed to source | Critical |
| C2 | Mass-assignment on User/Client/Category/Item/Invoice update endpoints | Critical |
| C3 | Payment amount is client-asserted, never verified against a gateway | Critical |
| H1 | Passwords, OTPs, and reset codes written to application logs | High |
| H2 | Weak randomness for OTP and reset-code/temp-password generation | High |
| H3 | No rate limiting / lockout on login, OTP, and password-reset endpoints | High |
| H4 | `forgot-password` immediately invalidates the current password (pre-auth DoS) | High |
| H5 | No per-route RBAC — one shared admin key = full unrestricted access | High |
| M1 | Raw exception text (`str(e)`) returned to API callers | Medium |
| M2 | Unescaped user input interpolated into HTML emails | Medium |
| M3 | Short (6-char) guessable IDs with no capability token outside Orders | Medium |
| M4 | No CORS policy declared (currently relies on "no browser caller") | Low/Info |
| L1 | `print()` used instead of `logger` in several handlers | Low |

---

## C1. Hardcoded fallback API keys committed to source

**File:** `src/config/config.py:16-23`

```python
"X_API_KEY_ADMIN": os.getenv("X_API_KEY_ADMIN", "d7c1c210ed956d8a11e0f1438707549e8aded5106c5c3e54c0c15b8ddeed2823"),
"X_API_KEY_ECOM":  os.getenv("X_API_KEY_ECOM",  "D32347DD-FCC1-449A-9C74-13B5B5F7B81DAFE771FF-0A31-47F2-8A0B-361552D3D913"),
```

These two keys are the **entire authentication mechanism** for the API (`check_api_key()` in `quart_app.py:82-98`) — the admin key is unrestricted, full read/write access to every client, order, payment and user record. Both are:
- Committed in plaintext to git history (visible to anyone with repo access, including this and any forked/cloned copy).
- Used as the **default value** if the corresponding env var is ever unset/misconfigured on a deployed Lambda — meaning a misconfiguration doesn't fail closed, it silently falls back to a key that is public in source control.
- Static and long-lived — no rotation mechanism, no per-caller identity, no revocation short of an env var change + redeploy.

**Impact:** Anyone who has ever had read access to this repository (past or present contributors, CI logs, cloned forks, screen shares, etc.) has the admin key today, unless it has since been rotated and the env var override confirmed present in every deployed environment. This is a full-database-access secret.

**Fix:**
1. Rotate `X_API_KEY_ADMIN` and `X_API_KEY_ECOM` immediately in every environment (dev, prod), independent of any code change.
2. Remove the hardcoded fallback values entirely — `config.py` should raise at startup if these env vars are missing, not silently substitute a known value:
   ```python
   "X_API_KEY_ADMIN": os.environ["X_API_KEY_ADMIN"],  # KeyError if unset — fail closed
   ```
   (guard this so local dev without env vars fails with a clear message rather than an obscure `KeyError`).
3. Consider migrating off a single static shared secret toward per-consumer keys (already two — admin/ecom — but no rotation story) or a signed-JWT/HMAC scheme so a leaked key can be scoped and revoked without a full redeploy.
4. Add a pre-commit / CI secret-scan (gitleaks or similar) to catch this class of issue before merge.

---

## C2. Mass-assignment on update endpoints

**Files:** `src/handlers/user_management.py:550-552,673-676`, `src/handlers/client_management.py:152-156`, `src/handlers/category_management.py:60-61`, `src/handlers/item_management.py:233-236` (and 986, 1079, 1140, 1230), `src/handlers/invoice_management.py:253-254,331-335`

Pattern repeated across handlers:
```python
for key, value in data.items():
    setattr(user, key, value)     # user_management.py:551 — _update_user_by
```
```python
for key, value in data.items():
    setattr(client, key, value)   # client_management.py:156 — update_client
```
```python
for key, value in data.items():
    setattr(invoice, key, value)  # invoice_management.py:254 — update_invoice
```

`data` is the raw, unvalidated JSON body. There is no field allowlist — **every** attribute on the model can be overwritten, including ones with dedicated, business-rule-gated endpoints:

- `PUT /api/users/update/<user_id>` — its own docstring says it "will only update the lastname, firstname, email, phone number", but the implementation accepts and applies `role`, `status`, `mfa`, `password_hash`, `otp`, `otp_secret`, `reset_code`, `reset_code_expiry` verbatim. A caller can set `role: "SUPER_ADMIN"` directly, bypassing the purpose-built `/grant-admin` endpoint, or write an attacker-chosen `password_hash` string directly (bypassing `generate_password_hash` entirely — the stored hash doesn't even need to be a valid werkzeug hash format for a naive re-implementation of the check to accept it, and at minimum this is a full account takeover with no password-complexity or hashing guarantee).
- `PUT /api/clients/update/<client_id>` — can set `status: "merged"` / `merged_into` directly, corrupting the client-merge audit trail, or overwrite `billing_address`.
- `PUT /api/invoices/update/<invoice_id>` — can set `status: "Paid"` directly without any payment ever existing, or rewrite `total`/`items` — bypassing the entire reconciliation logic documented for `/reconcile-status` and `/resync`.
- `PUT /api/categories/update/<category_id>`, `PUT /api/items/update/<item_id>` — same shape.

This is *currently* mitigated in practice only by the fact that none of these routes are on `ECOM_ALLOWED_ROUTES`, so they require the **admin** key. But per CLAUDE.md, this backend has **no per-route RBAC** (see H5) — the admin key is shared by the entire admin console regardless of which console user (`VIEWER`/`MANAGER`/`ADMIN`/`SUPER_ADMIN`) is logged in there. A bug or compromise in the admin console's own client-side/BFF field filtering is the *only* thing stopping a `VIEWER`-role console user from self-granting `SUPER_ADMIN`, and there is no defense-in-depth at this layer to catch it.

Contrast with `src/handlers/market_management.py:315-357`, which does this correctly via an explicit allowlist:
```python
allowed_fields = [... "market_type", "notes"]
for field in allowed_fields:
    if field in data:
        setattr(market, field, data.get(field))
```

**Fix:** Replace every raw `setattr` loop with an explicit allowlist per endpoint, following the `market_management.py` pattern. At minimum, exclude from any generic update path: `role`, `status`, `password_hash`, `otp*`, `reset_code*`, `merged_into`, and any computed/derived money fields (`total`, `balance_due`, etc. on Invoice). Sensitive transitions (`role`, `status`) should only be reachable through their dedicated, business-rule-gated endpoints (`/grant-admin`, `/revoke-admin`, `/<id>/status`), which already exist for users — the generic `/update` route should 403 or silently ignore those keys rather than accept them.

---

## C3. Payment amount is client-asserted, never verified against a gateway

**File:** `src/handlers/payment_management.py:157-264` (`create_payment`), and `188-196`

```python
payment_amount = Decimal(str(data.get("total", 0)))
...
new_invoice_status, new_order_status, computed_payment_stage = OrderLogic.compute_payment_outcome(
    invoice.to_dict(), payment_amount, order.allow_partial_payment, order.status
)
...
payment = Payment.from_dict(data)   # trusts the rest of the payload too (transaction_number, payment_source, charge_amount, ...)
payment = PaymentDAO.save(payment)
```

`POST /api/payments/create` is on `ECOM_ALLOWED_ROUTES`, gated only by `order_access_allowed()` (proves the caller knows the order's token — it does **not** prove money changed hands). The handler takes `total` straight from the request body, uses it to decide whether the invoice/order transitions to `Paid`/`Payment Received`, and persists it as the permanent `Payment.total`. There is no call back to Helcim/Square to confirm that `transaction_number` actually corresponds to a completed charge for that amount.

**Impact:** Whoever can reach this endpoint with a valid order token (the customer who placed the order, or anything sitting between the browser and `sw-shop-front-lambda` that can replay/modify the request) can record an arbitrary "Completed" payment — e.g. `total: 0.01` — and have the order marked paid and moved into fulfillment, with real financial loss.

**Fix:** Before trusting `total`/`status: Completed`, verify the transaction server-side against the named `payment_source`'s API (e.g. Helcim's transaction lookup by `transaction_number`, confirming amount and approval state) for any `payment_source` that represents an online gateway (`Helcim`, `Square`). Manual/offline sources (`Cash`, `E-Transfer`, `Internal`) are inherently staff-asserted and lower risk, but those flows should only be reachable via the **admin** key, not the ecom key — confirm `POST /api/payments/create` restricts `payment_source` appropriately for ecom-scoped callers, or split the endpoint so the ecom-facing path only ever records gateway-verified payments.

---

## H1. Sensitive data written to application logs

**File:** `src/handlers/user_management.py:37,94,170,217`

```python
logger.debug(f"Login data: {data}")               # includes plaintext password
logger.debug(f"Verify OTP data: {data}")           # includes the OTP
logger.debug(f"Forgot password data: {data}")
logger.debug(f"Reset password data: {data}")       # includes the new plaintext password
```

Also `src/handlers/client_management.py:34,58` (`logger.debug(data)` and `print("Client to be saved:", client)` — the latter runs unconditionally, see L1) log full client PII (email, phone, address) on every create.

**Impact:** Root logger is currently set to `INFO` (`quart_app.py:41`), so these particular `debug()` calls are suppressed today — but that is a single config line away from leaking plaintext passwords, OTPs, and reset codes into CloudWatch, which is typically retained for weeks/months and readable by anyone with log access (broader audience than DB access, and outside the DB's own access controls). Logging should never depend on log-level configuration to keep secrets out of the log stream.

**Fix:** Remove password/OTP/reset-code values from all log statements regardless of level — log the action and user identifier only (`logger.debug(f"Login attempt for user_id={user.user_id}")`), never the payload. Grep for `logger.debug(f".*{data}` / `logger.debug(data` repo-wide (also present in `item_management.py:31`) and redact.

---

## H2. Weak randomness for OTP and reset codes

**Files:** `src/handlers/user_management.py:55,137`, `src/utils/utils.py:57-72` (`timebased_uuid`)

```python
otp = str(random.randint(100000, 999999))   # Python's random — not a CSPRNG
```
```python
def timebased_uuid(len=32):
    uid = uuid4()
    ...
    return str(uuid1()).replace("-", "")[:len]   # actually just returns uuid1(), uuid4() computed and discarded
```

`timebased_uuid()` is used to generate password-reset codes (`user_management.py:179`) and the random "temporary password" that gets hashed and stored whenever an account is created or a reset is requested (`user_management.py:186,336,371,627`). It's built from `uuid1()`, which encodes a **timestamp + the host's MAC address** — not a cryptographically secure source, and it also computes `uuid4()` on line 62 and never uses it (dead code — a sign this was meant to use uuid4-derived entropy and doesn't).

Python's `random` module is a Mersenne Twister — its output is predictable given enough samples and is explicitly documented by Python as unsuitable for security purposes.

**Impact:** Reset codes and OTPs are the *only* thing standing between "attacker knows a user's email" and "attacker resets that user's password" or "attacker completes MFA". Weak randomness narrows the effective search space for an attacker who can also influence or observe request timing.

**Fix:**
- OTP: `secrets.randbelow(900000) + 100000` (or `"".join(secrets.choice("0123456789") for _ in range(6))`) instead of `random.randint`.
- Reset codes / temp passwords: `secrets.token_urlsafe(n)` (the codebase already does this correctly in `src/core/security/access_control.py:9` for order tokens — reuse that pattern here instead of `timebased_uuid`).
- Delete the dead `uuid4()` call in `timebased_uuid` regardless, or replace the whole function.

---

## H3. No rate limiting on auth endpoints

**Files:** `src/handlers/user_management.py` — `/login`, `/verify-otp`, `/resend-otp/<user_id>`, `/forgot-password`, `/reset-password`, `/update-password`

None of these endpoints have any attempt counter, lockout, or throttling. A 6-digit OTP (1,000,000 possibilities) or a `timebased_uuid()` reset code (see H2) can be brute-forced by an unthrottled attacker who has the (currently hardcoded, see C1) admin key or otherwise reaches these routes.

**Fix:** Add a per-user (or per-user+IP) attempt counter with lockout/backoff on `/login`, `/verify-otp`, and `/reset-password`, and invalidate the OTP/reset code after N failed attempts, not just on expiry. If this needs to live outside the Lambda (e.g., API Gateway throttling / WAF rate-based rules), note that as the chosen mitigation layer explicitly — don't leave it unaddressed at both layers.

---

## H4. `forgot-password` invalidates the current password pre-confirmation

**File:** `src/handlers/user_management.py:167-208`

```python
reset_code = timebased_uuid()
user.clear_otp()
user.clear_reset_code()
user.set_reset_code(reset_code)
user.password_hash = generate_password_hash(timebased_uuid(64))   # <-- overwrites the real password immediately
...
UserDAO.save(user)
```

The user's actual password is destroyed and replaced with an unrecoverable random hash **as soon as `/forgot-password` is called with their email** — before the requester has proven they own that email (no code confirmation step happens first). If this endpoint is reachable by anyone who knows a target's email (directly, or via an admin-console flow that doesn't itself gate this), it is a trivial account-lockout DoS: the legitimate user can no longer log in with their old password, and is now fully dependent on receiving and using the reset email.

**Fix:** Don't touch `password_hash` at `/forgot-password` time. Only invalidate/rotate the password inside `/reset-password`, after the reset code has been verified. Keep the old password valid until the new one is confirmed.

---

## H5. No per-route authorization — one shared admin key, no RBAC enforcement

Already called out in `CLAUDE.md` ("Authentication" section) as a known architectural gap, but worth restating in a security review: `User.role` (`SUPER_ADMIN`/`ADMIN`/`MANAGER`/`VIEWER`) is modeled and stored, but **nothing in this backend reads or enforces it**. `require_auth`/`role_required` exist in `src/services/auth_service.py` but are explicitly unused (confirmed — not imported by any handler). The only authorization boundary in this codebase is "admin key vs. ecom key vs. nothing", which is coarse enough that every admin-console user, regardless of their intended role, has identical backend privileges once the console holds the admin key.

Combined with C2 (mass assignment) and C1 (leaked static key), this means the *stated* access model (four distinct admin roles) provides no real protection at the API layer today — it's purely a UI-level convention in whatever console consumes this API.

**Fix:** This is a larger effort than the others, flagged here rather than solved:
- If role enforcement is intended to matter, wire `role_required` (or an equivalent) into the write-heavy endpoints (`/grant-admin`, `/revoke-admin`, bulk endpoints, refunds, merges) using an identity derived from something *other* than the shared static key — e.g., a per-admin-user session/JWT issued at admin-console login, validated here.
- If role enforcement is intentionally left to the admin console and this backend is meant to trust it completely, that's a valid architecture choice **but it means the admin API key is equivalent to root** and should be treated with the operational rigor that implies (short-lived, rotated regularly, restricted network path, audit-logged use) — none of which is currently true (see C1).

---

## M1. Raw exception text returned to API callers

**Pattern, seen throughout nearly every handler**, e.g. `src/handlers/user_management.py:391` (`f"Error creating user: {str(e)}"`), `src/handlers/client_management.py:66,113,162,203`, `src/handlers/payment_management.py` (`str(e)` on nearly every route), etc.

Exception messages (which can include DynamoDB error details, attribute names, or stack-adjacent context) are returned directly in the `500` response body to any caller, admin or ecom.

**Impact:** Low on its own, but aids an attacker in mapping internal structure/behavior (error-based enumeration, confirming field names, inferring DAO/table internals) and is generally considered information disclosure. Also means unhandled bugs are visible to storefront-adjacent callers via the ecom key, not just admins.

**Fix:** Log the full exception server-side (`logger.error(..., exc_info=True)`), return a generic message to the caller (`"Internal server error"`), and reserve detailed messages for expected/validated error paths (400/404/422), which this codebase already mostly does well for its intentional validation errors — the issue is specifically the `except Exception as e: ... str(e)` catch-alls.

---

## M2. Unescaped user input interpolated into HTML emails

**Files:** `src/email_template/inquiry_internal.py`, `inquiry_confirmation.py`, `order_confirmation.py`, `order_payment_received.py`, `customer_payment_receipt.py` — all build HTML via raw f-strings, e.g.:

```python
html = f"""<!DOCTYPE html>
...
Message: {message}   # message is the public inquiry form's free-text field, verbatim
"""
```

No `html.escape()` (or any templating engine with autoescaping) is used anywhere in `src/email_template/`. User-controllable fields — inquiry `message`/`first_name`/`last_name`/`expected_location` (unauthenticated public endpoint `POST /api/notifications/inquiry`), and order-side fields like `delivery_note`, item/customization names, client name (settable via `POST /api/orders/create`/`preorders/create` through the ecom key) — flow directly into HTML sent to both **internal staff** (`STORE_EMAIL`) and **customers**.

**Impact:** HTML injection into transactional email. Concretely: a public inquiry submission can inject arbitrary markup/links into the email your staff opens (e.g., a fake "view attachment" / "verify payment" link for phishing, or content that visually spoofs a different sender) — a real social-engineering vector into an internal inbox, using your own trusted "New Inquiry" notification as the delivery vehicle. Script execution is unlikely (most mail clients strip `<script>`), but link/markup injection is not blocked at all today.

**Fix:** `html.escape()` every user-controllable string before interpolating into an HTML body (plain-text bodies are lower risk but should be escaped/normalized too for consistency). Centralize this in a small helper used by all templates in `src/email_template/` so it can't be forgotten on the next template added.

---

## M3. Short, guessable IDs with no capability-token protection outside Orders

`generate_uuid(len=6)` (`src/utils/utils.py:85-91`) produces 6 hex-char IDs (~16.7M space) used for `client_id`, `payment_id`, `invoice_id`, `category_id`, `item_id`, etc. — the same class of weakness that motivated the order-access-token system (documented in `CLAUDE.md`). Only `Order` got a capability token; `Client`, `Payment`, and `Invoice` did not, even though `GET /api/invoices/id/<invoice_id>` and `GET /api/payments/order/<order_id>` are both on `ECOM_ALLOWED_ROUTES` today (the latter is order-token-gated via `order_access_allowed`, the former is not — `invoice_management.py`'s `GET /id/<invoice_id>` should be checked for whether it validates the invoice's linked order's token before returning invoice contents to an ecom-scoped caller).

**Fix:** Audit every route on `ECOM_ALLOWED_ROUTES` that resolves an ID directly (not via an order it's already validated) and confirm it either (a) doesn't leak data belonging to a different order/client, or (b) also runs `order_access_allowed()` against the resource's parent order, same as `payment_management.py`'s `/order/<order_id>` does. `GET /api/invoices/id/<invoice_id>` in particular should be checked — it wasn't read in full during this pass and is worth a follow-up look given it's ecom-reachable and keyed by a 6-char ID.

---

## M4 / Info. No CORS policy declared

No CORS headers or `quart-cors` usage exist anywhere (confirmed via grep) — `CLAUDE.md` documents this as intentional ("this API is never called directly from a browser"). No action needed as long as that architectural invariant holds; flagged here only so it's re-evaluated if any future endpoint is ever meant to be called directly from a browser (at which point a default-deny CORS policy, not an open one, should be added explicitly rather than discovered missing).

---

## L1. `print()` used instead of `logger`

**Files:** 15 handler files use `print()` (grep: `category_management.py`, `payment_management.py`, `item_management.py`, `market_management.py`, `invoice_management.py`, `discount_management.py`, `order_tracking.py`, `delivery_management.py`, `client_management.py`, `analytics.py`, `order_management.py`, `user_management.py`, `notification_management.py`, `admin_management.py`, `preorder_management.py`).

Most concerning instance: `src/handlers/client_management.py:58` — `print("Client to be saved:", client)` runs **unconditionally on every client creation**, dumping full PII (name, email, phone, address) to stdout regardless of configured log level (unlike the `logger.debug` calls in H1, which are at least suppressed by the current `INFO` root level). Since Lambda ships stdout to CloudWatch by default, this is a live, always-on leak of client PII into logs today.

**Fix:** Replace all `print()` calls with `logger.debug`/`logger.error` as appropriate, and apply the H1 fix (no raw payload/PII dumps) to whatever remains.

---

## Suggested prioritization

1. **Immediately:** rotate both API keys (C1) independent of any code change; remove the hardcoded fallbacks.
2. **This sprint:** fix mass-assignment (C2) and the payment-amount trust issue (C3) — both are direct paths to privilege escalation / financial loss.
3. **Next:** H1–H4 (logging hygiene, randomness, rate limiting, forgot-password ordering) — all small, contained fixes.
4. **Track as a larger initiative:** H5 (real RBAC) — needs a design decision (session/JWT per admin-console user vs. accept the shared-key model and harden key handling operationally instead).
5. **Backlog:** M1–M3, L1 — hygiene and defense-in-depth, lower urgency but cheap to fix incrementally.
