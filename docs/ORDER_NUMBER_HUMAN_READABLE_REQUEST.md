# Backend request: Human-readable, collision-resistant order numbers

**Requested by:** romy.lai@sweetvanilla.ca
**Requested:** 2026-08-27
**Status:** Implemented (2026-08-27) — `BaseModel.generate_unique_number()` in
`src/models/base_model.py`, `generate_human_number()` in `src/utils/utils.py`, wired into
`Order.__init__` via the `OrderNumberIndex` GSI.
**Companion doc:** [`INVOICE_NUMBER_HUMAN_READABLE_REQUEST.md`](INVOICE_NUMBER_HUMAN_READABLE_REQUEST.md) — same
mechanism, applied to `Invoice.invoice_number`. Both should land in the same change since they
share the generator function described below.

## Why

`Order.order_number` is currently produced by `generate_number()` in `src/utils/utils.py`:

```python
def generate_number():
    now = datetime.now()
    # YYMDHHMMSS (Year, Month, Day, Hour, Minute, Second)
    time_part = now.strftime("%y%m%d%H%M%S")
    random_part = f"{random.randint(0, 9999):04d}"
    return time_part + random_part
```

This produces a 16-digit string (e.g. `2608271432054821`) with no separators. It is:
- **Not human-readable** — a customer reading it aloud over the phone, or typing it into a
  "track my order" search box, is dealing with 16 undifferentiated digits.
- **Not tenant-identifiable** — if this codebase is ever reused for a second storefront/tenant,
  nothing in the number itself distinguishes which store it came from.
- Already effectively collision-resistant (timestamp-to-the-second + 4 random digits), but that
  resistance is a side effect of packing in a full timestamp, not a deliberate design.

## Requested format

```
{TENANT_PREFIX}-{YYMMDD}-{RANDOM}
```

Example: `SV-260827-48213`

| Segment | Length | Source | Notes |
|---|---|---|---|
| `TENANT_PREFIX` | 2–3 chars | New env var (see below) | Identifies the tenant/store. Alphanumeric, uppercased. |
| `YYMMDD` | 6 digits | Order creation date | Not a full timestamp — day-level granularity only. Deliberately chosen over `YYYY` alone so the collision domain is scoped to a single day per tenant rather than a whole year, without adding hours/minutes/seconds back into a human-facing number. |
| `RANDOM` | 5–6 digits | `secrets.randbelow()` | Zero-padded. 5 digits = 100,000 combinations/day; 6 digits = 1,000,000/day. See "Which random width" below. |

Separators (`-`) are part of the stored value, not a display-only formatting layer — matches how
`order_number` is already surfaced verbatim in emails, invoices, and the admin console today (no
reformatting step exists in `sw-admin-console` or `sw-shop-front-lambda` to add later).

## Config — `TENANT_PREFIX` env var

Add `ORDER_NUMBER_TENANT_PREFIX` to `src/config/config.py`'s config dict, following the existing
pattern (env var with a default):

```python
"ORDER_NUMBER_TENANT_PREFIX": os.getenv("ORDER_NUMBER_TENANT_PREFIX", "SV"),
```

Shared with the invoice-number generator (see companion doc) — one tenant, one prefix, used for
both. Do not reuse `TABLE_PREFIX` for this — `TABLE_PREFIX` is a DynamoDB-table-isolation
mechanism for the test Lambda (see CLAUDE.md's `TABLE_PREFIX` row) and is orthogonal to the
customer-facing tenant identity; conflating them would leak `test_` into customer-visible order
numbers the moment `TABLE_PREFIX=test_` is set.

## Generation algorithm

New function in `src/utils/utils.py`, replacing the numeric part of `generate_number()` (keep
`generate_number()` itself for any other caller, or rename — see "Migration" below):

```python
import secrets

def generate_human_number(tenant_prefix: str, random_digits: int = 5) -> str:
    date_part = datetime.now().strftime("%y%m%d")
    random_part = str(secrets.randbelow(10 ** random_digits)).zfill(random_digits)
    return f"{tenant_prefix}-{date_part}-{random_part}"
```

`secrets.randbelow` over `random.randint` — no cryptographic requirement here, but it's already
the stdlib's recommended non-predictable-integer primitive and avoids reseeding pitfalls under
Lambda's frozen-execution-context reuse between invocations (a `random`-module seed persisted
across warm starts is a known source of reduced entropy in long-lived Lambda containers).

## Collision handling

This format is **not** a monotonic counter — it's still random, just with a much smaller
per-tenant-per-day namespace (100K–1M) than today's implicit one (10K per tenant-per-second, but
spread across an entire century of possible timestamps). Collision probability per order is low
but non-zero, and **must be checked**, not assumed away:

1. `Order.key_schema` already has an `OrderNumberIndex` GSI on `order_number` (see
   `src/models/order.py`) — reuse it.
2. In `OrderDAO` (or wherever `Order.generate_number()` is currently called — check
   `src/models/order.py:161-163`), replace the direct assignment with a bounded retry loop:
   query `OrderNumberIndex` for the candidate number; if it exists, generate a new one; cap at a
   small number of attempts (e.g. 5) then raise a clear internal error rather than looping
   forever. Five attempts against a namespace of 100,000+ values makes an actual exhaustion
   scenario indistinguishable from a bug elsewhere (e.g. the GSI query silently failing) — treat
   hitting the cap as a bug to investigate, not a routine retry outcome.
3. This retry logic belongs in one place — a small helper (e.g. `generate_unique_order_number()`
   in `order.py` or a shared DAO method) — not duplicated at every call site that creates an
   `Order`.

## Which random width — 5 vs 6 digits

Open question for whoever implements this: 5 digits (`SV-260827-48213`, 15 chars total) reads
slightly better; 6 digits (`SV-260827-482137`, 16 chars) matches today's total length and gives a
10x larger daily namespace, making the retry-loop path even rarer in practice. Given this store's
actual order volume (nowhere near 100,000/day), 5 digits is almost certainly sufficient — but
confirm expected peak daily order volume before deciding, since this number is hard to widen
retroactively once customers are quoting numbers in the old format.

## Migration — existing orders keep their old numbers

**Do not backfill existing `order_number` values.** Unlike `sort_order` (an internal-only field
safely backfillable per `docs/CATEGORY_ITEM_SORT_ORDER_REQUEST.md`), `order_number` is
customer-facing and may already be quoted in past emails, printed receipts, or support
conversations — rewriting it after the fact would break those references. New format applies only
to orders created after this change ships. No dual-read logic is needed since `order_number` is
looked up by exact match via the GSI regardless of format.

## Acceptance criteria

- [x] `ORDER_NUMBER_TENANT_PREFIX` config key added, documented in CLAUDE.md's Configuration table.
- [x] New order numbers follow `{PREFIX}-{YYMMDD}-{RANDOM}`, verified via a created order's
      `order_number` field in the API response.
- [x] Collision retry loop in place and covered by a test/mock scenario that forces a collision
      (e.g. seed the `OrderNumberIndex` with a known number, generate with a mocked
      `secrets.randbelow` returning that same value once, confirm a second distinct number is
      produced) — mock-based, no live DynamoDB needed (no local Docker/DynamoDB available in this
      environment).
- [x] Existing orders' `order_number` values are untouched.
- [ ] `API_CONTRACT.md` updated if the field's format/length is documented there, synced to
      `sw-admin-console` and `sw-shop-front-lambda` per CLAUDE.md's API Contract Sync rule.
- [x] CLAUDE.md updated with the new format and config key per the Documentation Sync Rule.
