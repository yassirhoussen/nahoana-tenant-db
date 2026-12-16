# Phase 6: Observability and noisy-neighbour limits

| | |
|---|---|
| Status | **Built, tested offline and live on the test function 2026-12-14** (alarms and dashboards not applied; the defaults below await the owner; not deployed to prod) |
| Scope | [Roadmap, Phase 6](../MULTI_TENANCY_ROADMAP.md#phase-6-observability-and-noisy-neighbour-limits) |
| Previous / next | [Phase 5](PHASE_05_LOCALIZATION.md) / [Phase 7](PHASE_07_TENANT_LIFECYCLE.md) |

## Questions and answers

| # | Date | Question | Answer (owner) |
|---|---|---|---|
| 6.1 | 2026-12-07 | Are observability and noisy-neighbour limits in the roadmap? | **Yes.** |

## Open questions

Built on assumed defaults, so nothing waited on an answer. Confirm or change each, then move it into the table above with its date.

| # | Question | Assumed in the build |
|---|---|---|
| 6.Q1 | Default rate limits per tenant and scope (requests per minute), and the per-tenant email cap per day? | 600/min admin key and staff sessions, 300/min storefront key, 500 emails/day. Env: `LIMIT_ADMIN_REQUESTS_PER_MINUTE`, `LIMIT_ECOM_REQUESTS_PER_MINUTE`, `LIMIT_EMAILS_PER_DAY`; per tenant: `limits` settings. |
| 6.Q2 | Who receives alarms (email, Slack, other), and for which conditions besides `TenantMismatchError`? | An SNS topic you subscribe people to (`AlarmTopicArn`). Alarms: `TenantMismatch` (any, critical), 5xx rate over 5% for 5 minutes, 5 or more failed emails in 15 minutes, `RateLimited` over 50 in 5 minutes for 15 minutes. |
| 6.Q3 | Log retention period in CloudWatch? | Not set by this repo (the log group keeps its current retention). Suggest 90 days, since the audit log keeps the business history for 400. |
| 6.Q4 | Reserved concurrency for the prod function (the test function has 2)? | Not set by this repo (infrastructure). Already tracked in TODO.md as a pre-deploy step. |

## Prerequisites

- Phases 1 and 3.

## Decisions made while building

| # | Decision | Why |
|---|---|---|
| 6.D1 | Request limits reuse the `AuthAttempts` fixed-window counter (one atomic increment per request, rows expire by TTL). Buckets are per tenant and key scope: admin key and staff sessions share one, the storefront key has its own. | No new table; one conditional write per request, as the roadmap says. A noisy storefront can't lock staff out. |
| 6.D2 | The limiter fails open: if the counter can't be read, the request goes through and `[rate_limit_unavailable]` is logged. | A broken limiter must not take every tenant down. |
| 6.D3 | Limits can be overridden per tenant (`limits` settings); `0` means unlimited. | A big tenant needs more headroom than the platform default. |
| 6.D4 | The daily email cap counts customer and internal emails. Staff sign-in emails (set-password, OTP, reset code, password changed) are exempt (`capped=False`). | A cap must never lock staff out. A capped email is not sent and logged `[email_capped]`; the order or payment it belonged to still succeeds. |
| 6.D5 | Metrics are Embedded Metric Format lines on stdout (no API calls, no IAM), with the dimension sets `TenantId` and none (all tenants). | Zero added latency; platform alarms and per-tenant dashboards read the same metrics. |
| 6.D6 | Creating a `TenantMismatchError` logs critical and emits `TenantMismatch`, wherever it is later caught. | "Any occurrence is critical": a code path that swallows the exception can't hide it. |
| 6.D7 | `X-Request-Id` is echoed on every answer; a caller's own id is accepted when it is 8-64 safe characters. | Lets the console or storefront quote one id for a request across systems. |
| 6.D8 | The log formatter masks tenant keys, bearer tokens and `X-API-KEY` / `X-Order-Token` / `X-Pay-Link-Token` values in every message and traceback. | "Never log keys, tokens or secrets", even if a caller logs one by mistake. |
| 6.D10 | Two more per-tenant daily limits in `limits`, defaults stored like the others: `staff_emails_per_day` (100; staff sign-in emails, counted apart so a flood of codes cannot use up the customer allowance, and the customer cap cannot lock staff out) and `geocodes_per_day` (2000; Nominatim is 1 request/second for the whole platform, and a tenant past its lookups gets the default delivery fee, the same fallback as a failed lookup; metric `GeocodesCapped`). Link lifetimes were already per tenant (`links`). | The owner asked what other limits are needed; these two protect shared capacity. |
| 6.D9 | A tenant's limits are **stored in its settings** (`limits`), not only read from the platform config: `provision_tenant.py` (and so `provision_all.py`) writes the platform defaults into every new tenant (a value in the tenant's settings file wins), and `scripts/tenant_settings.py --tenant <id> fill-defaults` does the same for a tenant created earlier (it never changes a value already set). Run on alpha and beta in the test environment 2026-12-14. A field still unset is read with the platform default, so an older tenant keeps working. | The owner wants each tenant's limits visible and editable in its own settings (`tenant_settings.py show`), not hidden in the Lambda's environment. The environment variables are now only the defaults given to new tenants. |

