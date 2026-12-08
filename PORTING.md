# Porting log: sw-db-lambda → nahoana-tenant-db

This repo was seeded from Sweet Vanilla's `sw-db-lambda` at commit
**`e180593`** (2026-12-07, "Merge pull request #30 …
fix/atomic-duplicate-transaction"). `sw-db-lambda` keeps changing
independently. This file records its later commits and what was done with
each, so fixes are ported deliberately and nothing is missed.

Do not edit `sw-db-lambda` from this repo.

## How to check for new upstream commits

```bash
git -C ../../sweet-vanilla-workspace/sw-db-lambda log --oneline e180593..main
```

For each commit, decide **port**, **skip** (Sweet Vanilla-specific), or
**adapt** (port with changes for multi-tenancy), and add a row below. When
porting, apply the change by hand or with
`git -C <sw-db-lambda> format-patch -1 <sha>` and `git am -3`, then run the
seeded tests.

## Log

| sw-db-lambda commit | Date | Summary | Decision | Ported in |
|---|---|---|---|---|
| _(none yet; seeded at `e180593`)_ | | | | |

## Fixes made here first (candidates to offer back to sw-db-lambda)

Not applied to `sw-db-lambda` from this repo; listed so its owner can port them.

| Date | Fix | Where here |
|---|---|---|
| 2026-12-07 | Email HTML escaping: customer text (names, inquiry message, delivery note, customizations, payment notes) and links were inserted into HTML unescaped in every template. Now escaped with `escape_html`; plain text unchanged. | `src/utils/html_text.py`, `src/email_template/*`, `tests/test_email_escaping.py` (Phase 2 record 2.D20) |
| 2026-12-07 | Staff auth emails: OTP and password-reset emails get an HTML body; OTP generated with `secrets` instead of `random`; the OTP, reset code, reset link and the verify-OTP request body are no longer written to debug logs; reset links URL-encode the email (a `+` in an address broke the link). | `src/email_template/OTP.py`, `password_reset.py`, `src/handlers/user_management.py` |
