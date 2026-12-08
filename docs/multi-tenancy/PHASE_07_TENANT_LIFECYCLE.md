# Phase 7: Tenant lifecycle

| | |
|---|---|
| Status | **Not started** |
| Scope | [Roadmap, Phase 7](../MULTI_TENANCY_ROADMAP.md#phase-7-tenant-lifecycle) |
| Previous / next | [Phase 6](PHASE_06_OBSERVABILITY_AND_LIMITS.md) / [Phase 8](PHASE_08_USAGE_METERING.md) |

## Questions and answers

| # | Date | Question | Answer (owner) |
|---|---|---|---|
| 7.1 | 2026-12-07 | Is tenant lifecycle (suspend, offboard, export, delete) in the roadmap? | **Yes.** |

## Open questions

Answer these before or during the phase, then move each one into the table above with its date.

| # | Question |
|---|---|
| 7.Q1 | Retention period between offboarding and deleting a tenant's records (its `tenant_id` partition in every shared table)? |
| 7.Q2 | Export format and destination (an S3 bucket in this account? encryption? who can download?) |
| 7.Q3 | Key rotation overlap window (how long old and new keys both work)? Until the platform API exists, rotation is manual with `scripts/tenant_keys.py` (Phase 3 record 3.D7): the overlap lasts until the old key is revoked by hand. |
| 7.Q4 | Who may call the platform API: one platform key, or named platform operators? |

## Prerequisites

- Phase 3.

## Decisions made while building

None yet.

## Resolution

Not started.

## Verification

Not started. Exit criteria: see the roadmap.
