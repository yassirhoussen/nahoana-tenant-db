# HOWTO: end-to-end scenarios (three example tenants)

Creates three example businesses on the **test function**, fills each with a catalogue, runs a long list of
requests (successes and refusals) against it, and records every request and answer so you can read them, and send any
of them again, from VS Code.

| Tenant | What it sells | Features that make it different |
|---|---|---|
| `bakery` (Crumb & Co. Bakery) | pick-your-own macaron boxes, cakes, bread | customization, partial payment with due dates, delivery, several categories |
| `clothing` (Northern Thread Apparel) | tees, hoodies, jeans (size and colour are item options) | store credit **on**; customization and partial payment **off**, so the same call is refused here |
| `brewery` (Tidewater Brewing Co.) | cans, cases, kegs, a mix-your-six pack | partial payment with a $100 minimum (keg deposits), no delivery, stock blocks overselling |

Every tenant has email **off** (and `.example.test` addresses), so a run never mails anybody. Records are created in
the test tables (`nh_test_`); nothing here touches prod or Sweet Vanilla.

## 0. One-time setup: a virtualenv

Every command below runs with the repo's own virtualenv, not the system Python (which lacks `python-dotenv`, `boto3`, and the rest).
`.venv/` is git-ignored.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt     # runtime + dev (moto, for the offline rehearsal in section 8)
```

Or activate it once per terminal (`source .venv/bin/activate`), after which `.venv/bin/python` can be typed as `python`.
All commands are run from the repo root.

`CERTIFICATE_VERIFY_FAILED` on macOS (Python from python.org has no root certificates installed): `scripts/e2e/run.py` and
`set_passwords.py` already use the CA bundle that ships with `boto3`/`certifi` in the venv, so nothing to do. For your own
scripts, run `/Applications/Python\ 3.*/Install\ Certificates.command` once.

## 1. Define the tenants (local only: nothing is sent to AWS)

```bash
.venv/bin/python scripts/e2e/tenants.py        # writes deploy/tenants/e2e.json
```

Writes the 3 tenants, their settings and 3 staff users each (owner = ADMIN, manager = MANAGER, viewer = VIEWER) to
`deploy/tenants/e2e.json`. No keys exist yet.

## 2. Generate the keys (local only: no AWS, no environment file)

```bash
.venv/bin/python scripts/provision_all.py --keys-only \
    --tenants-file deploy/tenants/e2e.json --keys-file deploy/tenants/e2e.keys.json
```

Generates a random key for each scope each tenant lacks (admin and storefront, same strength as `openssl rand -hex 128`)
and records the plaintext in `deploy/tenants/e2e.keys.json` (git-ignored, mode 0600, never printed). Nothing is sent to
AWS, so it can be run, inspected and re-run at will: a key already recorded is never replaced.

## 3. Deploy the tenants (writes to the test tables; asks you to confirm)

Prerequisite: the tables exist. Create them with `POST /api/platform/setup-db` using the platform key and an
`X-Platform-Operator` header (2-100 characters, who is acting): section 6 of the platform Postman collection. The
test function's URL is `TEST_FUNCTION_URL` in `.env.test`.

```bash
.venv/bin/python scripts/provision_all.py --env-file .env.test \
    --tenants-file deploy/tenants/e2e.json deploy/tenants/e2e.keys.json
