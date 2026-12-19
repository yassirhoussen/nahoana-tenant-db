# Clients, invoices and payments on declared routes

Three handlers from the handler pass (2026-12-14). Clients and invoices are `BaseHandler` resources; payments is a
`BaseHandler` too, but only its read verbs are standard: a payment is a financial record other records depend on, so
writing one goes through endpoints over `src/business_logic/`. Tests: `tests/test_client_handler.py`,
`tests/test_invoice_handler.py`, `tests/test_payment_handler.py` (the older `tests/test_payment_integrity.py` still
passes unchanged). Postman: `postman/nahoana-tenant-db.{clients,invoices,payments}.collection.json`. Contract:
API_CONTRACT.md sections 1, 7 and 8, each with its generated route table.

| | Handler | Business logic | Standard verbs |
|---|---|---|---|
| Clients | `client_management.py` | `client_logic.py` (new) | list, get, create, update (no delete) |
| Invoices | `invoice_management.py` | `invoice_logic.py` (extended) | list, get, update, delete (soft), purge |
| Payments | `payment_management.py` | `payment_logic.py` (extended) | list, get |

## What the framework gained

- `BaseHandler.list_params`: query parameters a list reads itself (`?include_merged`, `?from` / `?to`), so the
  strict "unknown filter is a 400" rule still holds for everything else.
- `BaseHandler.dump_one(record)`: how a single record leaves a unique lookup / `GET /id/<id>` (clients add
  `duplicate_hint` there).
- Schema fields `Email` and `Phone` (`src/core/model_helpers/validators`).
- `PaymentRejectedError` is now an `NhBaseException`: raised under any route it becomes the standard error response, with
  its `code` / `payment_id` beside the message (`409 duplicate_transaction` is unchanged on the wire).

## Clients

`ClientHandler`. Lookups: `email`, `phone_number` (neither unique: duplicates wait for a merge), `status`
(`active`, `inactive`, `deleted`, `merged`). The list hides merged accounts unless `?include_merged=true` or
`?status=merged`. A single read adds `duplicate_hint` when another active client shares the email or phone.
`credit_balance` is shown on every record. Endpoints beyond the standard verbs: `add-note` (PUT and POST),
`merge-preview`, `merge`, `credit` (feature `store_credit`), and the deprecated `get/by/<action>/<value>`.

`client_logic.merge()` validates every secondary before writing anything, re-points orders, invoices and payments
(payments through `OrderIdIndex`, plus a second pass for payments with a `client_id` and no order), marks the
secondaries `merged` with `merged_into`, and puts every record it saved back on any failure.

Behaviour changes to confirm with `nahoana-tenant-admin`:

1. A body field the API doesn't know is `400 VALIDATION_FAILED` with `data.errors[]`; `merged_into` can't be
   written, and `notes` only on create (afterwards through `add-note`; the merge sets `merged_into`).
2. `status` is `active`, `inactive` or `deleted`; `billing_address` needs civic number, street, town, province and
   postal code; email and phone are validated.
3. `GET /get/by/<action>/<value>` is deprecated (use `/email/<v>`, `/phone_number/<v>`, `/id/<v>`).
4. `add-note` also answers POST and accepts `{"note": "..."}` (the legacy `{"notes": {"note": ...}}` still works).
5. `merge`: `primary_id` in the body is optional but must equal the client in the URL.
6. Records show `merged_into: null`; list takes `?sort=`, `?status=`, `?client_type=`.
7. A bug fixed on the way: `Client(created_at=None)` evaluated `None or now()` and ignored a stored date.

## Invoices

`InvoiceHandler`. An invoice is built from an order, so `POST /create`, `/generate/<order_id>`, `/<id>/resync`,
`/<id>/reconcile-status` and the status routes are endpoints, not CRUD. Reads are MANAGER (`/order/<order_id>` stays
VIEWER); `reconcile-status` is SUPER_ADMIN; purge is ADMIN. The storefront key reaches `POST /create` and
`GET /id/<id>` with the order's `X-Order-Token` (`read` scope or more for the read; the real token for create).

Behaviour changes:

1. `PUT /update/<id>` accepts only `charge_type` and `charge_amount` (it used to set any attribute, totals and
   status included). Status has its route; totals come from `/resync`.
2. `DELETE /delete/<id>` is soft (status `Cancelled`, pay link revoked). `DELETE /purge/<id>` (ADMIN) removes the row,
   `409` while payments exist. It used to hard-delete with no check.
3. `POST /create` with `payment_type` "Cash" in any letter case carries no card charge (the old test compared to
   `"CASH"` and never matched).
4. Unknown body field or list filter: 400. `?q` searches the invoice number and the client's name; `?from` / `?to`
   are ISO dates on the creation day.
5. `PUT /update/status/<id>` (status in the body) is deprecated for `/update/<id>/status/<status>`; both answer
   PUT and POST.

## Payments

`PaymentHandler`. Reads: `GET /list` (filters `order_id`, `invoice_id`, `client_id`, `status`, `payment_type`,
`payment_source`, `payment_stage`; `?q` on transaction number and ids; an order's list is read from `OrderIdIndex`),
`GET /id/<id>`, lookups `invoice_id` (`/invoice/<id>` is kept as its alias), `transaction_number`, `status`, and
`GET /order/<order_id>` (storefront key with the order token, `read` scope; `[]` with "no payment found" when none).

Writes, all over `PaymentLogic`:

- `POST /create` (storefront key with the token; `pay`-scope derived tokens may record only Helcim / Square payments,
  forced Online): the stage and the invoice / order cascade are computed by the logic, a gateway transaction number
  is claimed atomically (see "Payment Flow" in CLAUDE.md).
- `DELETE /refund/<id>` and `POST /refund/manual/<id>`: one `PaymentLogic.refund()` core with the two entry rules the
  old handler had (gateway-agnostic vs. manual sources, Completed only, terminal invoice / canceled order a 409).
  Each refund is audited (`refund` event, written after the cascade, never failing the refund).
- `PUT /cancel/<id>`, `PUT /failed/<id>`: a Pending payment only.
- `POST /redeem-credit` (feature `store_credit`).

Behaviour changes:

1. `POST /create` refuses an unknown field, a non-positive amount, a bad `payment_datetime`, a `payment_source` /
   `payment_type` / `status` outside the constants, and an invoice that isn't the order's (the old handler never
   compared them, so a token for order A could settle invoice B). The amount is `amount` (documented) or `total`
   (what the logic read; sending only `amount` used to record 0).
2. `cancel` and `failed` answered 500 every time (an `await` on a sync call and a constant that doesn't exist); they
   now work for Pending payments and answer 409 otherwise.
3. `redeem-credit` also refuses an invoice that isn't the order's or isn't payable (409) and removes what it wrote if
   a later write fails (it used to leave a payment without its ledger debit).
4. Records no longer show `tenant_id`, `PaymentMethod`, `Created_at`, `Updated_at` (constructor spellings);
   `payment_method`, `created_at`, `updated_at` are there as before.
5. Refunds answer exactly what they did (`refund_amount` is a number on the manual route and a string on the other,
   as before).

## Declarations

`client_management`, `invoices_management` and `payment_management` moved to `blueprints` in
`route_manifest.json` (and `tests/route_manifest_full.json`); their lines left `route_roles.py` (roles and storefront
access are declared on the routes). Deprecations are in the manifest `routes` map; deletes in `deletes`.
`scripts/route_table.py` and `tests/test_api_contract_routes.py` now require clients, invoices and payments.
