# API versioning, deprecation and the route manifest

**Status:** built 2026-12-12, offline-tested, not deployed. Request and design discussion: the owner asked for
`/api/v2/...`, `/api/v3/...` so a version can be deprecated and consumers told to move, without touching
every handler. Related: [`BASE_HANDLER_SPEC.md`](BASE_HANDLER_SPEC.md) ("As built"),
[`API_HANDLER_STANDARD.md`](API_HANDLER_STANDARD.md) (S5 is superseded: the API is versioned from the start).

## How it works

| Piece | File | Role |
|---|---|---|
| Route manifest | `src/config/route_manifest.json` | Which blueprints exist, their prefix, which versions are served and how each is doing; per-route lifecycle entries. Read once per container. |
| `RouteRegistry` | `src/core/api/route_registry.py` | Finds every Blueprint in `src/handlers`, mounts it at `/api/<version>/<prefix>` for every version plus the unversioned alias; keeps what `NhBlueprint` routes declare (`spec_for`, `availability`). A blueprint missing from the manifest, or a manifest entry with no blueprint, stops startup. |
| `ApiLifecycle` | `src/core/api/api_lifecycle.py` | The hooks and `GET /api/versions`. |
| Error mapper | `src/core/api/error_mapper.py` | Turns any `NhBaseException` (`src/exceptions/request/request_exceptions.py`) raised under a route into the standard response. The 410s above are `Gone`. |
| `check_api_key()` | `quart_app.py` | Strips `/api/vN` before looking a route up, so `route_roles.py`, `ECOM_ALLOWED_ROUTES` and the console tables stay keyed by the version-less rule. Reads the role and storefront access an `NhBlueprint` route declares (`role=`, `ecom=`); routes that declare nothing use the old tables. |

## What a caller sees

The unversioned `/api/...` URLs are the **legacy alias**: they stand for `legacy_alias.serves` (v1 today) and
can be switched off in the manifest.

| State | Response |
|---|---|
| version `current` | unchanged |
| version `deprecated`, or the route has an entry for that version | served, plus `Deprecation: @<unix time>` (or `true` with no date), `Sunset: <HTTP date>` and `Link: </api/v2/...>; rel="successor-version"` |
| sunset date reached, or status `sunset` | `410`, `error_code: API_VERSION_SUNSET`, `data: {version, sunset, replaced_by}` |
| route declared `until` a version now reached | `410`, `error_code: API_ROUTE_RETIRED`, `data: {version, replaced_by}` |
| route declared `since` a later version | `404` |

Deprecated calls are logged as `[api_deprecated] version=... route=... tenant=...`. Old-style (undeclared)
blueprints follow their version's state. `/api/health`, `/`, `/api/platform/...` and `GET /api/versions`
are not blueprint routes and are never retired.

`GET /api/versions` (any valid key: console, tenant admin or storefront, never the platform key; `VERSIONS_ROUTE` in
`route_roles.py`, handled in `check_api_key()`; the storefront default list includes it) returns `{default_version, versions: [{version, status, effective_status, deprecated_on, sunset,
successor}], legacy_alias: {enabled, serves}, routes: [{route, versions}]}`. `effective_status` is `sunset`
once the date has passed.

## Manifest format

```json
{
  "schema": 1,
  "versions": {
    "v1": {"status": "deprecated", "deprecated_on": "2027-06-01", "sunset": "2027-12-01", "successor": "v2"},
    "v2": {"status": "current"}
  },
  "legacy_alias": {"enabled": true, "serves": "v1"},
  "blueprints": {"order_management": "/orders"},
  "unmounted": ["admin"],
  "cacheable": ["GET /api/categories/list"],
  "routes": {
    "GET /api/orders/list": {"v1": {"deprecated_on": "2027-06-01", "sunset": "2027-09-01", "replaced_by": "/api/v2/orders/search"}}
  }
}
```

Version `status`: `current`, `deprecated`, `sunset` (a `sunset` status needs a `sunset` date). A route's `v1`
entry overrides the version's dates and `replaced_by`; without `replaced_by` the `Link` points at the same
path in the version's `successor`. Dates are ISO (`YYYY-MM-DD`). Everything is validated at startup.

`unmounted` lists blueprints that exist in code on purpose but are not served (their routes `404`); every
blueprint in `src.handlers` must be in `blueprints` or `unmounted`. `cacheable` lists reads the tenant's read
cache may serve (see [`CATEGORY_BASE_HANDLER.md`](CATEGORY_BASE_HANDLER.md)). `ROUTE_MANIFEST_PATH` (env var)
loads another manifest file.

## How to ...

- **Add a version:** add `"v2": {"status": "current"}`. Every blueprint is mounted under it automatically;
  nothing changes in handlers. A route whose shape changes is declared with `until="v2"` (old shape) and a second
  declaration `since="v2"` (new shape) on an `NhBlueprint`.
- **Deprecate a version:** set its `status` to `deprecated`, with `deprecated_on`, `sunset` and `successor`.
- **Retire it:** the sunset date does it; or set `status: "sunset"` to retire at once.
- **Add a blueprint:** add its `Blueprint.name` and prefix under `blueprints`.
- **Let the storefront key call a new route:** declare `ecom=True` on an `NhBlueprint` route (or add it to
  `ECOM_ALLOWED_ROUTES`). Tenants' `ecom_allow` / `ecom_deny` still apply on top.

## Limits

- Silent forwarding only makes sense for identical operations; a changed shape needs both declarations or a `410`.
- Changing the manifest takes a deploy (the manifest ships with the Lambda and is cached for the container).
- A deployed `ECOM_ALLOWED_ROUTES` env var replaces the whole built-in list, so `GET /api/versions` must be
  added to it there (or the storefront key gets `403` on it).
- The `Link` header for a version-level successor assumes the route exists under the successor version.
