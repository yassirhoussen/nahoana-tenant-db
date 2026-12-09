# Phase 4B: Audit log

| | |
|---|---|
| Status | **Not started** |
| Scope | [Roadmap, Phase 4B](../MULTI_TENANCY_ROADMAP.md#phase-4b-audit-log) |
| Previous / next | [Phase 4](PHASE_04_STAFF_AUTH_SHARED_CONSOLE.md) / [Phase 5](PHASE_05_LOCALIZATION.md) |
| Requested by | `nahoana-tenant-admin/docs/AUDIT_LOG_BACKEND_REQUEST.md` (events, record shape, endpoints, acceptance) |

Numbered 4B so that phases 5-10 keep their numbers.

## Questions and answers

| # | Date | Question | Answer (owner) |
|---|---|---|---|
| 4B.1 | 2026-12-09 | Same transaction as the action, everywhere, or only for sign-in, users and money? | **Same transaction, in a separate table** associated with `tenant_id`, `user_id`, the request and the payload. |
| 4B.2 | 2026-12-09 | Is the audit log part of Phase 4? | **No: its own phase.** |
| 4B.3 | 2026-12-09 | Visibility and requests (`nahoana-tenant-admin`'s Q14) | SUPER_ADMIN (Nahoana) only; a tenant gets its log on request, at most 30 days per request; `nahoana-tenant-db` writes the records itself. |

## Open questions

| # | Question |
|---|---|
| 4B.Q1 | Retention (`nahoana-tenant-admin` suggests at least 13 months; DynamoDB TTL after that?). |
| 4B.Q2 | Volume and cost: record every order-status advance in full? Which payload fields are stored (never secrets)? |
| 4B.Q3 | Unknown-tenant login attempts: a platform-level table read only by platform staff? (Suggested: yes.) |
| 4B.Q4 | Tenant requests for a period: outside the product (email or ticket), or the `POST/GET /api/audit/requests` endpoints? (Suggested: outside.) |
| 4B.Q5 | How the same-transaction write fits the existing atomic payment claim (`transact_put`) and the handlers that save more than one record. |

## Prerequisites

- Phase 4 (sessions, users, request IDs).

## Decisions made while building

None yet.

## Resolution

Not started.

## Verification

Not started. Exit criteria: see the roadmap and `nahoana-tenant-admin`'s request doc.
