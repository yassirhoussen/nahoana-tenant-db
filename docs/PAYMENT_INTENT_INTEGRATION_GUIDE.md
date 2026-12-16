# Payment intent: integration guide for the shop front and the admin console

Contract revision **7.38** (`API_CONTRACT.md`, section 16 for the pay-link routes, section 7 for the review routes).
Design and rationale: `docs/PAYMENT_INTENT_MINIMUM_DEPOSIT_PROPOSAL.md` (where it differs from the sketch there, this guide and the contract are right).
Implementation: `src/business_logic/payment_intent.py`. Tests: `tests/test_payment_intent.py`.

Two audiences, two parts: **Part A** is for the shop front (the BFF / storefront that charges the gateway), **Part B** for the admin console.
Nothing is breaking: every existing call keeps working. Part A is what the shop front must adopt for the rule to be enforced before money moves.

---

## Why this exists (read once)

An online payment is charged at the gateway (Helcim / Square) **first**, and only then recorded here. By the time we see a $10 payment against a
$30 minimum deposit, the customer has already paid $10. Refusing to record it would leave money taken and nothing on file, which is worse than
accepting it. So an amount rule cannot be enforced where the payment is recorded. The fix has two halves:

1. **Ask before charging.** The storefront asks the API "may I charge this amount?" and gets a yes (a short-lived token) or a no (with the reason).
2. **If it was skipped or went wrong, record and flag.** A payment that breaks the rule, or whose token is missing or wrong, is **still recorded**
   (never dropped) and marked `needs_review`, so staff can top it up or refund it.

## The rule, and who chooses it

Each tenant has `settings.partial_payment.intent_rule`:

