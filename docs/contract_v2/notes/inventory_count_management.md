A **count** is a physical check of the shelf. It records **who** counted (`counted_by`: the staff user id, or `api-key`), **when the counting was done** (`counted_at`, which may be earlier than the entry and never in the future), and per option the figure the system held at that moment (`expected`) against the quantity found (`counted`); `variance = counted - expected`. Counting changes no stock. Every non-zero variance is a **discrepancy** that stays `open` until a signed-in staff user (`MANAGER`+, never an API key: the record says who decided) signs it off with a `decision` and a required `note`; the count is `closed` when none is open. The sign-off writes the stock movement for the **variance** (not "set to the counted figure", so sales made between counting and sign-off are kept) in one transaction with the count's line and its audit event. With `settings.inventory.count_signoff_by_other` the signer must differ from `counted_by` (`403`).

| Decision | Allowed when | Movement written |
|---|---|---|
| `write_off`, `lost`, `damaged`, `expired`, `theft` | short (variance below 0) | the same-named movement (out) |
| `found` | over | `adjustment` (in) |
| `unrecorded_restock` | over | `restock` (in) |
| `count_error` | short or over | none: the count was wrong and the system's figure stands |

A decision of the wrong direction is `400`; signing an already-signed line is `409`; a line with no variance needs no decision. A count has 1 to 500 lines, each option once, and every option must track stock (`422` otherwise). The audit log records `stock_count_recorded` and `stock_count_resolved`.
