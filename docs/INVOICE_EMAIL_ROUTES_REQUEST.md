# Invoice and balance-reminder email routes (request to the DB team)

**Status: built and deployed to `test-nahoana-tenant-db` (2026-12-22); prod not deployed. Contract `V2-0.0.10`.** The proposal below is the console's original text; where the owner decided otherwise the "Decisions" table and the "Implementation" section win. Not yet exercised with a real send on test.

| Date | Change |
|---|---|
| 2026-12-21 | Raised by the console; contract reviewed `V2-0.0.8`. |
| 2026-12-22 | DB response and owner decisions (customer cap, own verified sender, `409 DUPLICATE_SEND`, link retires the earlier one, no `email.send_*` switch). `V2-0.0.9`: VIEWER and MANAGER read `email.sender`. |
| 2026-12-22 | Both routes built, tested offline (`tests/test_invoice_email.py`), contract `V2-0.0.10`, Postman folder "4b", deployed to the test function. "Implementation" section added for the console team. Questions 1 to 4 answered; Interim and Acceptance updated. |

Raised 2026-12-21 by the shared admin console (`nahoana-tenant-admin`). Contract reviewed: `API_CONTRACT_V2.md` V2-0.0.8. Decision D7 (owner): the DB owns staff-sent invoice mail. You offered `POST /api/invoices/<id>/send`; this is the write scope we ask for.

## Why

Staff send two emails from the console today, built in `src/services/mailer.js` and sent through the console's own SES:

1. **Invoice** (`InvoiceController.sendEmail`): invoice number, date, total, line items with their customization choices, a "Pay now" link, and, once the invoice is `Paid`, receipt wording with a payments table.
2. **Balance reminder** (`InvoiceController.sendBalanceReminder`): the next instalment amount, the balance left after it, a signed pay link, and wording that differs for an instalment versus the final payment.

That means the console has to hold a mail sender, per-tenant branding in HTML, the pay-link logic and the instalment arithmetic, and none of it follows the tenant's `email` settings, the `send_*` switches, the daily caps or the audit log. The DB already renders and sends the order confirmation, payment receipt, OTP and reset mail. Moving these two removes mail code from the console and gives one place that knows the tenant's sender, language and limits.

## Routes

### `POST /api/invoices/<invoice_id>/send`

