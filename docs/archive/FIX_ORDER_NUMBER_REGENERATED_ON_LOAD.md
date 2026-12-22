# Fix: `Order.order_number` regenerated on every load instead of read from storage

## Bug

`Order.order_number` is supposed to be generated once at creation
(`Order.__init__`'s `order_number or self.generate_unique_number(...)`) and
then persisted/read back unchanged forever, exactly like
`Invoice.invoice_number` already does.

`Order.from_dict()` (`src/models/order.py`) never passed the stored
`order_number` from `data` into the constructor. Because `__init__` falls
back to `generate_unique_number(...)` whenever `order_number` is falsy,
every single rehydrate of an `Order` from DynamoDB generated a brand-new
random number in memory, discarding the one actually stored on the row.

Observed:
```
GET /api/orders/full/orders_0a4cb1  ->  SV-261115-39469
GET /api/orders/full/orders_0a4cb1  ->  SV-261115-03329   (same order, moments later)
GET /api/orders/full/orders_0a4cb1  ->  SV-261115-40936
```

## Impact

- Every read-only endpoint returned a different `order_number` per call —
  purely a display bug there, no write.
- Every endpoint that loads an order via `OrderDAO.get()` and then calls
  `.save()` (nearly every update path in `order_management.py` — status
  changes, item edits, tip/address updates, cancellation, etc.) **persisted**
  the freshly-regenerated random number back to DynamoDB, silently replacing
  the real stored value and burning an extra `OrderNumberIndex` collision
  check on every write.
- Net effect in production: any order that received at least one update
  since the human-readable order-number feature shipped
  (`ea0d1f5`, `docs/archive/ORDER_NUMBER_HUMAN_READABLE_REQUEST.md`) may have had
  its `order_number` silently replaced one or more times. The number a
  customer/staff member saw/printed/communicated earlier (e.g. on an
  emailed confirmation) can differ from what's stored now. This is **not
  recoverable** — the original value was overwritten, not archived.

`Invoice.from_dict()` already passes `invoice_number=data.get("invoice_number")`
correctly — only `Order` had this gap.

## Fix

`Order.from_dict()` now passes `order_number=data.get("order_number")` into
the constructor, so a stored value is always reused and the
`generate_unique_number()` fallback only fires for genuinely new orders
(`order_number` absent, i.e. never persisted before).

**Extra safety net — backfill on write:** `OrderDAO.save()` now checks
`order_number` immediately before every write and generates one via
`generate_unique_number("OrderNumberIndex", "order_number")` if it's
missing or an empty string, so any order that somehow still reaches
`save()` without one (a row that predates the field, or any other gap in
a load path besides the one just fixed) gets healed on its very next
update rather than being written back without a number again. This is a
defensive backstop, not the primary fix — the primary fix is
`from_dict()` now round-tripping the value correctly.

## Not part of this fix

No backfill/reconciliation of already-drifted `order_number` values is
possible — there's no record of what number was first generated per order,
since each subsequent load-then-save overwrote it. After this fix ships,
whatever value is currently stored on each order becomes stable going
forward (the bug stops compounding), but it may not match what was
previously communicated to a customer for orders updated before the fix.
