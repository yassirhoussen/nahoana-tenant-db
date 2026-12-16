# How to manage platform operators and support entries

Nahoana staff reach every tenant through **operators** and **support entries**. Design: `docs/multi-tenancy/TENANT_LIFECYCLE_DESIGN.md` (Option B).

## The model in one minute

- An **operator** is a person: a `SUPER_ADMIN` user of the **operator tenant** (`nahoana`, a fixed constant: it cannot be changed by configuration). They sign in with the normal staff login (password + emailed code).
- Every `/api/platform/*` call needs the **platform key** and the operator's **bearer token**. Only `POST /api/platform/setup-db` uses the key plus the `X-Platform-Operator: <name>` header, because no operator exists before the tables do.
- A **support entry** is the name under which an operator appears inside a tenant (`nahoana-support`). It is not a person and not a stored user: it is a label from env `PLATFORM_SUPPORT_ENTRIES`. The tenant sees the list in `GET /api/tenants/current` (`support_access`); the audit log records the entry **and** the operator's real username.
- `POST /api/platform/tenants/<tenant_id>/enter` with `{"entry": "<id>"}` returns a SUPER_ADMIN session in that tenant. Use it as a normal staff bearer with the console key.

(How any staff user signs in, MFA and token timing: [HOWTO_STAFF_AUTHENTICATION.md](HOWTO_STAFF_AUTHENTICATION.md).)

## 1. Bootstrap the operator tenant (once per environment)

1. `POST /api/platform/setup-db` with the platform key and `X-Platform-Operator: <your name>` (creates the tables).
2. Provision the tenant `nahoana`. It is already in `deploy/tenants/tenants.json` (slug `nahoana`, admin key only; edit its store name, email, phone and address to the real ones first). Run `scripts/provision_all.py --env-file <env> --tenants-file deploy/tenants/tenants.json deploy/tenants/tenants.keys.json deploy/tenants/tenants.users.json`.
3. The first operator comes for free: a tenant that lists no user gets the default master user `yha` (SUPER_ADMIN, `ya.nahoana+nahoana@gmail.com`, emailed code). Its set-password link is written to `.tenant-keys/<env>/nahoana-set-password.txt` (never printed, valid 24 hours). To name real operators instead, list them for `nahoana` in `tenants.users.json` (role `SUPER_ADMIN`) before provisioning, or add them later (below).
4. Get the operator's bearer token: Postman collection **nahoana-tenant-db: platform operators**, folder 1 (`docs/HOWTO/HOWTO_POSTMAN.md`, section 10).

## 2. Add an operator

```bash
python scripts/tenant_users.py --tenant-id nahoana create \
  --username ops-alice --email alice@nahoana.ca --role SUPER_ADMIN
```

The user receives a set-password link; sign-in always sends an emailed code. Then they sign in through the console (tenant slug of the operator tenant), and use that bearer on platform calls.

Role must be `SUPER_ADMIN`. A lower role, or a user of another tenant, gets `403 OPERATOR_FORBIDDEN`. An entered session can't be used as an operator token either.

## 3. Disable or remove an operator

Set the user's status to inactive (admin console, or `PUT /api/users/...` in the operator tenant). Their sessions end at once, **and every entered-tenant session they opened ends too**. The last active SUPER_ADMIN of `nahoana` can't be disabled, deleted or demoted (`409 LAST_OPERATOR`), whoever asks (a staff member can't change their own role or status anyway, so this guards the tenant admin key and scripts). Keep at least two operators regardless, so one can act on the other.

## 4. Add, rename or remove a support entry

No code deploy: edit the env var and push it.

```
PLATFORM_SUPPORT_ENTRIES=[{"id":"nahoana-support","name":"Nahoana Support"},{"id":"nahoana-billing","name":"Nahoana Billing"}]
```

- `id`: `^[a-z][a-z0-9-]{2,39}$`, unique. This is what callers send as `entry`.
- `name`: shown to tenants.
- If the value is unset or any entry is invalid, the whole list falls back to the default `[{"id":"nahoana-support","name":"Nahoana Support"}]` (fail safe), so check `GET /api/tenants/current` after a push.
- Whole-list replace, not incremental. Push with `./build_lambda.sh --build false --env_action push` (or `diff`).
- **Removing** an entry ends the sessions opened under it at once. Renaming only changes the displayed `name`.
- When only one entry exists, `entry` may be omitted in the `enter` body.

## 5. Enter a tenant

```
POST /api/platform/tenants/<tenant_id>/enter     {"entry": "nahoana-support"}
```

Allowed with the platform key + operator bearer, or the console key + operator bearer (list, get and `enter` only). Rules:

| Tenant status | Result |
|---|---|
| `active` | full SUPER_ADMIN session |
| `suspended`, `offboarding` | read-only: every non-GET is `403 TENANT_READ_ONLY` (logout and refresh still work) |
| `deleted` | `409 TENANT_STATE` |
| the operator tenant | `400` (sign in to it normally; suspend, offboard and delete are `409 TENANT_STATE`) |

The entered session cannot change a password. Every action is audited with `actor_kind: PLATFORM_OPERATOR` and the operator's username; entering writes `platform_operator_entered` to the tenant log and the platform log.

## 6. Configuration

| Variable | Default | Meaning |
|---|---|---|
| `PLATFORM_SUPPORT_ENTRIES` | one `nahoana-support` entry | JSON list of `{id, name}` |

## 7. Postman

`postman/nahoana-tenant-db.platform.collection.json` (generated by `scripts/postman/platform.py`): 1 sign-in (saves `operator_token`, with the emailed-code step), 2 read the platform, 3 enter a tenant (saves `entered_token`), 4 suspend, enter read-only, reactivate, 5 refused cases. Environment values it needs: `console_key`, `platform_key`, `operator_tenant_slug`, `operator_username`, `operator_password` (`scripts/postman_env.py` fills all but the password). Checked offline by `tests/test_postman_collections.py platform`.

## 8. Checklist: the operator tenant in AWS (per environment, test first)

1. Push the env vars (`./build_lambda.sh --build false --env_action push`): `X_API_KEY_PLATFORM`, `X_API_KEY_CONSOLE`, and `PLATFORM_SUPPORT_ENTRIES` only for entries beyond the default.
2. `POST /api/platform/setup-db` (platform key + `X-Platform-Operator: <name>`), if the tables don't exist yet.
3. Edit the `nahoana` entry in `deploy/tenants/tenants.json` (store name, email, phone, address are placeholders).
4. Provision: `scripts/provision_all.py --env-file <env> --tenants-file deploy/tenants/tenants.json deploy/tenants/tenants.keys.json deploy/tenants/tenants.users.json`.
5. Open the set-password link in `.tenant-keys/<env>/nahoana-set-password.txt` (24 hours), or use "forgot password" for the `nahoana` slug.
6. Create a second operator (section 2).
7. Check: Postman platform collection, folder 1 sign-in, then list tenants.

SES must be able to send to the operator's email (the code is emailed): the sender identity must be verified in that environment.

## Not built

Service-account operators for CI (use a named operator for now) and a `pending` tenant state. Operator sessions use the normal staff timing (30 minutes, refresh in the last 10, 4 hours at most); no separate operator timing, by decision.
