# Admin Console: Tenant Branding Customization (Request)

Raised 2026-12-18 by the shared admin console (`nahoana-tenant-admin`). Contract reviewed: `API_CONTRACT_V2.md` V2-0.0.6. Related: [ADMIN_CONSOLE_TENANT_SETTINGS_REQUEST.md](ADMIN_CONSOLE_TENANT_SETTINGS_REQUEST.md) (section 3.1 asked for the branding fields that now exist), [Phase 2](multi-tenancy/PHASE_02_SETTINGS_AND_BRANDING.md) (branding model, decisions 2.3 and 2.8). Console side: `nahoana-tenant-admin/docs/multi-tenants/PHASE_07_TENANT_CUSTOMIZATION.md`.

## Request

Let a tenant's **ADMIN** change the look of their own admin console (colours, logo, login image, fonts, a few layout defaults) from the console itself, without a Nahoana operator and without a deploy.

Today a tenant cannot do this, for two reasons found in the code:

1. **No HTTP route writes tenant settings.** `GET /api/tenants/current` and `GET /api/tenants/public/<slug>` only read. Settings are changed by operator scripts (`scripts/tenant_settings.py`, `scripts/provision_tenant.py`). The platform routes in `handlers/platform/platform_tenants.py` have no settings write either.
2. **`BrandingSettings` (`src/models/tenant/tenant_settings.py`) is too small for a themable console.** It has `logo_url`, `login_hero_url`, `tagline`, `primary_color`, `light_color`, `background_color`. Three colours cannot express a console theme (for example Sweet Vanilla's own palette uses five brand colours plus a dark sidebar), and there is no favicon, dark-logo, font or layout setting.

This document asks for five things, in priority order. Items 1 to 3 unblock the feature; 4 and 5 can follow.

## 1. Document what already exists (contract only, no code)

`BrandingSettings` already carries `logo_url`, `login_hero_url` and `tagline`, but `API_CONTRACT_V2.md` shows only the three colours (the examples omit fields that are `None`, since `to_dict` drops them). Please document all six in the `tenants/current` and `tenants/public/<slug>` record tables with type and limits. The console will rely on them.

## 2. Extend `BrandingSettings`

All new fields optional, `None` by default, same validators as today (`check.color`, `check.url`). The console derives anything unset, so existing tenants change nothing.

| Field | Type | Used for |
|---|---|---|
| `accent_color` | colour | secondary actions, highlights, chart accent |
| `surface_color` | colour | cards, panels, tables |
| `ink_color` | colour | main text |
| `sidebar_color` | colour | navigation background |
| `sidebar_ink_color` | colour | navigation text and icons |
| `logo_dark_url` | url | logo for dark backgrounds (sidebar) |
| `favicon_url` | url | browser tab icon |
| `welcome_image_url` | url | optional dashboard welcome banner |
| `font` | enum | one of an agreed short list (proposal: `system`, `inter`, plus 3 to 4 vetted families; the console owns the CSS for each, the tenant never supplies a font name or URL) |
| `preset` | short string (id, max 40, `[a-z0-9-]`) | informational: which curated palette the tenant started from |

**Emails stay as they are.** The shared email templates keep using the existing six fields only (decision 2.3). The new fields are for the console. State this in the contract so nobody assumes emails change.

Keep `primary_color`, `light_color`, `background_color` exactly as today. The console maps them to its tokens (`primary`, a tint, `background`), so no data migration is needed.

All branding, new fields included, is returned by `tenants/public/<slug>` as today (`_public_block` already returns `branding.to_dict()`). The console needs the colours, logo and login image **before** login to brand the sign-in page. Please confirm that exposing these values pre-login is acceptable (they are colours and URLs only).

## 3. A write route for a tenant's own branding

`PUT /api/tenants/current/branding`

| Property | Proposal |
|---|---|
| Who | staff session with role >= `ADMIN`; tenant admin key allowed (scripts); never the storefront key, never a platform key |
| Body | any subset of the branding fields above. `null` clears a field (returns it to the console default). Unknown fields: `400 VALIDATION_FAILED` with `data.errors[]`, like every other declared body |
| Validation | the existing field rules, plus the URL rules in item 4. Colours must be `#rrggbb`. Optionally also reject a pair that cannot reach a minimum contrast (the console checks this too; server check is the backstop). Ask for a decision, see Q3 |
| Concurrency | `If-Match` required (`428 IF_MATCH_REQUIRED` without it, `412 VERSION_CONFLICT` with `data.current_etag` on mismatch). The ETag is derived from `config_version` |
| Effects | writes the settings, increments `config_version`, so `X-Tenant-Config-Version` changes on the next response and every console container refetches |
| Audit | event `tenant_branding_changed` with actor, the changed field names and old and new values. These are colours and URLs, no secrets. Add to the audit catalogue in `PHASE_04B_AUDIT_LOG.md` |
| State | `403 TENANT_READ_ONLY` while suspended or offboarding, like any write |
| Flag | feature `branding_customization`, default **on**. Off: `403 FEATURE_DISABLED`. Lets Nahoana withdraw self-service from one tenant |
| Limits | at most 30 writes per hour per tenant (`429 RATE_LIMITED`) so a stuck client cannot spam audit and `config_version` |
| Answer | `200` with the new `branding` block, `ETag`, same envelope as other routes |
| Route table | `route_roles.py`: `PUT /api/tenants/current/branding` -> ADMIN. The contract builder and `test_api_contract_v2.py` then pick it up |

Also: please confirm that `GET /api/tenants/current` answers an `ETag` (section 7 says single-record answers carry one), because the console reads before it writes.

## 4. Where images live and which URLs are accepted

`logo_url` and the other `*_url` fields end up in **customer emails** (`logo_url` already does) and in the console. If a tenant can set an arbitrary URL, a logo becomes a tracking pixel, a phishing image or a mixed-content failure. So for the new write route, accept only URLs that match the platform's asset allow-list.

Proposal:
- New deployment setting `BRANDING_ASSET_ORIGINS` (one or more `https` origins, for example the asset CloudFront domain).
- Accepted: `https`, host in that list, path beginning `/tenants/<tenant_id>/branding/`, no query string, no credentials, allowed extension (`png`, `jpg`, `jpeg`, `webp`, `ico`), maximum length 500. A tenant therefore cannot point at another tenant's folder or an outside host.
- The operator scripts keep their current behaviour (they already accept any `https` URL), so existing values such as Sweet Vanilla's logo keep working. Apply the allow-list to the new route only, and say so in the contract.

**Who stores the files?** Two options; the console prefers (b):
- (a) The DB receives the upload, validates and stores it, and returns the URL.
- (b) The console re-encodes the image (`sharp`, strips metadata, no SVG) and stores it in its own bucket under `tenants/<tenant_id>/branding/`. The DB only validates the URL against item 4's rule.

Offboarding: please include `tenants/<tenant_id>/branding/` in whatever the offboarding export and deletion cover, or tell us it is ours to delete.

## 5. Optional: console layout defaults and board display

Not needed to ship branding; raised now so the schema is designed once. A `settings.console` block (typed, same pattern as `branding`) holding presentation defaults the console currently reads from env:

| Field | Default | Meaning |
|---|---|---|
| `density` | `comfortable` | `comfortable` or `compact` |
| `sidebar_collapsed` | `false` | |
| `welcome_banner` | `false` | show `welcome_image_url` on the dashboard |
| `landing_page` | `dashboard` | one of a short list |
| board and prep sheet display options | as in `ADMIN_CONSOLE_TENANT_SETTINGS_REQUEST.md` section 3 (`board.*`, `prep_sheet.*`) | already requested there; confirm where they landed |

The same write route, or a sibling `PUT /api/tenants/current/console`, can carry it. Decide with item 3.

## Questions for the DB team

1. **Q1 Default look.** `BrandingSettings` defaults are Sweet Vanilla's palette (decision 2.8). A new tenant that never sets branding therefore gets Sweet Vanilla's orange in the console. Can the defaults for tenants created from now on be a neutral Nahoana palette, or can a read flag (`branding_customized: bool`) tell the console "these are defaults, apply the console's own theme"? Existing tenants unchanged.
2. **Q2 Asset ownership.** (a) or (b) in item 4?
3. **Q3 Contrast check on the server.** Should the DB reject a colour pair below WCAG AA (4.5:1 for text pairs), or leave it to the console? The console will enforce it regardless.
4. **Q4 History.** Keep the last N branding versions so ADMIN or support can revert, or is the audit log (old and new values) enough?
5. **Q5 Operator view.** Should `platform` tenant read (`GET /api/platform/tenants/<id>`) show the branding block, so support can see what a tenant set?
6. **Q6 Store name.** The console shows the tenant name from `store.name`, which is also not tenant-writable today. Do you want a sibling write for `store` (name, phone, email, website), or does that stay operator-only?
7. **Q7 Timing.** The console builds against a stub from Phase 6 and needs item 3 at the start of its Phase 7. When can items 1 to 4 be available on the test function?

## Acceptance criteria

- Tenant A's ADMIN writes branding; `GET /api/tenants/current` for A shows it and `config_version` increased; tenant B is unchanged and cannot read or write A's branding.
- A user below ADMIN, the storefront key and a platform key each get `403`; a suspended tenant gets `403 TENANT_READ_ONLY`; flag off gives `403 FEATURE_DISABLED`.
- Invalid colour, unknown field, unknown `font`, a URL on a foreign host, another tenant's path, a query string, an SVG or a URL over 500 characters each give `400 VALIDATION_FAILED` with `data.errors[]` naming the field.
- Missing `If-Match` gives `428`; stale `If-Match` gives `412` with `data.current_etag`.
- Each successful write appears in the audit log as `tenant_branding_changed` with old and new values.
- `tenants/public/<slug>` returns the branding for a valid slug and the same `404` as today for an unknown or suspended one.
- Existing tenants with no new fields behave exactly as before, and the six existing fields serialise unchanged.
- The contract (`build_contract.py`, V2 version bumped) lists the new fields and the route, and `test_api_contract_v2.py` passes.

## What the console will do on its side

- Validate every value before sending, using the same rules (hex, enum, URL pattern), and re-validate what it reads before putting any of it in CSS.
- Generate all CSS from a fixed token map. It never interpolates a tenant string into a stylesheet.
- Send `If-Match` on every write and handle `412`, `428`, `400` field errors, `403` variants and `429`.
- Refetch tenant config when `X-Tenant-Config-Version` changes.
- Re-encode images itself under item 4(b), and keep tenant ids out of anything the browser can choose.
