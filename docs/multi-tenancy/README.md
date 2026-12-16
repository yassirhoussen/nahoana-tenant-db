# Multi-tenancy phase records

One file per phase of [MULTI_TENANCY_ROADMAP.md](../MULTI_TENANCY_ROADMAP.md).
The roadmap says **what** each phase covers (scope, exit criteria). Each record
here says **what happened**:
- the questions asked and the owner's answers, with dates
- decisions made while building, and why
- what was done (resolution) and how it was verified
- the questions still open

| Phase | Record | Status | Open questions |
|---|---|---|---|
| 0 | [Seed](PHASE_00_SEED.md) | Done 2026-12-07 | 0 |
| 1 | [Tenant foundation](PHASE_01_TENANT_FOUNDATION.md) | Done 2026-12-07 | 0 |
| 2 | [Settings and branding](PHASE_02_SETTINGS_AND_BRANDING.md) | Done 2026-12-07 (follow-ups open) | 0 |
| 3 | [Provisioning and test environment](PHASE_03_PROVISIONING_AND_TEST_ENV.md) | Done 2026-12-08 (prod role policy before first prod deploy) | 0 |
| 4 | [Staff auth for the shared admin console](PHASE_04_STAFF_AUTH_SHARED_CONSOLE.md) | Built and tested offline 2026-12-09 (not deployed; 4 open questions) | 4 |
| 4B | [Audit log](PHASE_04B_AUDIT_LOG.md) | Built and tested offline, not deployed; events for every write wired in the handler pass (2026-12-14) | 5 |
| 5 | [Localization](PHASE_05_LOCALIZATION.md) | Built and tested offline 2026-12-14 (time zone and distance units left) | 0 |
| 6 | [Observability and limits](PHASE_06_OBSERVABILITY_AND_LIMITS.md) | Built and tested offline 2026-12-14 (alarms and dashboards not deployed; defaults to confirm) | 4 |
| 7 | [Tenant lifecycle](PHASE_07_TENANT_LIFECYCLE.md) ([design: Nahoana as super-admin on every tenant](TENANT_LIFECYCLE_DESIGN.md)) | First part built (platform API, offboarding, caller recording); operator identity awaiting owner decisions | 4 |
| 8 | [Usage metering](PHASE_08_USAGE_METERING.md) | Future release, own repo and Lambda (2026-12-15) | 3 |
| 9 | [First production tenant](PHASE_09_FIRST_PRODUCTION_TENANT.md) | Not started | 4 |
| 10 | [Sweet Vanilla migration](PHASE_10_SWEET_VANILLA_MIGRATION.md) | Not started | 4 |

## How to keep these current

- **When the owner answers a question:** move it from "Open questions" into
  "Questions and answers" in the same turn, with the date and the answer as
  given. Keep its number.
- **When a new question comes up:** add it to the phase it blocks, numbered
  `<phase>.Q<n>`.
- **When a decision is made while building** (a deviation from the roadmap,
  a bug found, a trade-off): add it to "Decisions made while building",
  numbered `<phase>.D<n>`, with the reason.
- **When a phase finishes:** fill in "Resolution" and "Verification", and set
  its status here and in the roadmap.
- AWS identifiers and secrets never go in these files (they're committed);
  they live in git-ignored files such as `.deploy.env`.
