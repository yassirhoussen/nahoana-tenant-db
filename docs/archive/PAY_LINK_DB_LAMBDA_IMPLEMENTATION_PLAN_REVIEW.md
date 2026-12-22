# Review: `PAY_LINK_DB_LAMBDA_IMPLEMENTATION_PLAN.md` vs. current `sw-db-lambda` code

**Companion to:** `docs/archive/PAY_LINK_DB_LAMBDA_IMPLEMENTATION_PLAN.md` (the
original plan this reviews). This is a review, not a rewrite — the original
doc's authorship and design rationale are left in place; corrections below
should be folded into it once agreed, per the "Action" section at the
bottom.

## Context

The plan doc proposes three new `/api/pay-link/...` endpoints so
`sw-ecom-lambda`'s customer-facing "pay balance" page can charge against an
invoice using a new, short-lived, single-use `X-Pay-Link-Token` credential —
deliberately separate from the existing `X-Order-Token` gate. The doc itself
says its pseudocode "isn't verified against the live `sw-db-lambda`
codebase." This review traces every piece of API surface the plan assumes
exists — `quart_app.py`, `src/config/config.py`,
`src/core/security/access_control.py`, `src/models/invoice.py`, `src/dao/*`,
`src/handlers/payment_management.py`, `src/business_logic/*`,
`src/models/order.py`, and `src/models/constants.py` — against the real
code. No implementation has happened yet; this is corrections-before-build.

## Overall verdict

The **design** (separate namespace, separate header, separate secret, HMAC
`exp`-bound self-describing token, supersession via
`Invoice.active_pay_link_exp`, single-use via a `pay_link_consumption`
marker table, no changes to existing `X-Order-Token` code) is sound and fits
the codebase's conventions well. But the **pseudocode references at least
two methods/functions that don't exist**, and the plan **omits two
integration steps** that are mandatory in this codebase's routing model.
None of these are design flaws — they're implementation-detail corrections.
Treat this as a checklist to fix before building.

## Blocking corrections (pseudocode references non-existent code)

1. **`create_payment_internal` does not exist — extract it into a new
   `PaymentLogic` business-logic class, matching the existing
   `OrderLogic`/`InvoiceLogic` pattern, not a bare module function.**
   `POST /api/payments/create` (`src/handlers/payment_management.py:157-264`)
   is entirely inline route-handler logic: fetch invoice/order, call
   `OrderLogic.compute_payment_outcome(invoice.to_dict(), payment_amount,
   order.allow_partial_payment, order.status)`, override
   `data["payment_stage"]`, build `Payment.from_dict(data)`, three sequential
   `PaymentDAO.save` / `InvoiceDAO.save` / `OrderDAO.save` writes, then a
   fire-and-forget email `try/except`. Nothing here is callable from outside
   the handler today. `CLAUDE.md` already documents
   `src/business_logic/` as the layer for exactly this kind of "complex
   multi-step operation," and `OrderLogic`/`InvoiceLogic` already live there
   as classes with `@staticmethod`/`@classmethod` methods — the natural home
   for the extracted logic is a new `src/business_logic/payment_logic.py`
   with a `PaymentLogic.create_payment(order, invoice, amount, payment_method,
   payment_source, transaction_number, payment_stage=None, client_id=None,
   ...)` static/classmethod, not a loose `create_payment_internal` function.
   It should take an already-loaded `order`/`invoice` (or `order_id`/
   `invoice_id` — the caller's choice) and explicit fields instead of reading
   `request`/`g` — the existing inline code's
   `order_access_allowed(order, g.get("api_scope"), request)` call has no
   meaning for the pay-link caller (which is gated by
   `validate_pay_link_token` instead) and must stay in the *callers*
   (`create_payment()` route handler keeps its own `order_access_allowed`
   check before calling `PaymentLogic.create_payment`; the pay-link handler
   does its own gate before calling the same method). Both handlers then call
   `PaymentLogic.create_payment(...)`, preserving the exact write order and
   the fire-and-forget email semantics (email sending can either stay inline
   per-caller, since the internal-notification email text likely wants to
   differ slightly for a pay-link-originated payment, or move into
   `PaymentLogic` too if the two flows' emails should be identical — worth a
   design decision, not assumed either way here).

2. **`compute_balance_due(invoice)` does not exist as a standalone function,
   and there are two different existing computations — use the invoice one,
   not the order one.** Checked both `src/business_logic/order_logic.py` and
   `src/business_logic/invoice_logic.py` plus `src/handlers/
   preorder_management.py` (which turns out to have no balance/payment
   computation of its own — it just calls into `OrderLogic`/`InvoiceLogic`
   like every other order-creating flow). There are genuinely two separate
   `balance_due` computations in this codebase, and they are **not
   interchangeable**:
   - `Invoice.to_dict()` (`src/models/invoice.py:248-314`, values built at
     255-283) — derives `balance_due` from `self.total` minus completed,
     non-refund payments looked up via `PaymentDAO.list_page_by_gsi` on
     `InvoiceIdIndex`. This is the value `GET /api/invoices/id/<id>` returns
     today, and it's what `OrderLogic.compute_payment_outcome`
     (`order_logic.py:161-196`) itself expects as input — it reads
     `invoice.get('balance_due', invoice.get('total', 0))` from an
     **already-`to_dict()`'d** invoice dict (see the comment at
     `order_logic.py:169-174` explaining a past incident where re-deriving
     it a second, independent way caused fully-paid invoices to get stuck).
   - `OrderLogic.calculate_order_summary(order)` (`order_logic.py:220-301`,
     `balance_due` at line 282/300) — derives it from the **order's current
     live item lines** plus payments looked up via `OrderIdIndex`, called by
     `InvoiceLogic.generate_invoice_data()` (`invoice_logic.py:36-69`), which
     is used at invoice *creation* and by `/resync` to re-derive `items[]`
     and totals from the order's present state — i.e. it reflects "what the
     order looks like right now," which can diverge from a previously
     generated invoice's frozen line items.

   For the pay-link flow — which always operates against an **existing**
   invoice, never regenerates one — the correct source is
   `invoice.to_dict()["balance_due"]`, matching what
   `compute_payment_outcome` already expects and what the general
   `GET /invoices/id/<id>` endpoint already returns. Fix the plan's
   pseudocode in all three places it appears. Note the cost: computing it
   twice in the `POST` handler (pre-charge gate, then "post-write" for the
   response) means two GSI queries, and the post-write value needs a
   **fresh** `InvoiceDAO.get(...)` (or the mutated `invoice` object handed
   back by `PaymentLogic.create_payment`) — the pre-call in-memory `invoice`
   is stale after that write. Also worth noting as a related, pre-existing
   (not introduced by this plan) bug: `payment_management.py:226` reads
   `invoice.balance_due` as a bare instance attribute inside the
   fire-and-forget email block — `Invoice` never sets `self.balance_due`
   anywhere (it only exists as a local inside `to_dict()`), so that line
   silently raises `AttributeError` on every call and is swallowed by the
   surrounding `except Exception`. Don't copy that pattern into the new code.

