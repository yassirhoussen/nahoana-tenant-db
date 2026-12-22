# Backend request: Human-readable, collision-resistant invoice numbers

**Requested by:** romy.lai@sweetvanilla.ca
**Requested:** 2026-08-27
**Status:** Implemented (2026-08-27) — shares `BaseModel.generate_unique_number()` with
`Order.order_number`, wired into `Invoice.__init__` via the `InvoiceNumberIndex` GSI.
**Companion doc:** [`ORDER_NUMBER_HUMAN_READABLE_REQUEST.md`](ORDER_NUMBER_HUMAN_READABLE_REQUEST.md)
— same mechanism and rationale, applied there to `Order.order_number`. This doc only calls out
what's specific to invoices; read the companion doc first for the full design (format, config,
generation algorithm, "which random width", migration policy).

## Why

`Invoice.invoice_number` uses the same `generate_number()` helper as `Order.order_number`
(`src/models/invoice.py:199` → `self.invoice_number = invoice_number or self.generate_number()`),
producing the same 16-digit, non-human-readable, non-tenant-scoped string. Same problem, same fix.

## Format

Identical structure to the order number:

```
{TENANT_PREFIX}-{YYMMDD}-{RANDOM}
```

Example: `SV-260827-91007`

Reuses the **same** `ORDER_NUMBER_TENANT_PREFIX` env var and the same
`generate_human_number(tenant_prefix, random_digits)` helper from `src/utils/utils.py` — one
generator function, called from both `Order` and `Invoice`. Do not fork a second config key
(e.g. `INVOICE_NUMBER_TENANT_PREFIX`) — it's the same tenant issuing both documents, and a second
knob would let the two prefixes drift out of sync with no reason to.

**Open question:** should the invoice number carry a distinguishing character from the order
number (e.g. an `I` vs `O` marker, or reuse the same random suffix width) so that someone glancing
at a number can tell an order number from an invoice number without other context? This spec
assumes **no distinguishing marker** — order numbers and invoice numbers are shown in different UI
contexts (order confirmation vs. invoice/receipt) that already label which is which, and the two
draw from separate GSIs (`OrderNumberIndex` vs `InvoiceNumberIndex`) so there's no lookup ambiguity
either. Flag if a marker is actually wanted.

## Collision handling

Same approach as orders: `Invoice` already has an `InvoiceNumberIndex` GSI (see
`src/models/invoice.py:153-154`). Add the same bounded-retry-against-the-GSI logic at the point
`Invoice.generate_number()` is currently called (`src/models/invoice.py:199`), via the same shared
helper described in the companion doc (a `generate_unique_invoice_number()` wrapper, or a single
generic `generate_unique_number(model_cls, index_name, key_name, tenant_prefix, random_digits)`
shared by both models — preferred, since the retry logic itself doesn't differ between the two).

## Migration

Same policy as orders: **do not backfill existing `invoice_number` values.** Invoices are the more
sensitive of the two here — they're the document customers may have already used for accounting,
tax, or reimbursement purposes, so a retroactive rewrite is a harder "no" than for order numbers.
New format applies only to invoices created after this change ships.

## Acceptance criteria

- [x] New invoice numbers follow `{PREFIX}-{YYMMDD}-{RANDOM}` using the same
      `ORDER_NUMBER_TENANT_PREFIX` config key as orders (no new env var).
- [x] Collision retry loop in place, sharing the generic helper with the order-number
      implementation rather than a duplicated copy — verified via the same mock-based collision
      test described in the companion doc.
- [x] Existing invoices' `invoice_number` values are untouched.
- [ ] `API_CONTRACT.md` updated if the field's format/length is documented there, synced to
      `sw-admin-console` and `sw-shop-front-lambda` per CLAUDE.md's API Contract Sync rule.
- [x] CLAUDE.md updated to note invoices share the order-number format/generator, per the
      Documentation Sync Rule.
