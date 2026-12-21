# Admin Console: Tenant Branding (Request)

**Status: items 1 to 3 implemented 2026-12-21 (not deployed).** `TenantBranding` (`src/models/tenant/tenant_branding.py`), `BrandingLogic`, `scripts/tenant_branding.py`, contract `V2-0.0.7`, tests `tests/test_tenant_branding.py`. Differences from this text: the record is **not cached** (a branding write must reach the console the moment `config_version` moves, and it is read once per console load or email); a new tenant gets **no row at creation**, it simply reads as the defaults (`generic`), and `provision_tenant.py` writes a row only when the tenant file carries a `branding` object.

Raised 2026-12-18 by the shared admin console (`nahoana-tenant-admin`). Revised 2026-12-21 after the owner's decisions (see "Decisions"). Contract reviewed: `API_CONTRACT_V2.md` V2-0.0.6. Related: [ADMIN_CONSOLE_TENANT_SETTINGS_REQUEST.md](ADMIN_CONSOLE_TENANT_SETTINGS_REQUEST.md) (section 3.1 asked for the branding fields that now exist), [Phase 2](multi-tenancy/PHASE_02_SETTINGS_AND_BRANDING.md) (branding model, decisions 2.3 and 2.8). Console side: `nahoana-tenant-admin/docs/multi-tenants/PHASE_07_TENANT_CUSTOMIZATION.md`.

## What changed since the first version of this request

The first version asked for a route that lets a tenant's ADMIN rewrite their own branding. The owner decided otherwise:

- **A tenant cannot change its own branding.** Nahoana operators set it. Today that is a script; later it is a route in the tenant management console (platform key). Not now.
- **Branding is its own model, one record per tenant**, not a section inside `Tenant.settings`.
- **Branding is delivered with the rest of the tenant information** (`GET /api/tenants/current`, with name, features, locale and store).
- **There is no migration.** No tenant exists yet, so there is nothing to move and no fallback to the old embedded section.

So the tenant write route, `If-Match`, the feature flag, the hourly write limit and the tenant URL allow-list are **out of scope now** (kept below under "Deferred").

## Request

Give the shared admin console a themable look per tenant (colours, logo, login image, fonts), set by Nahoana and delivered with the tenant's information, without a deploy.

Two gaps found in the code:

