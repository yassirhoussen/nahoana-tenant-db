# Source regroup, logic classes, constants, start-up cost (2026-12-18/19)

## Request (owner)
1. Separate CRUD (`BaseHandler`) handlers from flow (`NhBlueprint`) ones; no "bespoke / left on purpose" plain blueprints; rewrite
   `user_management` and put it with the tenant code.
2. Group models and DAOs by use. Group business logic the same way, and make every module a class on one shared base, not loose functions.
3. Move `base_dao`, `base_model`, `base_handler` under `src/core/`; regroup exceptions and rename `AppError`
   to `NhBaseException` (Python already has a builtin `BaseException`), in `src/core/`.
4. Pull constants out of the logic modules into one file, regexes into another.
5. Review import size and what could be lazy; cut start-up cost. SnapStart is not an option.

## Result
- `src/handlers/{crud,flow,tenant,platform}/`; `UserHandler` is a `BaseHandler` (sign-in routes in the `AuthEndpoints` mixin, one blueprint per prefix).
- `src/{models,dao,business_logic}/{catalog,customer,sales,inventory,tenant}` (+ `reporting/` for business logic). Every business-logic module is a
  classmethod-only class on `BaseLogic` (`src/core/base_logic.py`: `dao`, `label`, `settings()`, `feature_enabled()`, `ensure_feature()`, `find()`, `load()`).
- `src/exceptions/{request,tenant,sales,customer,framework}/`, all on `NhBaseException` (`src/core/base_exception.py`).
- `src/business_logic/constants.py` (values, status sets, field lists, grouped by source module) and `patterns.py` (compiled regexes). Constants that
  need schema/model/`OrderLogic` classes (`item_logic.COMPONENTS`, `order_service.SENTINELS`) stay in their module: importing them into
  `constants.py` made a circular import. A constant needed by two modules is stored once; `payment_logic`'s refund-only set is
  `REFUND_FINAL_INVOICE_STATUSES` (it clashed with `invoice_logic.TERMINAL_INVOICE_STATUSES`, which has other members).
- Start-up: `_DUMMY_PASSWORD_HASH` is a fixed scrypt hash (generating it at import cost ~100 ms; generating it on first use would make that one
  unknown-user login visibly slower, a timing tell); the DynamoDB resource is built at Lambda init (`AWS_LAMBDA_FUNCTION_NAME` set) instead of on the first request;
  `boto3` is imported inside `TenantLifecycle._s3()` and `EmailService.__init__()` (it is loaded anyway by `dynamodb_service`, so this saves no time, it removes the dependency).

## Bugs the conversion produced (all caught by the suite, fixed)
`item_logic` methods rebound `cls` to the component model; `TenantSettings.region_components` compared against the method, not its result; tests whose
`sys.path` setup ran after the new imports; circular imports between `AuthLogic`, `UserLogic`, `PlatformAccess` (function-local imports).

## Measurements (test function, 4 cold starts per setting, `GET /api/health` plus an unknown-workspace login)
| | local | Lambda 512 MB, before | 512 MB, after | 1024 MB, after |
|---|---|---|---|---|
| import / init | ~1.0 s | 1.22-1.32 s | 1.02-1.85 s | 0.98-1.90 s |
| first login after cold start | | ~1.0 s | ~0.54 s | ~0.30 s |
| warm login (scrypt check) | | ~0.40 s | ~0.39 s | ~0.22 s |
| warm health | | 2.9 ms | 2.8 ms | 2.8 ms |
Init is longer by the pre-built DynamoDB resource but the first request is shorter: about 0.2 s better end to end. Memory used 129-131 MB; heap is
mostly loaded code (905 modules), so memory is not worth trimming. Login is staff-only and low volume, so 1024 MB is **not** justified by this;
the storefront routes (item/category list, order create) are not measured yet.

## Acceptance
All 51 `tests/test_*.py` pass; `scripts/build_contract.py --check` is current; the build deploys to `test-nahoana-tenant-db` and its smoke test passes.
