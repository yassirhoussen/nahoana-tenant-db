# Order Confirmation / Update Email — Config Flags & New Update Notification

## Request

1. Add a way to globally disable the order confirmation email via an env
   variable (useful for test/staging environments so real customer emails
   don't go out during testing, without touching the existing per-request
   `suppress_confirmation` payload flag).
2. Add a new notification: send the customer an email, with a link to view
   the order, every time a **Draft** order is updated — also gated behind
   its own env-controlled flag, since this is new behavior with no prior
   default to preserve.

## Gap found

- `send_order_confirmation()` (`src/handlers/notification_management.py`)
  had no global on/off switch — the only way to stop it was the per-request
  `suppress_confirmation` field on `POST /api/preorders/create`, which
  doesn't help a test/staging environment that wants emails off by default
  regardless of what any given caller sends.
- None of the three order-update endpoints —
  `PUT /api/orders/update/<order_id>`,
  `PUT /api/orders/update/<order_id>/items`,
  `PUT /api/orders/update/<order_id>/tip` — sent any notification at all.
  A customer (or staff, on their behalf) could change items, delivery
  details, discount, or tip on a Draft order with zero customer-facing
  signal that anything changed.

## Change made

### 1. `SEND_ORDER_CONFIRMATION_EMAIL` (default `true`)

Checked at the top of `send_order_confirmation()` — the single function
already shared by `POST /api/notifications/order-confirmation` and preorder
creation's fire-and-forget send, so one gate covers both call sites. When
disabled, both return
`{"success": False, "skipped": True, "reason": "disabled via SEND_ORDER_CONFIRMATION_EMAIL"}`
instead of attempting a send. The manual REST endpoint was updated to turn
that `skipped` shape into a clean `200` response instead of raising a
`KeyError` on the now-absent `error` key.

### 2. `SEND_ORDER_UPDATE_EMAIL` (default `false`) + new notification

New function `send_order_update_notification(order)`
(`notification_management.py`), called fire-and-forget (wrapped in
`try/except`, logged, never fails the request) from all three order-update
handlers immediately after each one's `OrderDAO.save(order)`:

- Takes the already-loaded, already-saved `Order` object directly — no
  re-fetch, since every caller already has it in hand post-save.
- Loads the client via `ClientDAO.get({"client_id": order.client_id})`.
- Builds the "View my order" link using a **freshly minted derived
  order-view link token** (`mint_order_link_token()`, `read` scope, TTL =
  `ORDER_UPDATE_LINK_TTL_SECONDS`, default 7 days, capped at
  `MAX_ORDER_LINK_TTL_SECONDS`) — **not** the real `access_token`, which
  only ever exists in memory during the original order-creation request and
  can't be recovered later (same constraint documented in CLAUDE.md →
  "Order Access Control"). If `ORDER_LINK_TOKEN_SECRET` isn't configured,
  the email still sends, just without a link (logged as a warning) — a
  background notification shouldn't fail a foreground order-update request
  over a missing secret.
- Renders via the new template (below) and sends through the existing
  `EmailService`.

**New template**: `src/email_template/order_updated.py` —
`generate_order_update_email(data)`. Directly derived from
`order_confirmation.py` — same data contract (`{order, client, summary,
order_url}`), same layout, items table, totals, and bilingual
"not an invoice" banner — with "update" wording (subject line, header,
greeting copy) instead of "confirmation" so the two are visually
distinguishable in an inbox.

### Consequence worth flagging

The order-view link token design is **single-live**: minting a new one
supersedes any previously issued link for that order, regardless of its
scope (documented in CLAUDE.md → "Order Access Control" — the same
tradeoff already accepted for a staff-triggered invoice resend). Because
`send_order_update_notification` mints a new token on *every* update call,
back-to-back edits (e.g. a tip tweak right after an item change) each
invalidate the previous email's link. Acceptable for now since it matches
existing precedent elsewhere in this codebase; worth revisiting (e.g. only
re-mint if no live, unexpired token already exists) if it turns out to be
disruptive in practice.

## Acceptance criteria

- Setting `SEND_ORDER_CONFIRMATION_EMAIL=false` stops both the manual
  resend endpoint and preorder's automatic confirmation email, with a clean
  (non-error) response from the manual endpoint.
- With `SEND_ORDER_UPDATE_EMAIL=true`, updating a Draft order's items,
  delivery details, discount, or tip sends the customer an email with a
  current order summary and a working "View my order" link.
- With `SEND_ORDER_UPDATE_EMAIL` unset/`false` (the default), no update
  email is sent and no behavior otherwise changes.
- A missing `ORDER_LINK_TOKEN_SECRET` degrades to a linkless update email
  rather than failing the order-update request.