3. **DAO method names in the plan don't match `BaseDAO`.** There is no
   `.get_by_id()` anywhere in the DAO layer. Correct mapping:
   - `InvoiceDAO.get_by_id(invoice_id)` → `InvoiceDAO.get({"invoice_id": invoice_id})`
   - `OrderDAO.get_by_id(order_id)` → `OrderDAO.get({"order_id": order_id})`
   - `ClientDAO.get_by_id(client_id)` → `ClientDAO.get({"client_id": client_id})`
   - `InvoiceDAO.update(invoice_id, active_pay_link_exp=exp)` → **do not use
     `BaseDAO.update()`** — it exists but is dead/unused code that does
     `setattr(cls, key, value)` on the *class*, not an instance (a
     pre-existing bug; nothing in the codebase calls it). The idiomatic path,
     used consistently in `invoice_management.py`, is: mutate the instance
     (`invoice.active_pay_link_exp = exp`) then `InvoiceDAO.save(invoice)`.

## Missing integration steps (not in the plan doc at all)

4. **`ECOM_ALLOWED_ROUTES` entries are required, and the plan doesn't mention
   them.** `check_api_key()` (`quart_app.py:53-98`) runs as a global
   `before_request` hook *before* any handler, including the pay-link
   handlers' own `validate_pay_link_token`. For the ecom key, it 403s
   immediately unless `(request.method, request.url_rule.rule)` is in the
   `ECOM_ALLOWED_ROUTES` set — an exact-string allowlist, default-deny. The
   two ecom-reachable pay-link routes must be added:
   `("GET", "/api/pay-link/<invoice_id>")` and
   `("POST", "/api/pay-link/<invoice_id>/payments")`. Without this, every
   call to those two endpoints 403s before `X-Pay-Link-Token` is ever
   inspected, regardless of how correct the validator is. (The mint endpoint
   is admin-only, which bypasses this set entirely — no allowlist entry
   needed there.)

5. **Blueprint registration.** No `src/handlers/pay_link_management.py`
   exists yet. Per the existing pattern (`quart_app.py:102-115`), it needs a
   new `Blueprint`, an import near the top of `quart_app.py`, and
   `app.register_blueprint(pay_link_management, url_prefix="/api/pay-link")`
   — nothing is auto-discovered.

