# Phase 2: Tenant settings and branding

| | |
|---|---|
| Status | **Not started** |
| Scope | [Roadmap, Phase 2](../MULTI_TENANCY_ROADMAP.md#phase-2-tenant-settings-and-branding) |
| Previous / next | [Phase 1](PHASE_01_TENANT_FOUNDATION.md) / [Phase 3](PHASE_03_PROVISIONING_AND_TEST_ENV.md) |

## Questions and answers

None yet.

## Open questions

Answer these before or during the phase, then move each one into the table above with its date.

| # | Question |
|---|---|
| 2.Q1 | What goes in a tenant's `settings` at minimum, and how is it validated (schema, required keys, defaults)? |
| 2.Q2 | Each tenant's email sender must be a verified SES identity. Who verifies the domain (us or the tenant), and is a shared platform sender acceptable for tenants without their own domain? |
| 2.Q3 | Branding in emails: logo URL, colours and footer only, or per-tenant templates? |
| 2.Q4 | Geocoding (Nominatim) User-Agent: one platform value (e.g. `nahoana-tenant-db/1.0`) or per tenant? |
| 2.Q5 | How are settings edited before the platform API exists (Phase 7): a script, or directly in the `Tenants` row? |

## Prerequisites

- Phase 1 done.

## Decisions made while building

None yet.

## Resolution

Not started.

## Verification

Not started. Exit criteria: see the roadmap.
