# Pay links and notifications

Handler pass, 2026-12-14. Tests: `tests/test_pay_link_notification_handlers.py`. Postman:
`postman/nahoana-tenant-db.pay-link.collection.json`, `postman/nahoana-tenant-db.notifications.collection.json`.

## Pay links (`src/handlers/flow/pay_link_management.py`, `src/business_logic/sales/pay_link_logic.py`)

Service endpoints: `GET /<invoice_id>/token?exp=` (MANAGER or the tenant admin key; never the storefront key),
`GET /<invoice_id>` and `POST /<invoice_id>/payments` (storefront key + `X-Pay-Link-Token`, no staff role).

- A body field the API does not know is `400 VALIDATION_FAILED`; `payment_method`, `order_id`, `invoice_id` are
  tolerated and ignored (the link decides them). `payment_source` must be `Helcim` or `Square`.
- Single use is still the atomic `PayLinkConsumption` reservation; the token is HMAC-signed with the tenant's key.

## Notifications (`src/handlers/crud/notification_management.py`, `src/business_logic/customer/notification_logic.py`)

`NotificationHandler(BaseHandler)` over `Inquiry`, served under `/inquiries`: `GET /inquiries` and `/inquiries/<id>`
are aliases of `/inquiries/list` and `/inquiries/id/<id>`; lookups `/inquiries/status/<s>`, `/inquiries/email/<e>`.

- `POST /inquiry` (storefront) refuses unknown fields and over-long values (it used to cut them silently).
- `PATCH /inquiries/<id>/status` also answers PUT and POST; an unknown status is `400` with `errors[]`.
- `POST /order-confirmation` keeps its order-token check; `send_order_confirmation` and
  `send_order_update_notification` are re-exported for the order handlers.
- The list takes `?status`, `?email`, `?q`, `?sort` and refuses other parameters; records no longer carry `tenant_id`.
