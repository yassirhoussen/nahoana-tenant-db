# Test Lambda + Table Prefix — Request & Implementation

## Request

A new Lambda function, `test-sw-db-lambda`, has been created in the same
region as `sw-db-lambda` for ongoing testing of `sw-admin-console` changes
against a real (non-local) backend. Requirements:

1. `./build_lambda.sh` deploys in two steps: automatically to the test
   function, then to prod — the prod step must require explicit approval,
   never fire silently.
2. The test function must not share DynamoDB tables (or ID space) with
   prod — it needs its own tables, distinguished by a `test` prefix on
   both table names and generated record IDs.

## Gap found

Every model's `table_name` was a hardcoded class attribute (`table_name =
"Orders"`, etc. in `src/models/*.py`), read directly by
`src/services/dynamodb_service.py` and `src/business_logic/db_setup.py`. There was
no environment-driven way to point one deployed function at a different
set of tables than another — both `sw-db-lambda` and any second function
sharing the same AWS account/region would read and write the exact same
tables. `BaseModel.generate_object_id()` derives its ID prefix from
`table_name` too (`f"{table_name.lower()}_{uuid}"`), so this also meant
there was no way to visually distinguish a test-lambda-created record's ID
from a prod one.

`build_lambda.sh` only ever deployed to a single function, with no concept
of a staged/gated rollout.

## Change

### `TABLE_PREFIX` config (`src/config/config.py`, `src/models/base_model.py`)

- New env var `TABLE_PREFIX` (default `""`, so prod is unaffected).
- `BaseModel.__init_subclass__` applies it once, at class-definition
  (import) time, to whatever `table_name` each subclass declares on
  itself (`cls.__dict__.get("table_name")`, not the inherited value —
  so it's never double-prefixed). Every downstream reader of
  `cls.table_name` (`dynamodb_service.py`, `db_setup.py`,
  `generate_object_id()`) sees the prefixed value automatically; no other
  call site needed to change.
- With `TABLE_PREFIX=test_`: `Category.table_name` becomes
  `"test_Categories"`, and a newly generated category ID becomes
  `"test_categories_ab12cd"` — same shape as prod's `"categories_ab12cd"`,
  visually tagged as a test record.
- Embedded sub-object "tables" (`ItemOption`, `CustomizationGroup`, etc.)
  have no real DynamoDB table but still use `table_name` as their ID
  prefix — those IDs get the `test_` tag too, for free, since they go
  through the same mechanism.

### Table bootstrap

No code change needed in `src/business_logic/db_setup.py` — `setup_all_tables()`
already calls `model_cls.create_table()` using `cls.table_name`, which is
now prefixed automatically for whichever function process it runs in.
Operationally: after deploying to `test-sw-db-lambda` with
`TABLE_PREFIX=test_` set, call `POST /api/setup-db` against that
function once to create `test_Categories`, `test_Items`, `test_Orders`,
etc. — a fresh set of empty tables, independent of prod's.

### Two-step deploy (`build_lambda.sh`)

- New `--stage test|prod|both` flag (default `both`).
- New `--test_func_name <name>` flag (default `test-<func_name>`, i.e.
  `test-sw-db-lambda` for the default prod name `sw-db-lambda`).
- Step 1 (test) always deploys automatically when its stage is selected —
  no prompt. It's the disposable target the whole point of this change is
  to protect prod from.
- Step 2 (prod) — both the code deploy **and** the env var sync are gated
  by one `--approve_prod` decision, resolved once regardless of which of
  the two (or both) this invocation actually needs:
  - `true` — approve without prompting (CI).
  - `false` — skip without prompting (CI dry runs).
  - unset (default) — interactive prompt: type `yes` to proceed, anything
    else (or no TTY) skips it.
  This closes a gap in the first pass of this change, where prod env sync
  ran unconditionally regardless of `--approve_prod` — an env-only
  invocation (`--deploy false --env_action push --stage prod`) could push
  to prod's env vars with no approval step at all, since approval was only
  wired into the code-deploy branch.
- Legacy positional args (`./build_lambda.sh [deploy] [func_name]
  [region]`) are pinned to `--stage prod` so existing callers keep their
  old single-function behavior unchanged.
- Env var sync (`--env_action`) runs once per stage actually selected:
  prod syncs from `.env`, gated by `--approve_prod` as above; test syncs
  from `.env.test` if it exists (falls back to `.env` with a warning
  otherwise, since plain `.env` won't carry `TABLE_PREFIX=test_`) and is
  never gated — it's the disposable target.

### `.env.test`

Added a template env file for `test-sw-db-lambda` (gitignored, same as
`.env`) — `ENVIRONMENT=production` (real AWS DynamoDB, not a local
endpoint) with `TABLE_PREFIX=test_`. Secrets are left blank; must be
filled in before the first `--env_action push` to the test function.

## Usage

```bash
# Build once, deploy to test automatically, prompt before prod
./build_lambda.sh --stage both

# Test only, no prod touch at all
./build_lambda.sh --stage test

# CI: build once, always deploy test, never touch prod without a flag
./build_lambda.sh --stage both --approve_prod false

# Push .env.test to the test function's env vars, no build/deploy
./build_lambda.sh --build false --deploy false --stage test --env_action push
```

## Acceptance criteria

- [x] `TABLE_PREFIX` env var, empty by default — prod table names/IDs
      unchanged when unset (verified: `Category.table_name == "Categories"`,
      `generate_object_id()` still `categories_xxxxxx`).
- [x] With `TABLE_PREFIX=test_`, every model's table name and generated ID
      picks up the prefix automatically, with no per-model code change
      (verified for `Category`, `Item`, `ItemOption`, `Order`).
- [x] `build_lambda.sh` deploys to `test-sw-db-lambda` automatically and to
      `sw-db-lambda` only behind an approval gate (interactive prompt or
      `--approve_prod`).
- [x] Legacy single-function invocation (`./build_lambda.sh true
      sw-db-lambda ca-central-1`) still works unchanged.
- [x] `test-sw-db-lambda` deployed once and `POST /api/setup-db` called
      against it — all 12 `test_*` tables created successfully.

## Unrelated issues found and fixed while standing up `test-sw-db-lambda`

Since this was the first time `POST /api/setup-db` ever ran against a truly
empty AWS account/region (prod's tables already existed from before this
endpoint existed), it exercised code paths that had never actually run
end-to-end:

- **Function URL misconfigured.** `test-sw-db-lambda`'s Function URL was
  created with `AuthType: AWS_IAM` (the AWS default) instead of `NONE` —
  every request was rejected with `{"Message":"Forbidden"}` before it ever
  reached the app (auth is handled entirely by the app's `X-API-KEY`
  middleware, same as prod). Fixed via `aws lambda update-function-url-config
  --auth-type NONE`; the public-invoke resource policy already existed.
- **Handler/runtime misconfigured.** `test-sw-db-lambda` was created with
  AWS's default `lambda_function.lambda_handler` / `python3.14` instead of
  this app's `quart_app.handler` / `python3.13` (matching prod). Caused
  `Runtime.ImportModuleError: No module named 'lambda_function'`. Fixed via
  `aws lambda update-function-configuration --handler quart_app.handler
  --runtime python3.13`.
- **`Market` model missing `attribute_definitions`** (`src/models/market.py`)
  — every other model defines this; `Market` silently inherited
  `BaseModel`'s `None` default. `create_table()` for `Market` had never
  actually been exercised before (prod's `Markets` table predates
  `POST /api/setup-db`), so this went unnoticed until now. Fixed by adding
  `attribute_definitions = [{"AttributeName": "market_id", "AttributeType":
  "S"}]`, matching its `key_schema`.
- **User create endpoints bypassed `User.from_dict()`.** `create_user` and
  `bulk_create_users` (`src/handlers/user_management.py`) constructed
  `User(**data)`/`User(**entry)` directly instead of `User.from_dict(data)`.
  `User.__init__` stores whatever `created_at`/`updated_at` it's given
  as-is — `from_dict` is what parses ISO strings into `datetime` objects;
  the raw constructor doesn't. Every prior caller happened to omit
  `created_at`/`updated_at` (both default to `datetime.now()`), so this had
  never surfaced. `scripts/seed_from_csv.py --include-users` was the first
  caller to pass real historical timestamps, and hit `'str' object has no
  attribute 'isoformat'` from `User.to_dict()`. Fixed by switching both
  handlers to `User.from_dict(...)`. Also fixed `User.from_dict()` itself,
  which was silently dropping `client_id` (present in `__init__` but never
  read out of `data` in `from_dict`) — caught by the same CSV round-trip,
  since `seeds/test_Users.csv` has a `client_id` column.