| Property | Proposal |
|---|---|
| Who | staff session MANAGER or above; tenant admin key allowed |
| Body | `recipient_email` (optional; default the client's email; must look like an email; at most 254 characters). Unknown fields: `400 VALIDATION_FAILED` |
| Behaviour | Sends the invoice email. When the invoice is `Paid`, uses the receipt wording and includes the non-refund payments, oldest first (date and amount). Lines carry the customization choices. |
| Pay link | When the invoice is payable (not `Paid`, not `Cancelled`, not `Refunded`, not `Credited`) and the order has a live order-view or pay link scope allowed by `order_self_service_mode`, include a "Pay now" link minted by the DB itself. If minting fails, send without the link and say so in the answer. |
| Sender | `email.sender` when `email.sender_verified`, else the shared sender (your existing rule); reply-to `email.orders_group`; footer from `store` and `branding.tagline`, logo from `branding.logo_url` (the six email fields only). |
| Gates | `403 FEATURE_DISABLED` is not needed (no flag), but respect `email.send_order_update` if you consider this an order update; tell us which switch applies. `403 TENANT_READ_ONLY` while suspended. |
| Limits | count against `limits.staff_emails_per_day`; `429 RATE_LIMITED` with `Retry-After` when exceeded |
| Answer | `200` `{ sent_to, subject, pay_link_included: bool, receipt: bool }` and a message. A failed send returns the error, not a silent `200` (staff need to know). |
| Audit | event `invoice_emailed` with actor, invoice id, recipient domain (not the full address), `receipt` flag |

### `POST /api/invoices/<invoice_id>/send-balance-reminder`

| Property | Proposal |
|---|---|
| Who | staff session MANAGER or above; tenant admin key allowed |
| Preconditions | `balance_due > 0` and the order allows partial payment, else `409` with `error_code` (`NO_BALANCE_DUE` or `PARTIAL_PAYMENT_NOT_ALLOWED`) |
| Body | `recipient_email` (optional, as above); `amount` (optional decimal string; default the next instalment from the invoice's `payment_schedule`). The DB caps it at `balance_due` and applies the tenant's minimum-deposit rule the same way the pay-link intent does. |
| Behaviour | Sends the reminder with the amount due now, the balance after it, and a pay link (`/api/pay-link/<id>/token`, minted by the DB, expiry from `links.pay_link_expiry_seconds`). Wording is "next instalment" when more instalments follow and "this completes your order" for the last. |
| Gates | feature `partial_payment` must be on (`403 FEATURE_DISABLED`); `403 TENANT_READ_ONLY`; the same daily cap |
| Answer | `200` `{ sent_to, amount, balance_after, due_context: "installment" | "final", pay_link_expires_at }` |
| Audit | event `balance_reminder_sent` |

Both routes should be idempotent per minute for the same invoice and recipient (a double click sends once and returns the same answer), or return `409 DUPLICATE_SEND`; tell us which.

## What the console does afterwards

- Staff buttons call these two routes through the session; the console no longer holds a sender, SES permission for invoices, the pay-link signing secret or the mail templates for them.
- It shows the DB's answer (including `pay_link_included: false`) and keeps its current confirmation modal, with the preview amount read from the same `payment_schedule` field.
- Remove `mailer.sendInvoice`, `mailer.sendBalanceReminder`, `src/services/payLink.js` and `PAY_LINK_URL_SIGNING_SECRET`.

## Interim

**Superseded 2026-12-22: the routes exist on the test function (not on prod).** The text below is only for a console that has not switched yet; the shared sender is no longer an option for customer mail.

Until these routes exist, the console keeps sending through its own SES, applying your sender rule (`sender_verified` or the shared sender). That needs the console to read `email.sender`, which is ADMIN only on `GET /api/tenants/current/settings`; see the question below.

## DB team response (2026-12-22)

**Status: built and deployed to the test function 2026-12-22 (contract `V2-0.0.10`); prod not deployed.** Both routes, the two templates (`src/email_template/invoice_email.py`), `InvoiceEmailLogic`, the duplicate guard (`AuthAttemptDAO.release` gives a failed send its minute back), audit events `invoice_emailed` / `balance_reminder_sent`, tests (`tests/test_invoice_email.py`) and Postman requests exist. Error codes added: `DUPLICATE_SEND`, `NO_BALANCE_DUE`, `PARTIAL_PAYMENT_NOT_ALLOWED`, `INVOICE_NOT_PAYABLE`, `EMAIL_SEND_FAILED` (502). The pay-balance link carries no console `sig` (the DB cannot sign it): the storefront must accept `/pay-balance/<invoice_id>?amount=&exp=&plt=` without it.

**Decisions (owner, 2026-12-22)**

| # | Decision |
|---|---|
| 1 | **Cap.** These are customer mails: they count against `limits.emails_per_day`, never `staff_emails_per_day` (that one is the staff sign-in budget). |
| 2 | **Sender.** They go from the tenant's own verified sender, never the shared sender ([CUSTOMER_MAIL_SENDER_RULE_REQUEST.md](CUSTOMER_MAIL_SENDER_RULE_REQUEST.md)). Not the console's rule above ("else the shared sender"). |
| 3 | **Duplicates.** `409 DUPLICATE_SEND` when the same invoice and recipient were sent within a minute. |
| 4 | **Pay-now link.** Sending mints a fresh link, which retires the earlier one (single-live token). The console's confirmation modal tells staff that earlier payment links stop working; the answer reports `pay_link_included` (invoice) and `pay_link_expires_at` (reminder). |
| 5 | **Switch.** No `email.send_*` switch governs these mails: a deliberate staff action. |

**Done already**

- Question 2 below: `GET /api/tenants/current/settings` gives a VIEWER and MANAGER `email.sender` and `email.sender_verified` (contract `V2-0.0.9`).
- The sender rule above, enforced at tenant creation and written into the tenant HOWTO.

**Answers**

1. No switch (decision 5).
2. Done, `V2-0.0.9`. Interim: the console sends from `email.sender` only when `email.sender_verified` is true, and otherwise does not send (the shared sender is no longer an option for customer mail).
3. Templates follow `locale.locales` in order, not just the first entry, and only French and English exist: `["fr-CA","en-CA"]` renders both, French first; `["en-CA"]` English only (`src/email_template/language.py`, `Language`). The two new templates will use it, so French wording is written too.
4. About 3 to 4 working days; date for the test function once the owner schedules it.

## Implementation (DB team, 2026-12-22, contract `V2-0.0.10`, for the console team)

Both routes are built and tested offline; they reach the test function when the owner deploys. This section is what the console needs to switch over. Source of truth: `API_CONTRACT_V2.md` (`/api/invoices/<id>/send`, `/send-balance-reminder`).

**Differences from the proposal above (owner decisions win)**

| Proposal | As built |
|---|---|
| Cap `limits.staff_emails_per_day` | `limits.emails_per_day` (customer mail); `429 RATE_LIMITED` with `Retry-After` |
| Sender: own sender, else the shared one | Own verified `email.sender` only; no sender or not verified: `502 EMAIL_SEND_FAILED` (nothing sent) |
| Idempotent or `409` | `409 DUPLICATE_SEND` for the same invoice and recipient within a minute; a failed send frees the minute |
| Respect `email.send_order_update` | No `email.send_*` switch governs these mails |
| Reminder link from `/api/pay-link/<id>/token` | Same token (`PayLinkLogic.mint`), already inside the URL below |
| Footer, logo | From the tenant's branding (`logo_url`, name, contact, address), the six email fields only |

**Request**

| Route | Body (unknown field: `400`) | Who |
|---|---|---|
| `POST /api/invoices/<invoice_id>/send` | `recipient_email` optional (default the client's email; valid, at most 254 characters; none available: `400`) | MANAGER or above, admin key; storefront key `403`; VIEWER `403`; suspended tenant `403 TENANT_READ_ONLY` |
| `POST /api/invoices/<invoice_id>/send-balance-reminder` | `recipient_email` optional; `amount` optional decimal | same, plus feature `partial_payment` (`403 FEATURE_DISABLED`) |

**Answers**

- `/send`: `200 {sent_to, subject, pay_link_included, receipt}`. `receipt: true` when the invoice is `Paid` (receipt wording, payments listed oldest first, no link). `pay_link_included: false` when the invoice is cancelled, refunded, credited, has no balance, the tenant's `order_self_service_mode` is `staff_only`, or minting failed (the mail still goes).
- `/send-balance-reminder`: `200 {sent_to, amount, balance_after, due_context: "installment" | "final", pay_link_expires_at}` (`pay_link_expires_at` is a unix time). Default `amount` is the next instalment of `payment_schedule.next.amount_due` (else the balance); it is capped at the balance; the minimum deposit and `intent_rule` apply (`422`, as for a pay-link intent).
- Errors, all with `error_code`: `409 DUPLICATE_SEND`, `409 NO_BALANCE_DUE`, `409 PARTIAL_PAYMENT_NOT_ALLOWED`, `409 INVOICE_NOT_PAYABLE`, `429 RATE_LIMITED`, `502 EMAIL_SEND_FAILED`, `404` unknown invoice, `400` validation.

**Links (what the customer receives)**

- `/send`: `<urls.shop or platform storefront>/order/<order_id>?t=<token>`, a `pay`-scope order-view token (expiry `links.order_view_expiry_seconds`, capped by the tenant's self-service mode).
- Reminder: `<shop>/pay-balance/<invoice_id>?amount=<cents>&exp=<unix>&plt=<pay-link token>` (expiry `links.pay_link_expiry_seconds`). **There is no `sig`**: only the console could sign it, and the DB holds no console secret. The storefront must accept this URL without `sig`.
- **Each send mints a new link and retires the earlier one** (single-live token; `/send` supersedes the order-view link, the reminder supersedes the pay link). The confirmation modal should say that earlier payment links stop working.

**Language and look.** French and English by `locale.locales`, in order (`["fr-CA","en-CA"]` is bilingual, French first). Subject example: `Your <store> invoice <number>` / `Your <store> receipt <number>` / `Payment reminder from <store> - <number>`.

**Audit.** `invoice_emailed` (recipient domain only, `receipt` flag) and `balance_reminder_sent` (domain, amount), actor the signed-in user.

**What the console can remove.** `mailer.sendInvoice`, `mailer.sendBalanceReminder`, `src/services/payLink.js`, `PAY_LINK_URL_SIGNING_SECRET`, and the interim "send from `email.sender` if verified" path: once these routes are live the console never sends invoice mail itself. Keep reading `payment_schedule` for the modal's preview amount.

**Code.** `InvoiceEmailLogic` (`src/business_logic/customer/invoice_email_logic.py`), templates `src/email_template/invoice_email.py`, handlers in `src/handlers/crud/invoice_management.py`, duplicate guard `AuthAttemptDAO.hit` / `release`, tests `tests/test_invoice_email.py` (success, receipt, no link, duplicate, cap, sender unverified, roles, storefront key, isolation), Postman folder "4b" in the invoices collection.

## Questions (all answered, 2026-12-22)

1. Which `email.send_*` switch, if any, governs these two mails? **None** (decision 5).
2. `email` settings are ADMIN only, but MANAGER sends these mails. Not an issue once the DB sends them. For the interim, may a MANAGER read `email.sender` and `email.sender_verified` (not the groups)? **Yes**, `V2-0.0.9`.
3. Template language: do you render by `locale.locales[0]`? We only ship English now. **No:** all of `locale.locales`, in order (French and English exist).
4. Estimated size, and a date for the test function. **Done 2026-12-22** (about 3 to 4 working days as estimated; deployed to the test function the same day).

## Acceptance (met offline by `tests/test_invoice_email.py` on 2026-12-22; a real send on test is still to do)

- A MANAGER on tenant A sends an invoice and a reminder; the mail comes From tenant A's own verified sender (never the shared sender: an unverified or missing sender is `502 EMAIL_SEND_FAILED`), with A's logo and footer; tenant B is unaffected.
- A VIEWER gets `403 ROLE_FORBIDDEN`; a suspended tenant gets `403 TENANT_READ_ONLY`; over the daily cap gets `429`.
- A `Paid` invoice mail reads as a receipt with its payments; a `Cancelled` invoice carries no pay link.
- The contract (`build_contract.py`, version bumped) lists both routes and their audit events.