6. **`PAY_LINK_TOKEN_SECRET` fail-fast doesn't currently exist as a pattern
   to copy — here is concretely what to build instead.** The plan says
   "load it the same way `X_API_KEY_ADMIN`/`X_API_KEY_ECOM` are already
   loaded... fail startup... same severity class as those." In reality,
   `src/config/config.py:12-68` has **zero fail-fast validation anywhere**:
   every config key is `os.getenv(KEY, default)`, and — significantly —
   `X_API_KEY_ADMIN`/`X_API_KEY_ECOM` both fall back to hardcoded fallback
   *values* baked directly into source if the env var is unset (real-looking
   key strings, not empty placeholders). Copying that exact pattern for
   `PAY_LINK_TOKEN_SECRET` would be actively unsafe in a way it isn't for the
   API keys: a wrong/missing API key just means every request 401s (fails
   closed). A signing secret with a source-baked default means anyone who
   reads this (private) repo — or anyone who forgets to set the env var in a
   new deploy — gets a **known, working** key for minting valid
   payment-authorizing tokens against any invoice. So:
   - **Do not give `PAY_LINK_TOKEN_SECRET` a baked-in default at all** —
     `config.get("PAY_LINK_TOKEN_SECRET")` should resolve to `None`/empty if
     unset, unlike every other key in this file.
   - There is no app-startup lifecycle hook anywhere in this codebase (no
     hook runs before the first request; Lambda cold-starts just import
     `quart_app.py` and hand off to Mangum) — so a true "fail startup" check
     would be new infrastructure this repo has never needed before, for one
     feature. The plan's own fallback ("or fail the three new routes with a
     clear 500") is the one that actually fits: add a guard at the top of
     `validate_pay_link_token` (and the mint handler) —
     `if not config.get("PAY_LINK_TOKEN_SECRET"): return error_response(...,
     500)` — before any token parsing happens.
   - This is a check *in addition to*, not instead of, the existing global
     `X-API-KEY` gate — every pay-link request already carries a normal
     `X-API-KEY: <ecom key>` header (`check_api_key()` requires it on every
     route with no exception for these three), so `X-Pay-Link-Token` and the
     secret-configured check both layer on top of that, they don't replace
     it. The plan's endpoint descriptions are already consistent with this;
     just make sure the misconfiguration guard doesn't get skipped because
     "the API key already got checked."

   **Exactly what "validation" means here, spelled out** — there are four
   independent checks in play for these three routes, each catching a
   different failure and each already distinguished in the plan except the
   first, which is the new one this section is about:

   1. **Config-health guard (new — this is what this point is adding).**
      `src/config/config.py:12-68` currently has no
      `"PAY_LINK_TOKEN_SECRET"` key at all. Add
      `"PAY_LINK_TOKEN_SECRET": os.getenv("PAY_LINK_TOKEN_SECRET")` —
      **no second argument**, so it's `None` if unset, unlike every existing
      key in this dict. Then, as the very first line of both (a) the mint
      handler (`GET /api/pay-link/<invoice_id>/token`) and (b) the shared
      `validate_pay_link_token(request, invoice_id)` function — i.e. two
      call sites total, not three, since the other two new routes both
      delegate to `validate_pay_link_token`:
      ```python
      if not config.get("PAY_LINK_TOKEN_SECRET"):
          logger.critical("PAY_LINK_TOKEN_SECRET is not configured")
          return await error_response("Pay-link service unavailable", 500)
      ```
      Runs on every single request to these routes (there's no
      once-per-process caching to be done safely — Lambda containers can be
      reused across config changes/deploys — but it's a plain dict
      truthiness check, negligible cost). It must run *before* any header
      parsing, DB lookup, or HMAC computation in both places, so a
      misconfigured deploy fails loudly and immediately rather than, e.g.,
      computing `hmac_sha256(key=None, ...)` and either crashing with an
      unhandled `TypeError` (Python's `hmac` module rejects a `None` key) or,
      worse, silently succeeding if the plan's `hmac_sha256` helper is
      written loosely enough to coerce `None` into an empty-bytes key.
   2. **Global API-key gate (existing, unchanged) —** `check_api_key()`
      (`quart_app.py:53-98`) already runs before any handler code executes;
      the only work items here are the two `ECOM_ALLOWED_ROUTES` entries
      from point 4 above. Nothing new to write beyond that.
   3. **Token validation (already in the plan's pseudocode, unchanged by
      this point) —** the six `validate_pay_link_token` steps: header
      present, parses as `<int>.<hex>`, not expired, invoice exists, HMAC
      matches, `active_pay_link_exp` still equals this token's `exp`
      (supersession), not already consumed. This is orthogonal to the
      config-health guard above — it's "is *this* token valid," not "is the
      service configured to validate tokens at all."
   4. **Per-endpoint request-body validation (already in the plan's
      pseudocode, unchanged by this point) —** mint handler's `exp` query
      param present/numeric/within `MAX_PAY_LINK_TTL_SECONDS`; payments
      handler's `amount`/`payment_source`/`transaction_number` presence and
      `charge_amount` bounds. Ordinary input validation, not a secret/config
      concern.

7. **Does `pay_link_consumption` need to be its own table, or could the
   ledger live on `Invoice`? It can technically live on `Invoice`, but a
   separate table is the better call — here's the actual tradeoff.**
   Mechanically, storing consumption on `Invoice` instead is simple: since
   only the *most-recently-minted* link is ever live (supersession is
   already required, one live `active_pay_link_exp` at a time), you could
   add 1-2 more nullable scalar fields — e.g. `active_pay_link_consumed_at`,
   `active_pay_link_consumed_payment_id` — right next to `active_pay_link_exp`
   and skip the new model/DAO/`db_setup.py` entry entirely. I checked
   whether a separate table buys real atomicity that scalar-on-`Invoice`
   wouldn't: it doesn't, currently. `put_item()`
   (`src/services/dynamodb_service.py:227-238`) has **no `ConditionExpression`
   support at all** — nothing in this codebase does a conditional
   put/"insert-if-not-exists." So the plan's step-6 "single-use" check
   (`PayLinkConsumptionDAO.exists(invoice_id, exp)` before writing) is a
   plain read-then-write today regardless of which storage shape you pick —
   two concurrent requests with the same still-valid token could both pass
   the check before either writes, and (since the actual card charge already
   happened client-side against a gateway `transaction_number` before this
   endpoint is even called) that race would double-record the same real-world
   charge as two `Payment` rows. **This is a residual risk in the plan as
   written, independent of the table-vs-field question** — worth flagging
   back to the plan's author, and/or worth adding a boto3
   `ConditionExpression="attribute_not_exists(invoice_id)"` (bypassing the
   generic `put_item()` wrapper for just this one write) so the consumption
   write is genuinely exactly-once.

   **Implication, spelled out concretely.** Two requests hit
   `POST /api/pay-link/<invoice_id>/payments` with the same still-valid,
   unconsumed token at nearly the same time (a genuine scenario for a
   payment button — double-tap before the UI disables it, or a client-side
   retry after a slow/timed-out response whose request actually succeeded
   server-side). Both go through `validate_pay_link_token`, both reach step 6
   (`PayLinkConsumptionDAO.exists(invoice_id, exp)`), both see "not consumed
   yet" because neither has written the consumption row yet, both pass, both
   proceed into the payment-creation logic — result: **two `Payment` rows
   for what was really one customer action.** Whether that means "the
   customer got double-charged" depends on what `transaction_number` the
   two requests carry (a real double-tap from the frontend likely means two
   separate gateway charges — the actual financial harm; a client-side retry
   of one physical charge means two `Payment` records referencing the same
   gateway `transaction_number`, double-crediting the invoice in this
   system's books even though only one charge really happened). Either way,
   `invoice.status`/`order.status` cascade twice, and unwinding it afterward
   means a manual/support-driven refund-and-reconcile — exactly the kind of
   thing the single-use design in this plan exists to prevent, so this gap
   defeats the plan's own stated purpose for step 6 under concurrency.

   **Remediation — fits this codebase's existing style, no new DB
   infrastructure class needed:**
   1. Add one small helper to `src/services/dynamodb_service.py` alongside
      `put_item()` (`dynamodb_service.py:227-238`) that does a **conditional**
      put using the same boto3 `Table` object already returned by
      `get_table()`:
      ```python
      def put_item_if_absent(cls_or_name, item, condition_expr):
          table = get_table(cls_or_name)
          item = remove_none(convert_floats_to_decimal(
              item.to_dict() if hasattr(item, "to_dict") else item
          ))
          try:
              table.put_item(Item=item, ConditionExpression=condition_expr)
              return True
          except ClientError as e:
              if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                  return False
              raise
      ```
      Add it as a new function, don't change `put_item()` itself — every
      other DAO/table in this codebase relies on unconditional overwrite
      semantics (e.g. the mint endpoint's `active_pay_link_exp` overwrite is
      *supposed* to clobber the prior value), so this must be opt-in, used
      only for the one write that needs it.
   2. **Reorder the payments handler around a reserve-then-charge sequence**
      instead of the plan's original charge-then-record order:
      - First, attempt
        `put_item_if_absent(PayLinkConsumption, {"invoice_id": invoice_id,
        "exp": exp, "consumed_at": now, "payment_id": None},
        condition_expr="attribute_not_exists(invoice_id)")`. Because the
        table's key is the composite `(invoice_id, exp)`, this condition is
        exactly "no row exists for this token yet" — DynamoDB evaluates and
        writes atomically server-side, closing the race window entirely.
      - If it returns `False` (row already existed — a concurrent request
        won), return the same generic `403` used by every other
        `validate_pay_link_token` failure branch. **No payment is attempted
        in this branch** — this is what actually prevents the double-charge,
        not the pre-check in step 6 of the validator (that pre-check can
        stay as a cheap early-exit, but the conditional write is the real
        gate).
      - If it returns `True`, proceed to `PaymentLogic.create_payment(...)`.
      - If that call raises, **delete the reservation row**
        (`PayLinkConsumptionDAO.delete({"invoice_id": invoice_id, "exp":
        exp})`) before propagating the error — this is what makes a
        genuinely failed charge (declined card, gateway error) leave the
        token still usable for a legitimate retry, matching the plan's own
        stated intent ("a customer should be able to retry with the same
        still-live token if the charge itself never actually landed") and
        mirroring the compensating-delete pattern already used for `Payment`
        rows in `create_payment()`'s `except` blocks
        (`payment_management.py:255-263`) — same idiom, just applied to the
        consumption row instead of the payment row.
      - If `create_payment` succeeds, do a second, ordinary (non-conditional)
        write to fill in the real `payment_id` on the already-reserved
        consumption row — this second write has no race to guard against,
        the row already exists and already blocks replay regardless of
        whether `payment_id` is populated yet.
   3. **Not recommended for this feature:** wrapping the whole
      reserve+charge+cascade sequence in a real DynamoDB
      `TransactWriteItems` call. That would be the fully correct long-term
      answer, but it requires new low-level client plumbing this codebase
      doesn't have anywhere today (everything here uses the boto3 resource
      `Table` object, not `client.transact_write_items`), and would be a
      disproportionate amount of new shared infrastructure to introduce for
      one feature. The reserve-then-charge-with-compensation approach above
      gets the same practical guarantee (no double-consumption) using a
      pattern this codebase already relies on elsewhere.

   Given atomicity isn't the deciding factor, the real tradeoff is
   audit/analytics granularity vs. build cost:
   - **Cost of a separate table is low in this codebase** — confirmed by
     reading `src/dao/invoice_dao.py`/`order_dao.py`/`client_dao.py`: every
     DAO is a two-line `class XDAO(BaseDAO): model_cls = X` subclass, and
     `src/business_logic/db_setup.py`'s `setup_all_tables()` list is a flat enumerated
     list already covering 10 similarly narrow-purpose tables (including
     things like `Inquiries`, which is exactly this kind of
     "one row per customer-facing event, not folded into an existing core
     record" table). Adding `PayLinkConsumption` follows an established,
     cheap pattern — it is not a heavyweight ask here.
   - **What you'd lose by folding it into `Invoice`:** if an invoice ever has
     more than one pay-link mint→consume cycle over its lifetime (plausible
     under partial payments — mint a link, customer pays part of the
     balance, staff mints a new link weeks later for the remainder), scalar
     fields on `Invoice` only ever hold the *current* link's consumption
     state; each new mint overwrites the previous consumption record with no
     trace. The underlying `Payment` records themselves are still permanent
     either way (payments are never lost), but you lose the ability to
     answer "how many payments came in through a pay-link, and how long
     after minting" without reconstructing it from timestamps/heuristics
     after the fact — a dedicated ledger with `consumed_at` per `(invoice_id,
     exp)` answers that directly via a scan/GSI, with zero risk of
     interfering with `Invoice`'s read/write path (which already does a live
     GSI query on every `to_dict()` — a hot, central model you don't want
     growing scope for an ancillary, low-traffic feature).
   - **Recommendation: keep the plan's separate `pay_link_consumption`
     table** as originally proposed — the build cost is genuinely marginal
     here, and it keeps a core financial record (`Invoice`) from
     accumulating link-engagement bookkeeping fields that a future
     maintainer would have to understand are unrelated to invoicing/money
     math. Just fold in the `ConditionExpression` note above so "single-use"
     is actually enforced, not just checked-then-hoped.

## Additional holes found on a second pass

8. **The shared validator's own pseudocode contradicts the plan's stated
   intent to reject the admin key.** The plan's prose is explicit: "This
   function must reject the admin key outright before even reaching step 1
   ... these three endpoints accept only the ecom key + `X-Pay-Link-Token`."
   But the `validate_pay_link_token` pseudocode (original plan doc lines
   70-111) never once inspects `g.api_scope` — it only checks the
   `X-Pay-Link-Token` header/HMAC. Concretely, `check_api_key()`
   (`quart_app.py:53-98`) lets the admin key through **every** route
   unconditionally (the admin branch returns before `ECOM_ALLOWED_ROUTES` is
   ever consulted — that allowlist only applies to the ecom key), so an
   admin-key request to `GET /api/pay-link/<invoice_id>` or the payments
   endpoint reaches `validate_pay_link_token` freely. If that request happens
   to also carry a well-formed `X-Pay-Link-Token` (trivial for anyone with
   server access to `PAY_LINK_TOKEN_SECRET`, or simply forwarding/replaying a
   real customer's token), the pseudocode as written lets it through —
   silently satisfying the letter of "requires ecom key + token" stated
   nowhere in the checks themselves, while violating the doc's own stated
   hard requirement that these routes reject admin entirely. **Fix:** add an
   explicit first check — `if g.get("api_scope") != "ecom": return 403` — as
   literal step 0 in `validate_pay_link_token`, before header parsing. Don't
   rely on prose intent; the pseudocode needs to encode it.

9. **No order/invoice status guard — a canceled order's invoice can still be
   paid through a live pay-link.** Neither the mint endpoint nor the payments
   endpoint checks `order.status` or `invoice.status` for anything beyond
   `balance_due <= 0` (which only catches *already-paid* invoices, not
   canceled ones with an outstanding balance). Confirmed via
   `src/handlers/order_management.py:428`, the order-cancel handler sets
   `order.status = OrderStatus.CANCELED` and does **not** touch
   `invoice.status` or clear `invoice.active_pay_link_exp` — nothing in the
   existing cancel flow knows this new field exists, and the plan doesn't
   add that coupling either. So the sequence "mint a pay-link → order gets
   canceled (support request, fraud, whatever) → customer still holds the
   original link/email → link is still cryptographically valid (HMAC/`exp`/
   supersession all still check out) → they pay anyway" is fully possible
   as specced. It's also not purely theoretical that the money "goes
   nowhere useful": traced `OrderLogic.compute_payment_outcome`
   (`order_logic.py:161-196`) against `OrderStatus._ORDER`
   (`constants.py:29-42`) — `CANCELED` is the *last* entry in that ordering,
   so `OrderStatus.is_greater_than(CANCELED, PAYMENT_RECEIVED)` is `True`,
   which means the order's status is correctly left at `CANCELED` (not
   silently bumped back to `Payment Received`) — but the invoice still flips
   to `Paid` and a real `Payment` record still gets created and saved. The
   money is accepted and recorded as if everything were fine; only a human
   auditing the order status afterward would notice the mismatch. This is a
   pre-existing gap in the *general* `POST /api/payments/create` path too
   (nothing there blocks payment against a canceled order either), but it's
   a materially bigger risk for pay-link specifically: `POST
   /api/payments/create` is staff-operated, so a person is present to notice
   "wait, this order's canceled" before submitting; the pay-link flow is
   explicitly self-serve/unattended by design, so there's no human in the
   loop to catch it.

### Concrete recommendation for points 8-9

**Point 8 — literal fix, no open question.** Add as the actual first line of
`validate_pay_link_token`, before any header parsing:
```python
def validate_pay_link_token(request, invoice_id):
    if g.get("api_scope") != "ecom":
        return 403
    header = request.headers.get("X-Pay-Link-Token")
    ...
```
This is unambiguous — the plan's own prose already decided admin should be
rejected outright; the pseudocode just needs to actually say so.

**Point 9 — pick a concrete rule instead of leaving it as an open "product
decision."** The obvious-sounding fix ("block any terminal order/invoice
status") is wrong here: `Delivered` and `Completed` are documented in this
repo's own `CLAUDE.md` as terminal-but-still-refund/payment-eligible
(alongside `Deposit Received`/`Payment Received`) — and a customer who
already received their order but still owes a balance is plausibly the
*primary* scenario this whole feature exists for (the balance-reminder email
this plan is built around). Blocking payment on those statuses would break
the main use case, not protect it. The rule that actually matches the failure
mode found (money accepted into a *dead* order/invoice, not a *fulfilled*
one) is narrower and needs no further judgment call:
- **Order side:** reject if `order.status == OrderStatus.CANCELED` — this is
  the one status in `OrderStatus._ORDER` (`constants.py:29-42`) that means
  "this order is not happening," full stop; every other status (including
  `Delivered`/`Completed`) represents a real, fulfilled-or-in-flight order
  that can legitimately still owe money.
- **Invoice side:** reject if `invoice.status` is one of
  `{InvoiceStatus.CANCELLED, InvoiceStatus.REFUNDED, InvoiceStatus.CREDITED}`
  (`constants.py:62-84`) — these three exist specifically to mean "this
  invoice's money story is already closed," independent of the order's own
  status. `Paid` doesn't need to be in this set — it's already caught by the
  plan's existing `balance_due <= 0 → 409` check, no need to duplicate it.
- Apply this same two-part check in **both** the mint handler and the
  payments handler (mint should refuse to hand out a link for a dead
  order/invoice in the first place; payments re-checks it defensively in
  case the order/invoice died *after* a link was already minted and sent).
  Concretely, add right after loading `order`/`invoice` in each handler:
  ```python
  if order.status == OrderStatus.CANCELED or invoice.status in (
      InvoiceStatus.CANCELLED, InvoiceStatus.REFUNDED, InvoiceStatus.CREDITED,
  ):
      return error_response("This invoice is no longer payable", 409)
  ```
- **Also fix the root cause, not just the symptom:** add
  `invoice.active_pay_link_exp = None` (then `InvoiceDAO.save(invoice)`) to
  the order-cancel handler (`src/handlers/order_management.py`, around line
  428, wherever `order.status = OrderStatus.CANCELED` is set) — look up the
  invoice via `InvoiceDAO.get_by_secondary_key("OrderIdIndex", "order_id",
  order.order_id)` (the same GSI lookup pattern already used at
  `invoice_management.py:234`) if it's not already loaded in that handler.
  This means an already-issued link dies the instant the order does, so the
  payments-handler guard above becomes a defense-in-depth backstop rather
  than the only thing standing between a canceled order and an accepted
  charge.

10. **`PayLinkConsumptionDAO.exists(invoice_id, exp)` isn't a `BaseDAO`
    method either** — same category of issue as point 3. `BaseDAO` has no
    `.exists()`. Minor relative to points 8/9. **Resolved by point 7's
    remediation, no separate fix needed:** once the conditional
    `put_item_if_absent` reservation write from point 7 is in place, it
    **is** the existence check — drop the plan's separate
    `PayLinkConsumptionDAO.exists(...)` pseudocode step entirely rather than
    implementing a second, redundant (and non-atomic) lookup.

## TODO — hardening gaps found in *existing* endpoints (not pay-link-specific)

While tracing the pay-link plan's failure modes against real code, the same
classes of gap turned up in code that's already live today, not just in the
new feature. These aren't blockers for the pay-link plan itself, but they're
the same categories of risk (malicious actor with a valid API key doing
something the system should refuse, or a silent action nobody is told
failed) and belong on this repo's `TODO.md`.

1. **`POST /api/payments/create` has no order/invoice status guard —
   identical gap to pay-link hole #9, but already shipped.**
   `src/handlers/payment_management.py:157-264` never checks `order.status`
   or `invoice.status` before accepting a payment; a `Canceled` order with an
   outstanding balance can be paid today through the general endpoint, same
   as the pay-link flow could without the point-9 fix. Lower likelihood
   here since this endpoint is staff/admin-operated (a person is present to
   notice), but "the system will silently accept it" is still true — nothing
   in the response or logs flags the mismatch. **Fix:** apply the same
   `order.status == OrderStatus.CANCELED` /
   `invoice.status in (CANCELLED, REFUNDED, CREDITED)` guard proposed for
   pay-link here too, ideally by extracting both call sites' shared logic
   into the `PaymentLogic.create_payment(...)` method from point 1 so the
   guard only has to be written once and both flows inherit it.

2. **`Payment` model already has unused duplicate-prevention
   infrastructure — wire it up instead of building new plumbing.** Found
   while looking for how this codebase already handles idempotency:
   `src/models/payment.py` defines a `TransactionNumberIndex` GSI
   (`transaction_number` as HASH key, `payment.py:45,76`) **and** a
   `transaction_idempotency_key` field (`payment.py:110,122,166,201`,
   auto-generated as a 34-char ID if not supplied) — but grepping
   `src/handlers/payment_management.py` and `src/dao/payment_dao.py` for
   either name turns up **zero reads** of them anywhere. The GSI and field
   exist on the model but nothing ever queries them before creating a
   `Payment`. This is exactly the tool needed to close the double-submit
   race described in point 7 above (concurrent/retried requests creating two
   `Payment` rows for one real charge) — and it applies to the *existing*
   `POST /api/payments/create` today, not just the new pay-link endpoint.
   **Fix:** before `PaymentDAO.save(payment)` in both `create_payment()` and
   the future pay-link payments handler, check
   `PaymentDAO.get_by_secondary_key("TransactionNumberIndex",
   "transaction_number", data.get("transaction_number"))` (same generic
   `BaseDAO` method already used elsewhere, e.g.
   `invoice_management.py:234`) — if a non-refund `Payment` already exists
   with that `transaction_number`, reject as a duplicate (`409`) instead of
   creating a second row. This doesn't need new DynamoDB conditional-write
   plumbing at all — it's an existing GSI sitting unused. (It's still a
   read-then-write, not a true atomic guard — worth pairing with the
   `put_item_if_absent` approach from point 7 for the pay-link-specific
   consumption record where the stakes are self-serve/unattended, but for
   the general payments endpoint this GSI check alone is a large
   improvement over the current "no check at all.")

3. **A currently-live silent-failure bug: payment-received emails never
   send, and nothing detects it.** Already noted under point 2 above, worth
   its own line item since it's a live bug, not a hypothetical: `invoice.
   balance_due` at `payment_management.py:226` reads a bare instance
   attribute `Invoice` never sets (`balance_due` only exists as a local
   inside `Invoice.to_dict()`) — every call raises `AttributeError`, caught
   silently by the surrounding `except Exception as email_err:
   logger.error(...)` (line 250-252). Net effect: the internal
   "Payment Received" notification and the customer receipt email have
   likely never successfully sent from this code path, and the only trace
   is a log line nobody is alerted on (this repo has no audit-log/alerting
   infrastructure, per `CLAUDE.md`'s own "Authentication" section). **Fix:**
   change line 226 to `"balance_due": invoice.to_dict()["balance_due"]` (or
   reuse the already-fetched dict if one exists in scope). Separately worth
   a repo-wide grep for other `except Exception` blocks wrapping email/
   notification sends, to check none of them have the same class of typo
   silently eating a send.

4. **`X_API_KEY_ADMIN`/`X_API_KEY_ECOM` have real-looking default values
   baked directly into source — remove them, they cost nothing to remove.**
   `src/config/config.py:16-23` falls back to hardcoded key strings if the
   env var is unset. Anyone with read access to this (private) repo already
   has both default keys; the bigger risk is a deploy that forgets to set
   the real env var and silently serves traffic under the same
   publicly-known defaults quoted in this very document. Checked whether
   removing the defaults would break anything: `check_api_key()`
   (`quart_app.py:61-89`) already guards every comparison with `if api_key
   and ADMIN_API_KEY and ...` — a `None`/empty `ADMIN_API_KEY` already fails
   closed (every request 401s) rather than open, so this is a strictly safe
   change, not a behavior change contingent on anything else. **Fix:** drop
   the second argument to both `os.getenv(...)` calls.

5. **`BaseDAO.update()` is dead, broken code masquerading as part of the
   CRUD surface — fix or delete it, per this repo's own convention.**
   Already surfaced during the pay-link DAO review (point 3): `update()`
   (`src/dao/base_dao.py:301-316`) does `setattr(cls, key, value)` — mutating
   the **class**, not the instance passed in — and is called nowhere in the
   codebase (`save()` is the real idiom, used consistently). This is exactly
   the shape of thing `CLAUDE.md`'s "Removed / Dead Code" table already
   tracks (e.g. the old `require_api_key()`/`add_header()` cleanup). Left
   as-is, it's a landmine for the next person who reasonably assumes a
   method named `update()` sitting next to `create()`/`save()`/`delete()` is
   safe to call. **Fix:** either delete it and let `save()` remain the only
   write path (simplest, matches actual usage), or, if some future caller
   genuinely needs partial-field-update semantics, rewrite it to operate on
   the instance and add it to `CLAUDE.md` as a documented method — don't
   leave the current version in place either way.

6. **No throttling/rate-limiting anywhere in the app layer — flag as a
   deployment-level gap, not purely a code fix.** Every guessable-ID
   endpoint (`order_id`/`client_id`/`invoice_id`/`payment_id` are all 6 hex
   chars per `CLAUDE.md`'s own stated rationale for building the token
   system in the first place) and every token-bearing endpoint
   (`X-Order-Token`, and the new `X-Pay-Link-Token`) has no per-key or
   per-IP request throttling visible anywhere in this codebase — nothing in
   `quart_app.py`, no rate-limit middleware/library in `requirements.txt`.
   Token entropy makes brute-forcing the *secret* part infeasible, but nothing
   stops high-volume probing itself (cost/noise, not a secrecy break). This
   is very possibly already handled at the API Gateway/Lambda throttling
   layer outside this repo — worth confirming rather than assuming either
   way, and noting in `TODO.md` if it isn't.

7. **`GET /api/discounts/lookup?code=<str>`** — ecom-reachable, case-sensitive
   exact match, returns a clear `404`/`410`/`200` split. Combined with point
   6's lack of throttling, this is a low-severity but real oracle for
   enumerating valid/active discount codes. Standard e-commerce tradeoff
   (customers need to be told "invalid code" to self-serve), not something
   to silently change the response shape for — just worth pairing with
   whatever rate-limiting solution comes out of point 6 rather than treating
   as its own fix.

## Confirmed non-issues (plan is correct on these)

- `Order.allow_partial_payment` already exists (`src/models/order.py:157,187,210,255`)
  — no Order model change needed, matches the plan's claim.
- `PaymentMethod.ONLINE = "Online"`, `PaymentSource.HELCIM = "Helcim"`,
  `PaymentSource.SQUARE = "Square"` are all real, already-defined constants
  (`src/models/constants.py:96-130`).
- Adding `Invoice.active_pay_link_exp` is mechanical and safe: a nullable
  field needs no `attribute_definitions`/GSI entry (only key/GSI attributes
  need declaring), just three edits to `src/models/invoice.py`
  (`__init__`, `to_dict()`, `from_dict()`).
- No partial/prior implementation exists anywhere in `src/` — confirmed via
  repo-wide grep for `pay-link`/`pay_link`/`PAY_LINK`/`X-Pay-Link-Token`; the
  only hits are the original plan doc and its companion docs. This is a
  clean greenfield build.
- The existing `X-Order-Token` pattern (`src/core/security/access_control.py`) is a
  random opaque bearer secret hashed with SHA-256 and compared via
  `hmac.compare_digest` — genuinely different from the plan's self-describing
  `exp.hmac` token, and that's fine: the plan's token doesn't need to be a
  stored secret at all (only `active_pay_link_exp` is persisted), so it
  correctly doesn't try to reuse `generate_access_token`/`hash_access_token`.
  There's no separate `constant_time_equals()` utility in the codebase —
  `hmac.compare_digest` is the thing to call directly, same as the existing
  code does.
- The plan's "same transaction/write path as the Payment record" language for
  writing `pay_link_consumption` should be read loosely — this codebase has
  no real DB transactions; `create_payment()` does three sequential
  `.save()` calls with a compensating delete on failure. The plan's actual
  requirement (write consumption only *after* the payment is confirmed
  persisted, so a failed charge leaves the token still live for retry) is
  achievable with that same sequential-write-with-compensation style, just
  not literally transactional.

## Next step: fold these corrections into the original plan doc

Once whoever owns `docs/archive/PAY_LINK_DB_LAMBDA_IMPLEMENTATION_PLAN.md` agrees
with these findings, fold them in so an implementer doesn't have to
cross-reference two files:

- Replace the `create_payment_internal`/`compute_balance_due`/`get_by_id`/
  `.update()`/`.exists()` pseudocode throughout with the corrected
  `PaymentLogic.create_payment(...)`, `invoice.to_dict()["balance_due"]`,
  `InvoiceDAO.get({...})`/`OrderDAO.get({...})`/`ClientDAO.get({...})`,
  `InvoiceDAO.save(invoice)`, and `put_item_if_absent`-based reservation
  calls from the corrections above (points 1-3, 10).
- Add the two missing `ECOM_ALLOWED_ROUTES` entries and the blueprint
  registration step to the "New endpoints" section (point 4-5).
- Correct the `PAY_LINK_TOKEN_SECRET` config section to describe the
  per-request 500 guard (not a nonexistent fail-startup pattern) and the
  "no default value" requirement, with the two call sites named explicitly
  (point 6).
- Add the `db_setup.py` table-registration step for `PayLinkConsumption`
  (point 7), plus the `put_item_if_absent` conditional-write remediation
  and reserve-then-charge-with-compensation sequencing for the payments
  endpoint (point 7's full remediation).
- Add the explicit `g.api_scope != "ecom"` check as literal step 0 of
  `validate_pay_link_token` (point 8).
- Add the `order.status`/`invoice.status` guard to both the mint and
  payments endpoints, plus the order-cancel-handler change to clear
  `invoice.active_pay_link_exp` (point 9).
- Add a note pointing at `TODO.md` for the 7 existing-endpoint gaps found
  during this review (payments-endpoint status guard, unused
  `TransactionNumberIndex`/idempotency-key infra, the live
  `invoice.balance_due` email bug, config default-value removal, dead
  `BaseDAO.update()`, rate-limiting, discount-lookup enumeration) — these
  are out of scope for the pay-link feature itself but were found while
  verifying it, and per this repo's Documentation Sync Rule they should be
  recorded, not lost.
- Per this repo's Documentation Sync Rule, if any of the above changes
  `API_CONTRACT.md`-visible shapes (none currently do — these are all
  internal-implementation corrections to a not-yet-built feature) or
  anything `CLAUDE.md` documents, update `CLAUDE.md` in the same change.

## Verification

This was a documentation/code-consistency review, not an implementation —
there is nothing to run. The "verification" is the corrections above being
folded into the original plan doc, after which its own 7-step verification
checklist (mint / read / supersession / payment / replay / cross-invoice
replay / admin rejection) becomes the right test plan for the actual
implementation.
