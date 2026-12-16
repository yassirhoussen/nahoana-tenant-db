# Audit coverage for the business handlers

Request (owner, 2026-12-14), after the handler pass left only `payment_added`, `refund` and `record_purged` written.

## Gap

The audit framework (Phase 4B) existed, but of the ~80 write methods on the business handlers only three events were
written. Seven event types were defined and never used. Who created, changed, cancelled or refunded an order,
invoice, client, item or inquiry was not recorded.

## Change

1. **Generic events in `BaseHandler`** (33 standard-verb methods: create, update, delete, purge, bulk). Every write
   goes through `BaseHandler.save_audited()`: the record and its event are **one transaction** (`BaseDAO.save_with`;
   a conditional `If-Match` update uses `BaseDAO.save_if_unchanged(..., *extra_ops)`, `transact_write` ops may now
   carry condition values). Events: `record_created` (every field), `record_updated` (only what changed; none when
   nothing did), `record_deleted` (the soft delete's status change), `record_purged` (as before). Per handler:
   `audit_verbs` (default create/update/delete), `audit_hide` (fields left out), `audit_mask` (personal data: the
   event says the field changed, stores `[hidden]`). Clients and inquiries mask what a customer wrote.
2. **Hand-written events** where the action has a meaning a field diff doesn't carry:
   - orders (`order_service.py`): `record_created`, `order_edited` (general edit, items, tip, address, override items /
     address), `order_status_advanced` (status change, override), `order_canceled` (cancel, or a status change to
     Canceled), `partial_payment_changed`. `OrderHandler.audit_verbs = ()`: the cancel is one event, not two.
   - invoices (`invoice_logic.py`): `record_created`, `record_updated` (resync), `invoice_status_changed` (status
     by hand; Paid also writes `order_status_advanced` for the order), `invoice_reconciled` (one summary event;
     every repair and the event are one transaction, `transact_save()` in `base_dao.py`).
   - clients: `store_credit_issued`, `store_credit_redeemed` (in the same transaction as the ledger entry),
     `client_merged` (new type; since 2026-12-16 it is written in the same transaction that marks the secondaries merged, a failed merge writes a `failure` event, and a refused merge writes nothing).
   - preorder: `record_created` for the new client; the order goes through `order_service.create`.
3. **Handler-added endpoints use the same helper**: category and discount set-status, client add-note and the
   inquiry status change call `save_audited(record, "update", before)`; the item components (options, sizes, images,
   customization groups and choices, associated items, set status, move category) write `record_updated` through
   `audit.save_changed` (a text diff of the item's fields).

4. **The refund cascade is one transaction** (`PaymentLogic.refund`): the negative refund record, the original payment,
   the invoice and the order are written together with `refund`, `invoice_status_changed` and `order_canceled`
   events; a refused transaction changes and records nothing. `client_merged` (2026-12-16): a merge can move more records
   than one transaction holds, so the moves are undone by hand if the merge fails, but the commit step (secondaries marked merged
   plus the event) is one transaction, so the event exists exactly when the merge took effect.

## Not audited, on purpose

- Reads, the delivery estimate, the order-confirmation email, link-token minting.
- The storefront's own inquiry submission (the inquiry is the record).
- `payment_added` / `refund` keep their existing events.

## Acceptance

`tests/test_audit_coverage.py` (a refused refund transaction changes and records nothing; single and bulk writes, unchanged update writes nothing, masked data never appears
in an event, each hand-written event, a cancel is one event, tenant isolation of events). The existing handler suites
still pass. `API_CONTRACT.md` §10A lists the event types.