```

Asks you to type the table prefix, then for each new tenant: creates the tenant row and its slug, stores only the
**hash** of each key from step 2 in `nh_test_TenantApiKeys`, and creates the users, with a set-password link for each in
`.tenant-keys/test/<tenant>-set-password.txt`. The plaintext keys are also copied to `.tenant-keys/test/<tenant>.txt`.
Re-running skips tenants and users that already exist. Rotate or add keys later with `scripts/tenant_keys.py`.
(Skipping step 2 works too: this command generates any missing keys itself, recording them first.)

## 4. Give the staff users passwords (for the staff phase)

```bash
.venv/bin/python scripts/e2e/set_passwords.py --env-file .env.test
```

Turns the set-password links into random passwords kept in `.tenant-keys/test/<tenant>-e2e-passwords.txt` (0600).

## 5. Run the scenarios

```bash
.venv/bin/python scripts/e2e/run.py --all                              # the three tenants, every phase
.venv/bin/python scripts/e2e/run.py --tenant bakery --phases 01-04     # part of one tenant
.venv/bin/python scripts/e2e/run.py --tenant bakery --phases 05-10 --resume e2e-output/latest   # continue from the saved state
```

Each phase is a story, in the order a business meets them:

| Phase | What it does | Failures it shows |
|---|---|---|
| 01 Tenant | health, versions, the workspace's settings and features | a tenant ID in the body is not a field |
| 02 Catalogue | categories, customization library, items with options and opening stock, markets, discounts, clients | missing/unknown/invalid fields, tracking stock without an opening count, a feature that is off |
| 03 Search and lists | list, page with a cursor, search, filter, the storefront's read-only view, discount lookup | unknown filters, expired/inactive/unknown/wrong-case codes, not found |
| 04 Updates | ETag and `If-Match`, switch an item off and on, reorder, edit a group, switch a discount on, soft delete | a stale `If-Match` (412), unknown fields, negative price |
| 05 Inventory | restock, damage, history, ledger, low stock, a stock count with a discrepancy | loss without a reason, wrong sign, a sale typed in by hand, double line in a count, sign-off by an API key |
| 06 Orders | storefront preorder and its one-time token, staff orders, pick-your-own selections, stock moving, discount, status, cancel, delivery | no/wrong token, not enough stock (`409 INSUFFICIENT_STOCK`), item switched off (`422 ITEM_UNAVAILABLE`), selections that do not add up, expired discount, partial payment on a small order |
| 07 Invoices and payments | invoice, deposit, gateway payment, duplicate transaction, pay link (token, intent, pay once), refund, store credit | duplicate transaction (`409`), missing token, short payment on a no-partial order, refund twice, store credit when the feature is off |
| 08 Refusals and isolation | no key, wrong key, the storefront key where it may not go, another tenant's key | `401`, `403`, `404` for another tenant's record, `405` |
| 09 Reports | dashboard, revenue, by market, top items | period required |
| 10 Staff sessions | sign in as owner, manager and viewer; what each role may do | wrong password, `ROLE_FORBIDDEN`, signed-out token |

A step is **PASS** when the answer is what the scenario expects, including an expected failure (a refused request that
is refused is a PASS). A step whose title starts with `FINDING` records behaviour that looks wrong today (none are open: the first four were fixed, see
[E2E_FINDINGS.md](../E2E_FINDINGS.md)).

Exit code 1 and a `report.md` row marked ❌ mean a step did not come back as expected.

The whole list of scenarios, phase by phase, with what each step sends, expects and gets, is in [E2E_SCENARIO_GUIDE.md](../E2E_SCENARIO_GUIDE.md) (generated: rebuild it with `.venv/bin/python tests/test_e2e_scenarios.py --quiet --write /tmp/e2e-rehearsal && .venv/bin/python scripts/e2e/build_guide.py /tmp/e2e-rehearsal`).

## 6. Look at what happened

Everything lands in `e2e-output/<run>/<tenant>/` (git-ignored; `e2e-output/latest` points at the newest run):

| File | What it is |
|---|---|
| `report.md` | one table of every step (expected, got, ✅/❌) followed by every request and answer, formatted |
| `transcript.jsonl` | one JSON line per step: request, answer, headers, timings, verdict (for scripts and diffing two runs) |
| `NN-<phase>.http` | the same requests as `.http` files, each with the recorded answer under it as comments |
| `http-client.env.json` | `base_url` and this tenant's keys for the `.http` files (0600: it holds real keys) |
| `../index.md` | one line per tenant: how many steps passed |

API keys never appear in `report.md`, `transcript.jsonl` or the `.http` files (written as `{{admin_key}}`); only the
env file has them. The recorded answers do contain the one-time order tokens of these test tenants.

## 7. See each call and send it again (VS Code, free)

Install the extension **httpYac** (`anweber.vscode-httpyac`, free, open source): `code --install-extension anweber.vscode-httpyac`.

1. Open a `.http` file from `e2e-output/latest/<tenant>/`.
2. Choose the environment named after the tenant (status bar, or the "Select environment" command): it reads
   `http-client.env.json` next to the file.
3. Click **Send** above any `###` request. The answer opens beside it; compare it with the recorded one underneath.
4. Edit the body and send again to try your own variation: change a price to a negative one, remove a field, use the other
   key.

IDs in the files are the real IDs of that run, so a request that creates something (a second item with the same SKU,
a payment with a used transaction number) behaves differently the second time: that is the point of the duplicate
steps. To start clean, run the scenarios again.

**REST Client** (`humao.rest-client`) reads the same `.http` text; put the variables under `rest-client.environmentVariables`
in your VS Code settings instead of the env file. **EchoAPI** and **Postman** can import a request pasted as curl (copy it from `report.md`); the Postman collections of this repo (`postman/`) stay the place for hand-written examples.
Other free options if you want a standalone window: **Bruno** (open source, collections are plain files in git),
**Hoppscotch** (browser, free, can be self-hosted).

## 8. Rehearse offline first (no AWS, no keys)

```bash
.venv/bin/python tests/test_e2e_scenarios.py                       # all three tenants against the real handlers on moto
.venv/bin/python tests/test_e2e_scenarios.py bakery --write /tmp/rehearsal   # also write the report and .http files to look at them
```

It builds the same three tenants with their real settings, runs every phase, and fails on any step that does not come
back as expected. Run it after any API change: a changed answer fails here, not during a live run. Emails and geocoding
are faked, the pay-link secret is set so the pay-link steps run.

## 9. Add or change a scenario

- Catalogue data (items, options, groups, markets, discounts) is in `scripts/e2e/data.py`; tenant settings and features in
  `scripts/e2e/tenants.py` (then rerun `.venv/bin/python scripts/e2e/tenants.py` and `provision_all.py` for a new tenant).
- Steps are `run.call(title, method, path, body=..., key="admin"|"ecom"|"other"|"console"|"none"|"bad", expect=<status or tuple>,
  code="ERROR_CODE", check=<function>, save={"var": "data.path"}, note="...")` in `scripts/e2e/scenarios.py`. `{{var}}` in a
  path, body or header uses a saved value.
- Expect the real behaviour. When it is wrong, do not bend the expectation: add a step titled `FINDING Fn`, record it in
  `docs/E2E_FINDINGS.md`, and decide separately whether to fix the API.

Not in the Lambda zip: `scripts/` and `tests/` are never packaged (`build_lambda.sh` copies `src/` and `quart_app.py` only).
