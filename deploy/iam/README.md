# IAM policies for the two functions (Phase 3 record 3.4, 3.D8)

> **Where they go:** an **inline policy on the function's execution role**
> (Lambda → function → Configuration → Permissions → click the role name →
> IAM → Add permissions → Create inline policy → JSON). **Not** the
> function's *resource-based policy* on the same page: that one only says
> who may invoke the function, accepts only `lambda:*` actions and requires
> a `Principal`. These policies have no `Principal` and must not get one
> (2026-12-08: pasting them into the resource-based policy fails with a
> policy error).

Inline policy `nh-tenant-db-access` on each function's execution role, next
to the console-created CloudWatch Logs policy. Templates only: the account
ID, region and sender are filled in at apply time from the git-ignored
`.deploy.env` and never committed.

| File | Role | DynamoDB | SES |
|---|---|---|---|
| `test-role-policy.json` | test function | `nh_test_*` tables and indexes only | `SendEmail` as `SES_SHARED_SENDER` only; read-only `ssm:GetParameter` on the test gateway-token prefix, `kms:Decrypt` via SSM |
| `prod-role-policy.json` | prod function | `nh_*` tables and indexes, explicit **deny** on `nh_test_*` | same; read-only `ssm:GetParameter` on the prod gateway-token prefix only |
| `operator-test-policy.json` | the IAM user running the scripts locally (`provision_tenant.py`, `tenant_keys.py`, `tenant_settings.py`) | read/write `nh_test_*` only; no `CreateTable` (tables come from `POST /api/platform/setup-db`) | none |

Neither grants any table outside `nh_` (Sweet Vanilla's tables are
unprefixed), nor any other SES identity (never Sweet Vanilla's sender).

Actions are exactly what the code calls (`dynamodb_service.py`,
`db_setup.py`, `email_service.py`): `GetItem`, `PutItem` (also covers
`TransactWriteItems` with puts), `DeleteItem`, `Query`, `Scan`,
`BatchGetItem`, `DescribeTable`, `CreateTable`, `UpdateTable`; `UpdateItem` (atomic counters:
login lockout, rate limits, OTP attempts), `UpdateTimeToLive` and `DescribeTimeToLive` (TTL on the
`StaffSessions`, `AuthAttempts`, `PlatformAuditEvents` and `AuditEvents` tables, enabled by `setup-db`; added in Phase 4, 2026-12-09, so
the policies already applied to the two roles must be re-applied); `ses:SendEmail`.
A new AWS call in the code needs its action added here first.

**A tenant with its own sender** (`settings.email.sender`, verified with
`scripts/tenant_settings.py verify-sender`) needs its identity ARN added to
the SES statement of both roles.

Applying needs `iam:PutRolePolicy` on the two roles (and `iam:PutUserPolicy`
for the operator policy). The local user used so far doesn't have it
(2026-12-08): an account admin applies them, in the console (IAM → Roles →
the role → Add permissions → Create inline policy → JSON) or with:

```bash
set -a; . ./.deploy.env; set +a
export ACCOUNT_ID="$AWS_ACCOUNT_ID" REGION="$AWS_REGION" SES_SHARED_SENDER=<sender>
export SSM_PREFIX=<name prefix of this environment, from deploy/ssm-parameters.local.md>   # e.g. /<prefix>, starts with a slash
export KMS_KEY_ARN=<key that encrypts the gateway tokens>   # the aws/ssm key's ARN, or the customer-managed key (owner decision pending)
envsubst < deploy/iam/test-role-policy.json > /tmp/p.json
aws iam put-role-policy --role-name <test role name> --policy-name nh-tenant-db-access --policy-document file:///tmp/p.json
```

**Gateway tokens (SSM Parameter Store).** Both function roles may read (`ssm:GetParameter`) the SecureStrings under their **own** environment's prefix only
(`parameter${SSM_PREFIX}/*`: the test role never sees prod's, the prod role never sees test's) and `kms:Decrypt` through SSM on `KMS_KEY_ARN`.
The prefixes are not in git: see the git-ignored `deploy/ssm-parameters.local.md`. No code reads the parameters yet (the console and the storefront do,
with their own roles); the grant is in place so the backend can, without a policy change. Re-apply both policies after pulling this change.
