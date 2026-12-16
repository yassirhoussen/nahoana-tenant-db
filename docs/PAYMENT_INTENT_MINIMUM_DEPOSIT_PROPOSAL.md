# Proposal: refuse a too-small payment before the money moves (payment intent)

**Status: accepted and built (2026-12-16), contract 7.38.** Owner decisions: the default rule is the minimum deposit plus the balance cap; the stricter "next instalment or the whole balance" rule is built too and a tenant chooses it with `partial_payment.intent_rule`; the fallback for a payment that breaks a rule or carries no valid intent is "recorded but flagged for review". Built in `src/business_logic/payment_intent.py`, `POST /api/pay-link/<invoice_id>/intent`, `GET /api/payments/review`, `POST /api/payments/review/<id>/resolve`; tests `tests/test_payment_intent.py`. Not covered: staff-entered payments (cash, e-transfer) are not checked, and there is no setting to refuse a payment without an intent (not requested).
Related: `docs/PARTIAL_PAYMENT_SCHEDULE_REQUEST.md` (the schedule, `minimum_deposit`), `docs/PAY_LINK_ORDER_TOKEN_REQUEST.md` (the pay-link flow).

## The gap

For an online payment the storefront charges the gateway first and only then calls this API to record the payment. By the time
`POST /api/pay-link/<invoice_id>/payments` or `POST /api/payments/create` sees a $10 payment against a $30 minimum deposit, the customer
has already paid $10. Refusing the record leaves money taken and nothing on file, which is worse than accepting it. So no rule about the
*amount* (minimum deposit, "must be the next instalment or the whole balance", a cap) can be enforced where the payment is recorded. Today
the API only exposes `minimum_deposit` and `next.amount_due` and trusts the page to charge a sensible amount.

## Proposal: ask permission before charging

Add a step that happens **before** the gateway charge. The storefront asks the API "may I charge this amount?"; the API checks the rules
and, only if they hold, answers with a short-lived signed **payment intent**. The recorded payment later must match an intent.

```
1. POST /api/pay-link/<invoice_id>/intent        (ecom key + X-Pay-Link-Token, like the other pay-link routes)
     body {"amount": "30.00"}
     -> 201 {"intent_token": "<exp>.<amount>.<hmac>", "amount": "30.00", "expires_in": 900}
     -> 422 {"error_code": "BELOW_MINIMUM_DEPOSIT", "minimum": "30.00"}      (or AMOUNT_NOT_ALLOWED, OVER_BALANCE)
2. the storefront charges the gateway for exactly that amount, putting the intent token in the gateway reference / metadata
3. POST /api/pay-link/<invoice_id>/payments      body {amount, payment_source, transaction_number, intent_token}
     -> recorded; the amount must equal the intent's amount; an intent is single-use
```

**Rules the intent step checks** (all from the schedule and tenant settings, all before any money moves):
- first payment of a plan: at least `minimum_deposit` (`partial_payment.min_deposit_percent`);
- never more than `balance_due`;
- optionally (a tenant setting, off by default) the amount must be the next instalment's `amount_due` or the full `balance_due`;
- the invoice is payable (`PaymentLogic.is_payable`) and the order allows partial payment when the amount is below the balance.

**Mechanics, reusing what exists:**
- The token is `HMAC(PAY_LINK_TOKEN_SECRET, "{invoice_id}:{amount}:{exp}:{nonce}")`, the same self-describing style as `X-Pay-Link-Token`;
  nothing secret is stored.
- Single use: the recording step writes the nonce with a conditional put, like `PayLinkConsumption` and `PaymentClaims`
  (`transact_put`, retried on `TransactionConflict`), so a replay or a second recording with the same intent is refused.
- Staff-entered payments (`POST /api/payments/create`, cash, e-transfer) need no intent: no gateway has charged yet, so the same checks run
  directly and a manager role may override.

## What if the storefront skips the intent?

A buggy or hostile page can still charge the gateway directly. The API must never lose the record of money that moved, so:
- **Without an intent and the amount breaks a rule:** the payment is **recorded anyway** and flagged `needs_review: true` with the reason
  (`below_minimum_deposit`, `no_intent`). It appears in a staff review list (`GET /api/payments/review`) and raises a metric
  (`PaymentNeedsReview`) so staff can top up or refund through the existing refund routes.
- **With an intent whose amount differs from the amount paid:** same treatment, reason `intent_mismatch`.
- A tenant setting `payment_intent_required` (default off, so today's storefront keeps working) can turn the first case into a refusal
  *only after* the storefront is known to send intents; until then it is a flag, never a loss.

## Changes this needs

| Where | Change |
|---|---|
| `src/business_logic/pay_link_logic.py` | `issue_intent()`; `pay()` verifies and burns the intent |
| `src/handlers/pay_link_management.py`, `ECOM_ALLOWED_ROUTES` | new route `POST /api/pay-link/<invoice_id>/intent` (storefront allowed) |
| `Payment` model | `needs_review`, `review_reason`, `intent_nonce` |
| `PaymentIntents` table (or reuse `PaymentClaims` with an `intent#` key) | the single-use nonce |
| `src/handlers/payment_management.py` | `GET /api/payments/review`, `PATCH /api/payments/<id>/review` (mark handled) |
| `API_CONTRACT.md` | new route, new payment fields, error codes, revision row; copy to the consumer repos |
| nahoana-core-front (shop front) | call the intent step before the gateway charge; pass the token through |

## Why not the alternatives

- **Refund automatically when a payment is too small:** moves money twice, costs gateway fees, and surprises the customer.
- **Let the gateway enforce it:** gateways do not know the tenant's minimum deposit; some support amount limits per session, not per plan.
- **Do nothing but expose `minimum_deposit`:** what we do today; correct for a well-behaved page, no protection otherwise.

## Decisions needed

1. Accept the intent step (yes / no)? It changes the storefront flow, so it needs the shop-front team's agreement.
2. Is "recorded but flagged for review" the right fallback, or should a tenant be able to demand refusal once its storefront sends intents?
3. Which rules does the intent enforce by default: minimum deposit and cap only, or also "next instalment or the whole balance"?
