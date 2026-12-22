**Branding.** A tenant's branding is its own record (one per tenant), delivered with the tenant's information. Only Nahoana operators change it (`scripts/tenant_branding.py`); **no route lets a tenant, or any API key, write it.** A tenant with no record reads as the defaults.

- `GET /api/tenants/current` answers `branding` (every set field, unset ones omitted), `public_mode` (`generic` or `full`) and **`branding_customized`** (`false` until an operator has written a branding value; the console shows its own default theme while it is `false`).
- `GET /api/tenants/public/<slug>` (before sign-in) answers `public_mode` and, **only when it is `full`**, the `branding` block; for a `generic` tenant (the default for every new tenant) `branding` is `null` and the console uses its own default theme and logo. An unknown or suspended slug is the same `404`.
- Every branding change moves the tenant's `config_version`, so `X-Tenant-Config-Version` changes and the console refetches.

| Field | Type | Used for |
|---|---|---|
| `logo_url` | https URL | logo in emails and the console |
| `login_hero_url` | https URL | image on the console sign-in page |
| `tagline` | text, no `<`, `>` or `"` | email and console footers |
| `primary_color`, `light_color`, `background_color` | `#rrggbb` | headers, buttons and totals; table headers, footers and rules; page background. Defaults `#b5581a`, `#fdf0e4`, `#fdf6ee` |
| `accent_color`, `surface_color`, `ink_color`, `sidebar_color`, `sidebar_ink_color` | `#rrggbb` | console only: secondary actions, cards and panels, main text, navigation background, navigation text and icons |
| `logo_dark_url`, `favicon_url`, `welcome_image_url` | https URL | console only: logo for dark backgrounds, browser tab icon, dashboard banner |
| `font` | `system` or `inter` | console only; the console owns the CSS for each, a tenant never supplies a font name or URL |
| `preset` | 1 to 40 characters of `a-z`, `0-9`, `-` | informational: the palette the tenant started from |

**Emails use `logo_url`, `login_hero_url`, `tagline` and the three original colours only**; the other fields are for the console and change nothing in an email. `public_mode` is a separate field, reported beside the `branding` block, not inside it.

**Operating settings.** `GET /api/tenants/current/settings` (VIEWER and above, or the tenant admin key) answers `{config_version, settings: {...}}` with the operating sections the console reads instead of environment variables. A **VIEWER** (and MANAGER) reads only `sender` and `sender_verified` of `email` (which address mail is sent from; no groups or switches), plus `tax`, `delivery`, `partial_payment`, `inventory`, `links`, `board`, `prep_sheet`, `markets` and `payments` (gateways, Square environment and location id). An **ADMIN** session, and the tenant admin key, also read the whole `email` section (groups and confirmation switches too), `urls`, `api_access`, `cache` and `limits`. Never a secret: gateway tokens are in Parameter Store (test: `<test SSM prefix>/<tenant_id>/<gateway>`, prod: `<prod SSM prefix>/<tenant_id>/<gateway>`). `config_version` changes on every tenant save, so refetch when `X-Tenant-Config-Version` moves. Read only; settings are still written by operators.
