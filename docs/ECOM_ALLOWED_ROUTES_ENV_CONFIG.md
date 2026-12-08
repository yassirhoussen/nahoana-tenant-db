# ECOM_ALLOWED_ROUTES: move from hardcoded set to env-configurable

## Request

`ECOM_ALLOWED_ROUTES` (the allowlist gating which routes the ecom API key
may call) was a hardcoded Python set literal in `quart_app.py`. Any
addition or removal required a full Lambda code deploy
(`./build_lambda.sh`). Requested: make it editable without a redeploy.

## Gap found

While relocating the set, one entry was found to be silently broken:

```python
{"GET", "api/items/list/category/<category_id>"},
```

This is a `{...}` set literal (not a `(...)` tuple) nested inside the outer
set, and the route path was missing its leading `/`. Neither error, so it
never raised — the entry just never matched
`(request.method, rule) in ECOM_ALLOWED_ROUTES`, meaning
`GET /api/items/list/category/<category_id>` was always `403` for the
ecom key despite apparently being on the allowlist. Fixed as part of this
change (see below).

## Change

- `src/config/config.py`: added `_DEFAULT_ECOM_ALLOWED_ROUTES` (the
  corrected list of `[method, route]` pairs) and
  `_load_ecom_allowed_routes()`, which reads the `ECOM_ALLOWED_ROUTES` env
  var as a JSON array of `[method, route]` pairs, falls back to the
  built-in default if the env var is unset or fails to parse (fail-safe to
  the known-good baseline, never fail-open to "allow everything"), and
  exposes the result as `config["ECOM_ALLOWED_ROUTES"]` (a
  `{(method, route), ...}` set, same shape `check_api_key()` already
  expected).
- `quart_app.py`: `ECOM_ALLOWED_ROUTES` is now
  `config.get("ECOM_ALLOWED_ROUTES")` instead of an inline literal.
  `check_api_key()` itself is unchanged.

## How to add/remove a route without a deploy

```bash
./build_lambda.sh --build false --env_action diff --func_name sw-db-lambda --region ca-central-1
```

Set `ECOM_ALLOWED_ROUTES` to the full desired JSON array, e.g.:

```json
[["GET", "/api/items/list"], ["POST", "/api/orders/create"]]
```

`--env_action diff` writes to both `.env` and the live Lambda in one
confirmed step. This is a whole-list replace, not an incremental
add/remove — always paste the complete set you want in effect.

## Acceptance criteria

- [x] Default behavior unchanged when `ECOM_ALLOWED_ROUTES` env var is
      unset (verified against the prior hardcoded set, bug fixed).
- [x] Setting `ECOM_ALLOWED_ROUTES` overrides the default.
- [x] Malformed/unparseable env var value falls back to the built-in
      default rather than denying or allowing everything.
- [x] No new infra (table, service) — reuses existing `.env` /
      `sync_lambda_env.py` tooling.