| Value | Meaning |
|---|---|
| `minimum_deposit` (**default for every tenant**) | The first payment of a plan is at least `minimum_deposit` (the tenant's `min_deposit_percent` of the invoice total). No payment exceeds `balance_due`. |
| `instalment_or_balance` | Everything above, **and** every partial payment must be exactly the next instalment's `amount_due` or the whole `balance_due`. |

Always true, under either rule:
- Paying the **whole balance** is always allowed.
- Once the minimum deposit has been paid, the deposit rule no longer applies to later payments (under `minimum_deposit`, any amount up to the balance is fine).
- An order that does **not** allow partial payment (`order.allow_partial_payment` false, or the tenant's `features.partial_payment` off) can only be paid in full.

The tenant's choice is set by admin settings (`PUT` tenant settings, field `partial_payment.intent_rule`); invalid values are refused (`400`).
`GET` of the settings returns it. Unknown to older readers? It is always present, defaulting to `minimum_deposit`.

---

# Part A: shop front (storefront / BFF)

Auth for everything below: **storefront (ecom) key + `X-Pay-Link-Token`**, exactly like `GET /api/pay-link/<invoice_id>` and
`POST /api/pay-link/<invoice_id>/payments`. The admin key is refused (`403`). The route is on the storefront allowlist already
(`ECOM_ALLOWED_ROUTES` default); a deployment that overrides that env var must add `["POST", "/api/pay-link/<invoice_id>/intent"]`, or the route answers `403`.

## The new flow

```
1. GET  /api/pay-link/<invoice_id>             -> show the page: balance_due, payment_schedule (next.amount_due, minimum_deposit, ...)
2. user picks an amount
3. POST /api/pay-link/<invoice_id>/intent      {"amount": "30.00"}
        201 -> {"intent_token": "...", "amount": "30.00", "expires_in": 900}      go on to 4
        422 -> show the reason, let the user change the amount; DO NOT charge the gateway
4. charge the gateway for EXACTLY that amount
5. POST /api/pay-link/<invoice_id>/payments    {amount, payment_source, transaction_number, intent_token, ...}
        201 -> recorded
```

The pay link itself is **not** consumed by step 3: ask as many times as you like (e.g. the user tries different amounts). It is consumed by
step 5, as before (single use).

## Step 3: `POST /api/pay-link/<invoice_id>/intent`

Request body:

```json
{ "amount": "30.00" }
```

`amount` is a decimal number or string, two decimals at most are meaningful. Unknown fields are refused (`400`).

**`201`: allowed**

```json
{ "message": "Payment intent issued",
  "data": { "intent_token": "1797400000~30.00~123456789012~9f2c...e1", "amount": "30.00", "expires_in": 900 } }
```

- Treat `intent_token` as an **opaque string** (it is about 100 characters; send it back unchanged, max 200 characters). Do not parse it.
- It is bound to **this invoice and this exact amount**, valid for `expires_in` seconds (default 900 = 15 minutes; the tenant cannot change it, ops can via `PAYMENT_INTENT_TTL_SECONDS`), and **single use**.
- Asking again for the same amount gives a different token; any one of them can be used once.

**`422`: not allowed. Do not charge the gateway.** Body:

```json
{ "message": "That is below the minimum deposit. The minimum is 30.00.",
  "error_code": "BELOW_MINIMUM_DEPOSIT",
  "data": { "minimum": "30.00" } }
```

| `error_code` | Meaning | `data` | Suggested UI |
|---|---|---|---|
| `BELOW_MINIMUM_DEPOSIT` | First payment is below the minimum deposit | `{ "minimum": "30.00" }` | "The minimum deposit is $30.00." Pre-fill the minimum. |
| `AMOUNT_NOT_ALLOWED` | Amount not permitted by the tenant's rule, or the order can only be paid in full | `{ "allowed": ["30.00", "100.00"] }` | Offer exactly these amounts (typically "pay the next instalment" and "pay the full balance"). |
| `OVER_BALANCE` | More than is owed | `{ "balance_due": "100.00" }` | Cap the field at `balance_due`. |

`message` is English and human-readable; **branch on `error_code`**, not on the text.

Other statuses:

| Status | When |
|---|---|
| `400` | `amount` missing, zero or negative, not a number, or an unknown field |
| `403` | Token missing, malformed, expired, superseded, already consumed, wrong invoice, or the admin key used. Always the same generic `403` |
| `409` | The invoice or order is no longer payable (cancelled, refunded, credited) |
| `500` | `PAY_LINK_TOKEN_SECRET` not configured (ops problem) |

## Step 4: charge the gateway

Charge **exactly** the intent's `amount`. If you charge a different amount the payment is still recorded, but flagged `intent_mismatch` (see below).
Do not charge when step 3 answered `422`.

If the intent expires before you finish (the user left the card form open for more than `expires_in`), ask for a new one **before** charging.
If the charge itself fails at the gateway, nothing was recorded and the intent was never used: just ask for a new intent or retry (the unused one is still good until it expires).

## Step 5: `POST /api/pay-link/<invoice_id>/payments`

Same body as before, plus one **optional** field:

| Field | Type | Notes |
|---|---|---|
| `intent_token` | string, max 200, optional | The token from step 3, sent back unchanged |

All other fields, the single-use link behaviour, the duplicate-`transaction_number` protection and the `201` response
(`{payment_id, balance_due_after, invoice_status}`) are unchanged. `amount` is still capped at `balance_due` (`min(amount, balance_due)` is recorded).

**This call never refuses a payment because of the amount or the intent.** The money has moved. What changes is whether the payment is
flagged for staff:

| What you sent | Recorded as |
|---|---|
| Valid token, charged amount equals the token's amount | Normal, `needs_review: false`. The token is burned |
| No token, amount satisfies the tenant's rule | Normal (so a storefront that has not adopted intents yet is not penalised for compliant amounts) |
| No token, amount breaks the rule | Recorded, flagged `below_minimum_deposit` or `not_an_allowed_amount` |
| Token that is forged, expired, or for another invoice | Recorded, flagged `intent_invalid` |
| Token valid but the charged amount differs from the token's | Recorded, flagged `intent_mismatch` |
| Token already used by an earlier payment | Recorded, flagged `intent_reused` |

The `201` response does **not** tell the storefront that a payment was flagged: from the customer's point of view the payment succeeded, and it did.
Do not show the customer a "flagged" state. A flagged payment is staff's problem (Part B).

If the payment fails to record (a `4xx`/`5xx` from this call), the intent is released, so the same token can be used on a retry.
Single-use pay link and duplicate gateway reference behave as they did.

## What the shop front must change

1. Before charging, call `/intent` with the chosen amount; on `422` show the reason using `error_code` and `data`, and do not charge.
2. Charge the gateway for the amount the intent returned.
3. Send `intent_token` on `POST /payments`.
4. Read `payment_schedule.minimum_deposit` and `payment_schedule.next.amount_due` from `GET /api/pay-link/<invoice_id>` to pre-fill sensible amounts (unchanged from 7.36), so users rarely meet a `422` at all.
5. Keep working when the tenant's `intent_rule` changes: do not hard-code which amounts are legal; use the `422` `data.allowed` / `data.minimum`.
6. Treat `403` on `/intent` like on the other pay-link routes (link invalid or used: show the "link expired" page).

Rollout is safe in any order: until the storefront sends tokens, compliant payments are recorded normally and non-compliant ones are flagged
instead of prevented. Adoption is what turns "flagged after the fact" into "prevented before the charge".

## Test it with curl

```bash
# mint a link as the tenant admin (staff side), then use the storefront key + token
curl -X POST "$API/api/pay-link/$INVOICE/intent" \
  -H "X-API-KEY: $ECOM_KEY" -H "X-Pay-Link-Token: $LINK" -H "Content-Type: application/json" \
  -d '{"amount":"10.00"}'
# -> 422 BELOW_MINIMUM_DEPOSIT {"minimum":"30.00"}   (tenant with a 30% deposit on a $100 invoice)
```

The Postman collections `postman/nahoana-tenant-db.pay-link.collection.json` (folder 2b) and `...payments.collection.json` (folder 6b) carry the same requests.

---

# Part B: admin console (staff)

## 1. Tenant setting

`settings.partial_payment.intent_rule`: a select with two options.

| Value | Label to show | Help text |
|---|---|---|
| `minimum_deposit` | Minimum deposit | "The first payment must be at least the minimum deposit. No payment may exceed the balance." |
| `instalment_or_balance` | Next instalment or full balance | "Every payment must be exactly the next instalment, or the whole balance." |

Show it next to the other partial-payment fields (`min_deposit_percent`, `min_order_value`, `prep_gate_percent`, `schedule`, `due_days_before`),
only when `features.partial_payment` is on. Default `minimum_deposit`. It only has an effect for customers paying through the pay link with an intent-aware storefront; staff-entered payments are not checked.

## 2. New fields on every payment

Payments (`GET /api/payments/list`, `/id/<id>`, lookups, the review routes) now carry five more fields:

| Field | Type | Meaning |
|---|---|---|
| `needs_review` | boolean | `true` while staff should look at it. `false` for normal payments and after resolution |
| `review_reason` | string or null | Why it was flagged (below). **Kept after resolution** as the history of why |
| `review_note` | string or null | What staff did, set on resolve |
| `reviewed_at` | ISO datetime or null | When it was resolved |
| `intent_id` | string or null | Identifier of the intent the charge was made under (support/debugging only) |

Old payments have `needs_review: false` and the rest `null`. Existing screens ignore the new fields safely.

`review_reason` values and the plain-language text to show:

| `review_reason` | Show staff |
|---|---|
| `below_minimum_deposit` | "Paid below the minimum deposit and no intent was used." |
| `not_an_allowed_amount` | "Amount is not allowed by this tenant's rule (next instalment or full balance) and no intent was used." |
| `intent_invalid` | "The payment carried an invalid or expired intent." |
| `intent_mismatch` | "The amount charged is different from the amount that was approved." |
| `intent_reused` | "The approved intent had already been used by another payment." |

(A flagged payment with a reason you do not know yet should show the raw string, so a future reason is not hidden.)

## 3. New routes (MANAGER role or higher, tenant admin key; refused for the storefront key)

### `GET /api/payments/review`

The payments waiting for review. Same envelope and query parameters as `GET /api/payments/list` (`?limit`, `?cursor`, `?q`, `?sort=`, `?order=`, filters such as `?invoice_id=`);
only payments with `needs_review: true` are returned. `200`, `data` is an array of payments, with `pagination`.

Use it for a "Payments to review" queue with a count badge (the badge needs the count of the first page or a list call with a high `limit`; there is no separate count route).

### `POST /api/payments/review/<payment_id>/resolve`

Body: `{ "note": "customer topped up $20 by e-transfer" }`. The note is **required** (1 to 1000 characters).
`200` returns the payment with `needs_review: false`, `review_note`, `reviewed_at` set; `review_reason` is kept. The change is written to the audit log.

| Status | When |
|---|---|
| `400` | `note` missing or blank |
| `404` | no such payment |
| `409` | the payment is not flagged (already resolved) |

Resolving does **not** move money or change the order and invoice by itself. It records that a person looked at it. What staff actually do about it uses existing tools:

- **Customer needs to pay more** (below the minimum): take the top-up with `POST /api/payments/create` (cash / e-transfer / gateway), then resolve with a note.
- **Charge should not have happened**: refund it with the existing refund routes (`DELETE /api/payments/refund/<id>` or `POST /api/payments/refund/manual/<id>`), then resolve with a note.
- **Fine as it is** (staff accept it): resolve with a note saying so.

## 4. Suggested screens

- **Review queue:** a list from `GET /api/payments/review`: date, order number, client, amount, reason (text from the table above), invoice balance, buttons "Open order", "Refund", "Resolve". Resolve opens a dialog asking for the note.
- **Order / invoice view:** if a payment of that order has `needs_review: true`, show a warning chip with its reason. (The payments array on an invoice read can be stale; use `GET /api/payments/order/<order_id>` or `GET /api/payments/invoice_id/<id>` for the flag.)
- **Payment detail:** show `review_reason`, `review_note`, `reviewed_at` when present.
- **Alerting:** each flagged payment emits the CloudWatch metric `PaymentNeedsReview` (dimension `TenantId`), so ops can alarm on it; a warning is logged with the payment id.

## 5. What the admin console does not need to change

- `POST /api/payments/create` (staff entry) is **not** checked against the rule and does not take an intent: no gateway has charged yet and a manager decides. A future release may add a manager override check there (see `docs/FUTURE_RELEASES.md`).
- Order, invoice and refund screens keep working as they are.

---

## Reference

| Item | Value |
|---|---|
| New route | `POST /api/pay-link/<invoice_id>/intent` (storefront key + `X-Pay-Link-Token`) |
| New routes | `GET /api/payments/review`, `POST /api/payments/review/<payment_id>/resolve` (MANAGER) |
| Changed request | `POST /api/pay-link/<invoice_id>/payments` accepts optional `intent_token` |
| New setting | `settings.partial_payment.intent_rule` = `minimum_deposit` (default) or `instalment_or_balance` |
| New error codes | `BELOW_MINIMUM_DEPOSIT`, `AMOUNT_NOT_ALLOWED`, `OVER_BALANCE` (HTTP 422) |
| New payment fields | `needs_review`, `review_reason`, `review_note`, `reviewed_at`, `intent_id` |
| Env (ops) | `PAYMENT_INTENT_TTL_SECONDS` (default 900); uses the existing `PAY_LINK_TOKEN_SECRET` |
| Metric | `PaymentNeedsReview` |
| Not covered | Staff-entered payments; refusing a payment that has no intent (not requested) |
