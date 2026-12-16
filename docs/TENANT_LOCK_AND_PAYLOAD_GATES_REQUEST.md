# Tenant write lock and payload feature gates (request, 2026-12-15)

## Request
Phase 2 leftovers (owner, 2026-12-15): (1) an optimistic-lock condition on tenant writes; (2) `partial_payment` / `customization` checks on order create/update payloads; (3) correct the admin-console request document.

## Gaps found
1. `TenantDAO.save()` bumped `config_version` and overwrote unconditionally: a settings save and a suspension (or two settings saves) could silently undo each other. Also, the platform `suspend` / `reactivate` / `offboard` writes used `save_with()`, which neither bumped `config_version` nor checked anything, against the contract ("`config_version` increases whenever the tenant's settings or status change").
2. Only the dedicated routes were gated: `POST /api/orders/create` accepted `allow_partial_payment: true` with `partial_payment` off, and order lines could carry `customizations` with `customization` off (a master with no groups skips validation, so the data was stored as sent).
3. `ADMIN_CONSOLE_TENANT_SETTINGS_REQUEST.md` still described superseded designs (slug GSI, `SCHEMA` paths, `America/Moncton` default, `HMAC(master, tenant_id)`, gateway-secret location open).

## Change
1. `TenantDAO.save()` and `TenantDAO.save_with()` (`src/dao/tenant_dao.py`): conditional write `attribute_not_exists(config_version) OR config_version = :loaded`; version +1 on success (object included); on failure nothing is written, the object keeps its read version and `TenantVersionConflict` (`src/exceptions/tenant_exceptions.py`, `409`, `error_code: TENANT_VERSION_CONFLICT`) is raised. Platform calls answer `409` and change nothing: retry (they are idempotent). `scripts/tenant_settings.py` reads with `get_fresh` and exits with "changed since it was read, run again".
2. `order_service._require_feature()`: `allow_partial_payment` true on create and new customization selections on a line (a line whose `(item_id, option_id)` already carried selections is an edit) answer `403 FEATURE_DISABLED`. The off value (`false`, `[]`) is harmless, so a form that always sends it keeps working. Decision: refuse, not ignore, so a payload never silently loses what it asked for.
3. Request doc: status banner removed; slug, settings, time zone, gateway-secret and pay-link answers written inline.

## Acceptance
- `tests/test_platform_tenants.py` `check_optimistic_lock`: a stale copy can't overwrite and keeps its read version; the same object saves twice; a row without `config_version` is accepted; `suspend` on a stale read answers `409 TENANT_VERSION_CONFLICT` and changes nothing.
- `tests/test_order_handler.py` `check_feature_gates_on_payload`: refused with the features off, harmless off values, carried-forward and re-sent selections still edit, passes with the features on.
- Docs: `API_CONTRACT.md` 7.29, `CLAUDE.md`, Phase 2 record (2.D21).