## Resolution

Built 2026-12-14:
- `src/services/structured_logging.py` (JSON lines, tenant filter, masking), `src/services/metrics.py` (EMF), `src/services/rate_limit.py`, `src/services/tenant_alert.py`.
- `quart_app.py`: `begin_request`, `enforce_rate_limit` and `record_request_metrics` hooks; JSON logging installed at start-up.
- `LimitSettings` (`limits` section) and `config["LIMITS"]`; `EmailService.send_email(capped=...)`; `OrdersCreated` and `PaymentsCreated` metrics.
- `deploy/cloudwatch/alarms.yaml`.
- `API_CONTRACT.md` 7.23.

Left:
- Applying the alarm stack (needs an SNS topic and permissions), a CloudWatch dashboard per tenant, log retention and reserved concurrency (infrastructure).
- Dashboards, alarms, log retention, reserved concurrency (see above).

## Verification

`tests/test_observability.py` (offline, moto): settings validation and defaults; JSON log lines carry tenant, scope and request id and mask a key, a bearer token and an `X-API-KEY` value; metric lines have the EMF shape and the right tenant; busy tenant (limit 3/min) gets 200, 200, 200, 429, 429 with `Retry-After` while another tenant is untouched, the storefront bucket is separate, a `0` limit is unlimited, health checks aren't counted, `RateLimited` is emitted for the busy tenant only; request ids echoed, replaced when malformed, present on a `401`; the email cap stops the third email for one tenant only, sign-in emails still pass, `EmailsCapped` is emitted for that tenant; a planted record of another tenant raises `TenantMismatchError`, logs critical and emits `TenantMismatch` for the reading tenant; the alarm template names the metrics.

Live, on `test-nahoana-tenant-db` (2026-12-14, `tests/live_limits_check.py --check-metrics`; reads the cached category list, about 96 counter writes, alpha's limit set to 20/min and restored afterwards): alpha got 17 successes after 3 warm-up requests (exactly its 20) and 42 limiter refusals (`429`, `Retry-After`, `RATE_LIMITED`, `X-Request-Id`); beta was never refused by the limiter; beta's latency went from p50 142 / p95 164 ms idle to p50 138 / p95 237 ms during the flood; CloudWatch showed `RateLimited` 50 for alpha and 0 for beta. **Finding:** the test function's reserved concurrency of 2 is shared, so Lambda itself throttled 1 alpha request and 2 beta requests (plain `429`s with no `X-Request-Id`, never seen by the app). The per-tenant limiter does not isolate that: a flood can still use up shared Lambda slots, so prod needs enough reserved concurrency (6.Q4) and the limits must stay low enough that one tenant can't hold them all.