1. **`BrandingSettings` is too small for a themable console.** It has `logo_url`, `login_hero_url`, `tagline`, `primary_color`, `light_color`, `background_color`. Three colours cannot express a console theme (Sweet Vanilla's palette uses five brand colours plus a dark sidebar), and there is no favicon, dark-logo or font setting.
2. **No operator tool edits branding on its own.** Branding is changed with `scripts/tenant_settings.py` as one section of the settings.

Three things are asked, in priority order.

## 1. Document what already exists (contract only, no code)

`BrandingSettings` already carries `logo_url`, `login_hero_url` and `tagline`, but `API_CONTRACT_V2.md` shows only the three colours (the examples omit fields that are `None`, since `to_dict` drops them). Document all six in the `tenants/current` and `tenants/public/<slug>` record tables with type and limits. The console will rely on them.

## 2. A branding model of its own

`TenantBranding` replaces the `branding` section of `TenantSettings`. Stored as **one record per tenant**, in DynamoDB (not S3, see D2), with the fields below. All new fields are optional and `None` by default, with the same validators as today (`check.color`, `check.url`). The six existing fields and their defaults are unchanged.

| Field | Type | Used for |
|---|---|---|
| `logo_url`, `login_hero_url`, `tagline`, `primary_color`, `light_color`, `background_color` | as today | unchanged |
| `accent_color` | colour | secondary actions, highlights, chart accent |
| `surface_color` | colour | cards, panels, tables |
| `ink_color` | colour | main text |
| `sidebar_color` | colour | navigation background |
| `sidebar_ink_color` | colour | navigation text and icons |
| `logo_dark_url` | url | logo for dark backgrounds (sidebar) |
| `favicon_url` | url | browser tab icon |
| `welcome_image_url` | url | optional dashboard welcome banner |
| `font` | enum | one of an agreed short list (`system`, `inter`, plus 3 to 4 vetted families; the console owns the CSS for each; nobody supplies a font name or URL) |
| `preset` | short string (id, max 40, `[a-z0-9-]`) | informational: which curated palette the tenant started from |
| `public_mode` | enum | `generic` or `full`: whether the pre-login answer may show this branding (D1). Default `generic` |
| `customized_at` | timestamp, read only | set by the first operator write of any branding value; it backs the `branding_customized` flag (D7) |

**Emails stay as they are.** The shared email templates keep using the existing six fields only (decision 2.3). The new fields are for the console. State this in the contract so nobody assumes emails change.

**Storage and version.**
- A tenant-scoped table (`TenantBranding`) with a fixed key, so there is exactly one row per tenant, listed in `DbSetup.tenant_tables()`; offboarding export and deletion then cover it with no extra code. The public route reads before any tenant context exists, so the DAO needs a read by explicit `tenant_id`; if that is not possible, the fallback is a platform table (like `Tenants`) added to the offboarding lists by hand. Check this first.
- Every branding write bumps the tenant's `config_version` in the same transaction (`TenantDAO.save_with(tenant, *extra_ops)`), so `X-Tenant-Config-Version` changes and the console refetches.
- A tenant with no row reads as the defaults. `provision_tenant.py` and the platform create route write the row at creation with `public_mode: "generic"`.
- Emails read branding through `get_branding()` (`src/config/tenant_settings.py`), which now reads this record through the in-memory cache (`src/services/cache.py`) to avoid one extra read per email.

## 3. Delivered with the tenant information

- `GET /api/tenants/current` returns the full `branding` block (all fields above, `None` ones dropped) and a new read flag **`branding_customized: bool`** (D7: false until an operator writes a branding value). The console shows its own default theme while it is false.
- `GET /api/tenants/public/<slug>` (pre-login, console key alone) follows `public_mode` (D1):

| `public_mode` | `tenants/public/<slug>` answers | Sign-in page |
|---|---|---|
| `generic` | `branding: null` and `public_mode: "generic"` (name, slug, `tenant_id`, `config_version`, `locale` unchanged) | the console shows its own default Nahoana theme and logo; the DB stores and serves no Nahoana branding |
| `full` | the whole `branding` block, plus `public_mode: "full"` | the tenant's own look before login |

- Unknown and suspended slugs still answer the same `404`. After login `GET /api/tenants/current` always returns the full branding, whatever `public_mode` says.
- The contract version is bumped: `tenants/public/<slug>` gains `public_mode` and a nullable `branding`; `tenants/current` gains the new fields and `branding_customized`.

**How branding is set (operators only).** A new `scripts/tenant_branding.py` with `show`, `set --file` and `clear`, using the same validators. A write validates, saves the row and bumps `config_version` in one transaction, and records the existing `tenant_settings_changed` audit event with old and new values (colours and URLs, no secrets). `branding` is removed from `TenantSettings.SECTIONS`, so `scripts/tenant_settings.py`, `deploy/tenants/*.json` and `provision_tenant.py` stop carrying it; tenant files may name a `branding` object that `provision_tenant.py` hands to the same writer.

## Deferred (not now)

To be built with the tenant management console, as a platform-key route (`PUT /api/platform/tenants/<tenant_id>/branding`), not a tenant route:

- The write route itself, with `If-Match` (`428` / `412`), `TENANT_READ_ONLY`, and the audit event.
- **Image URL allow-list** (`BRANDING_ASSET_ORIGINS`: https, listed host, path `/tenants/<tenant_id>/branding/`, no query string or credentials, extension `png`, `jpg`, `jpeg`, `webp` or `ico`, at most 500 characters), so a logo cannot become a tracking pixel or a phishing image in customer emails. The script keeps accepting any `https` URL until then.
- Image storage: the console re-encodes the image (`sharp`, strips metadata, no SVG) and stores it in its own bucket under `tenants/<tenant_id>/branding/`; the DB only validates the URL. The console deletes those files on offboarding; the DB offboarding covers tenant records only, and the contract says so.
- The optional `console` block (density, sidebar, landing page; `board` and `prep_sheet` already exist in tenant settings).
- Self-service by tenant ADMINs, if the owner ever wants it. It would need the feature flag, an hourly write limit and a rate-limit window the limiter does not have yet.

## Decisions (2026-12-21, owner)

| # | Decision |
|---|---|
| D1 | **Pre-login branding is a per-tenant choice (`public_mode`, `generic` or `full`).** New tenants default to `generic`. After login the full branding is always returned. Only operators set it. |
| D2 | **Branding lives in DynamoDB, not in an S3 document.** The block is about 1 KB and an S3 read is a separate, slower and dearer call; it would need a second version scheme beside `config_version`; and a console write straight to S3 would bypass server validation, while branding reaches customer emails. S3 is for the **image files only**. Revisit only if the pre-login read ever becomes a traffic problem: then publish a derived copy of the public block behind a CDN on each write, with DynamoDB staying the source of truth. |
| D3 | **Branding is its own model, one record per tenant**, not a section of `Tenant.settings`. |
| D4 | **Tenants do not edit their branding.** Operators set it (script now, platform route in the management console later). |
| D5 | **Branding travels with the tenant information** (`GET /api/tenants/current`). |
| D6 | **No migration and no fallback**: no tenant exists yet. |
| D7 | **The read flag `branding_customized: bool`** (backed by `customized_at`), not neutral defaults. |

## Questions for the DB team

The write route is deferred, so most of these matter only then. Proposals from the DB side, **not yet confirmed**:

1. **Q1 Default look.** Answered: the read flag (D7).
2. **Q2 Asset ownership.** Option (b): the console stores the images. Matters with the platform route.
3. **Q3 Contrast check on the server.** Leave it to the console; the server would add surprising `400`s for little gain.
4. **Q4 History.** The audit log (old and new values) is enough; no version history.
5. **Q5 Operator view.** Yes, show the branding block on `GET /api/platform/tenants/<id>`, so support can see what is set.
6. **Q6 Store name.** `store.name` stays operator-only for now; decide a sibling write with the platform route.
7. **Q7 Timing.** Needs a date from the owner. Items 1 to 3 are one focused PR; there is no migration.

Open, small: the **font list** is for the console team to name (the DB stores the enum value only).

## Acceptance criteria

- A tenant has at most one branding record. `GET /api/tenants/current` for tenant A returns A's branding and `branding_customized`; tenant B's branding is unchanged and cannot be read or written through A's credentials.
- A branding write by the script validates every value (invalid colour, unknown field, unknown `font`, a bad URL each refuse with the field named), saves the row, increases `config_version` and records the audit event with old and new values.
- `branding_customized` is `false` for a tenant created by `provision_tenant.py` and `true` after the first branding value is written.
- `tenants/public/<slug>` for a `full` tenant returns the branding; for a `generic` tenant it returns `branding: null` and `public_mode: "generic"`; unknown or suspended slugs give the same `404` as today.
- A new tenant gets `public_mode: "generic"`; a tenant with no row reads as the defaults.
- Email templates still render from the six existing fields only, through `get_branding()`.
- Offboarding export and deletion include the branding record.
- The six existing fields serialise unchanged.
- The contract (`build_contract.py`, V2 version bumped) lists the new fields, `public_mode` and `branding_customized`, and `test_api_contract_v2.py` passes. `CLAUDE.md` is updated in the same change.

## What the console will do on its side

- Validate every value it reads before putting any of it in CSS, using hex, enum and URL patterns.
- Generate all CSS from a fixed token map. It never interpolates a tenant string into a stylesheet.
- Show its own default theme while `branding_customized` is false and before login for a `generic` tenant.
- Refetch tenant config when `X-Tenant-Config-Version` changes.
