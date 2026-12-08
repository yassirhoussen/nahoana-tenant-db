# Phase 0: Seed

| | |
|---|---|
| Status | **Done** 2026-12-07 (committed `9f6ecf7`) |
| Scope | [Roadmap, Phase 0](../MULTI_TENANCY_ROADMAP.md#phase-0-seed-done-2026-12-07) |
| Next | [Phase 1](PHASE_01_TENANT_FOUNDATION.md) |

This phase also holds the project-level decisions made before Phase 1: the
tenancy model, the repo and where it lives.

## Questions and answers

| # | Date | Question | Answer (owner) |
|---|---|---|---|
| 0.1 | 2026-12-07 | Which multi-tenant model should the backend use? (One Lambda per tenant; one shared Lambda with tables per tenant; one shared Lambda with shared tables and a `tenant_id` filter) | **One shared Lambda, tables per tenant.** |
| 0.2 | 2026-12-07 | How many tenants in the next 12 months, and how are they onboarded? | **A handful (2–10), onboarded by us.** No self-serve signup. |
| 0.3 | 2026-12-07 | Change `sw-db-lambda` in place? | **No.** Sweet Vanilla's backend stays untouched; multi-tenancy is built in a new Lambda. |
| 0.4 | 2026-12-07 | New repo forked from `sw-db-lambda`, written from scratch, or the same repo deployed twice? | **New repo forked from `sw-db-lambda`.** |
| 0.5 | 2026-12-07 | Will Sweet Vanilla move onto the new backend? | **Yes, later, once proven.** So the new repo stays compatible with `sw-db-lambda` (see [Phase 10](PHASE_10_SWEET_VANILLA_MIGRATION.md)). |
| 0.6 | 2026-12-07 | What happens to the design doc and `CLAUDE.md` section first written into `sw-db-lambda`? | **Move them to the new repo** and revert them in `sw-db-lambda`. |
| 0.7 | 2026-12-07 | Where does the new repo live? | `nahoana-tenants/`, next to `nahoana-core-front`. The owner created **`nahoana-tenant-db`** on GitHub (empty). |
| 0.8 | 2026-12-07 | How should a tenant 1 call be told apart from tenant 2, and how are records kept apart? | Answered by the design: the API key identifies the tenant; each tenant has its own tables. Written up in [MULTI_TENANCY_REQUEST.md](../MULTI_TENANCY_REQUEST.md). |
| 0.9 | 2026-12-07 | Clean up the inherited `CLAUDE.md` and `TODO.md`? | **Yes.** Resolved history dropped; Sweet Vanilla's consumer names made generic. |

## Resolution

- The repo was cloned from the empty remote and filled from
  `git archive e180593` of `sw-db-lambda` (tracked files only: no `.env`,
  build output or local data). It has fresh history.
- `build_lambda.sh` has no default function name and refuses `sw-db-lambda`
  and `test-sw-db-lambda`.
- Sweet Vanilla defaults were removed from `src/config/config.py`: store
  address, phone, emails, SES sender, store name. The order-number prefix
  defaults to `NH`.
- The internal payment email goes to `STORE_EMAIL`, skipped with a warning
  when that's unset.
- Docs:
  - `CLAUDE.md` gained a "This repository" section
  - `PORTING.md` logs `sw-db-lambda` fixes to port
  - `WORK_STATE.md` holds the resume block
  - `TODO.md` was cleaned
  - the design doc was moved and rewritten for the fork
- `sw-db-lambda` was restored to its prior state, so neither the design doc
  nor the `CLAUDE.md` edit remains there.

## Verification

- The seeded suites `tests/test_payment_integrity.py` and
  `tests/test_preorder_client_identity.py` pass.
- `GET /api/health` returns 200; an unauthenticated call returns 401.
- The `build_lambda.sh` guards were checked with `--build false`.

## Open questions

None.

## Follow-ups

- Email templates still carry Sweet Vanilla branding:
  [Phase 2](PHASE_02_SETTINGS_AND_BRANDING.md).
- `sw-db-lambda` had untracked request docs at fork time, written for
  `nahoana-core-front`, which weren't copied. Decide whether they're requests
  to this backend (`TODO.md`).
