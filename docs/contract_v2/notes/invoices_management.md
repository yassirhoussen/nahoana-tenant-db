Invoices are created from an order (`POST /api/invoices/create`) and carry a snapshot of its lines, totals, payments and a computed `balance_due` (read-only). Statuses: `Draft`, `Pending`, `Sent`, `Paid`, `Overdue`, `Cancelled`, `Refunded`, `Credited` (an old `Issued` value still reads).

- `POST /api/invoices/<id>/resync` re-derives the invoice's lines and money from the order's current items; allowed only while the order is `Draft` and no payment exists (`409` otherwise). It never touches the status.
- `POST /api/invoices/<id>/reconcile-status` repairs an invoice whose `status` and `payment_stage` drifted from its own payments (for example after a partial failure): it recomputes each payment's stage oldest to newest, sets the invoice `Paid` only when the recomputed balance is `<= 0` and the status is not already terminal, and advances the order only forward to `Payment Received` when that just made the invoice `Paid`. It never moves an order backwards. Returns `changed: false` with no writes when nothing was out of step; safe to call repeatedly.
- With the `partial_payment` feature on, an invoice read carries a `payment_schedule` (instalments, the next amount due, the minimum deposit, and, with `payment_due_dates`, due dates and overdue amounts); `null` when off or when the order does not allow partial payment.
- Storefront reads need the order credential of the invoice's order.

**Search.** `GET /api/invoices/list?q=` matches the invoice number, the client's name, the order's number and the order id (case-insensitive, partial).
