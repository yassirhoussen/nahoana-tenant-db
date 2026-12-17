#!/usr/bin/env python3
"""
Run the end-to-end scenarios against a deployed function (the test Lambda) and record every request and answer.

    # 1. create the tenants and their users (these ask you to confirm; see scripts/e2e/tenants.py)
    python3 scripts/e2e/tenants.py
    python3 scripts/provision_all.py --env-file .env.test --tenants-file deploy/tenants/e2e.json deploy/tenants/e2e.keys.json

    # 2. run every scenario for the three tenants
    python3 scripts/e2e/run.py --all

    # or one tenant, or some phases only (a later phase needs the earlier ones: --resume <the earlier run's folder>)
    python3 scripts/e2e/run.py --tenant bakery
    python3 scripts/e2e/run.py --tenant bakery --phases 01-04
    python3 scripts/e2e/run.py --tenant bakery --phases 05-09 --resume e2e-output/latest

Reads the tenant's keys from .tenant-keys/test/<tenant>.txt (written by provision_all.py; never printed or recorded)
and the function URL from postman/nahoana-tenant-db.environment.json (override with --base-url).
Writes e2e-output/<run>/<tenant>/ (git-ignored): transcript.jsonl, report.md, one .http file per phase and
http-client.env.json: open the .http files with the VS Code extension httpYac (docs/HOWTO/HOWTO_E2E_SCENARIOS.md).
Exit code 1 when any step did not come back as expected.
"""
import argparse
import json
import os
import sys
from datetime import datetime

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)

from scripts.e2e.data import DATA                                     # noqa: E402
from scripts.e2e.engine import HttpTransport, Run, StepFailed         # noqa: E402
from scripts.e2e.scenarios import PHASES, State                        # noqa: E402
from scripts.e2e.tenants import TENANTS                                # noqa: E402

TENANT_IDS = ("bakery", "clothing", "brewery")
DEFAULT_KEYS_DIR = os.path.join(REPO, ".tenant-keys", "test")
TEMPLATE_ENV = os.path.join(REPO, "postman", "nahoana-tenant-db.environment.json")


def read_keys(tenant, keys_dir):
    """{'admin': ..., 'ecom': ...} from the keys file: the last non-revoked key of each scope."""
    path = os.path.join(keys_dir, f"{tenant}.txt")
    if not os.path.exists(path):
        raise SystemExit(f"No keys file for '{tenant}' ({os.path.relpath(path, REPO)}). Create the tenants first (see the top of this file).")
    keys = {}
    with open(path) as fh:
        for line in fh:
            if line.startswith("#") or not line.strip():
                continue
            parts = line.rstrip("\n").split("\t")
            if len(parts) >= 4:
                keys[parts[0]] = parts[3]
    for scope in ("admin", "ecom"):
        if scope not in keys:
            raise SystemExit(f"'{tenant}' has no {scope} key in its keys file.")
    return keys


def read_env_value(path, name):
    for line in open(path):
        line = line.strip()
        if line.startswith(name + "="):
            return line.partition("=")[2].strip().strip('"').strip("'")
    return None


def read_staff(tenant, keys_dir):
    """{'owner': (slug, username, password), ...} from the passwords file scripts/e2e/set_passwords.py wrote, or {}."""
    path = os.path.join(keys_dir, f"{tenant}-e2e-passwords.txt")
    if not os.path.exists(path):
        return {}
    slug = next(t["slug"] for t in TENANTS if t["tenant_id"] == tenant)
    passwords = {}
    for line in open(path):
        if line.strip() and not line.startswith("#"):
            user, _, password = line.rstrip("\n").partition("\t")
            passwords[user] = password
    return {role: (slug, f"{tenant}-{role}", passwords[f"{tenant}-{role}"]) for role in ("owner", "manager", "viewer") if f"{tenant}-{role}" in passwords}


def default_base_url():
    """TEST_FUNCTION_URL from .env.test when set, else base_url of the Postman environment template."""
    from_env = read_env_value(".env.test", "TEST_FUNCTION_URL") if os.path.exists(".env.test") else None
    if from_env:
        return from_env.rstrip("/")
    with open(TEMPLATE_ENV) as fh:
        for item in json.load(fh)["values"]:
            if item["key"] == "base_url":
                return item["value"]
    raise SystemExit("No base_url found: pass --base-url")


def parse_phases(text):
    wanted = []
    for part in text.split(","):
        if "-" in part:
            lo, hi = part.split("-")
            wanted += [f"{n:02d}" for n in range(int(lo), int(hi) + 1)]
        else:
            wanted.append(f"{int(part):02d}")
    return wanted


def run_tenant(tenant, base_url, keys, transport, out_dir, phases=None, resume_dir=None, quiet=False, staff=None):
    """Run the phases for one tenant; returns the Run (steps, counts). `keys` has admin, ecom and other."""
    spec = json.loads(json.dumps({k: v for k, v in DATA[tenant].items() if k != "markets"}))   # a copy without the lambda
    spec["markets"] = DATA[tenant]["markets"]
    state = State()
    run = Run(tenant, base_url, keys, transport, out_dir=out_dir, quiet=quiet)
    run.staff = staff or {}
    if resume_dir:
        saved = os.path.join(resume_dir, tenant, "state.json")
        if not os.path.exists(saved):
            raise SystemExit(f"Nothing to resume at {saved}")
        memory = json.load(open(saved))
        state.update(memory["state"])
        run.vars.update(memory["vars"])
        spec["features"] = memory["features"]
    try:
        for phase_id, function in PHASES:
            if phases and phase_id not in phases:
                continue
            function(run, spec, state)
    except StepFailed as stop:
        print(f"\nSTOPPED: {stop}", file=sys.stderr)
    if out_dir:
        run.write()
        with open(os.path.join(out_dir, "state.json"), "w") as fh:
            json.dump({"state": state, "vars": run.vars, "features": spec.get("features", {})}, fh, indent=1, default=str)
    return run


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tenant", choices=TENANT_IDS, help="one tenant")
    parser.add_argument("--all", action="store_true", help="all three tenants, one after the other")
    parser.add_argument("--phases", help="e.g. 01-04 or 02,05 (default: all)")
    parser.add_argument("--resume", metavar="DIR", help="start from the saved state of an earlier run folder (e2e-output/<run> or e2e-output/latest)")
    parser.add_argument("--base-url", help="the function URL (default: the test Lambda in the Postman environment template)")
    parser.add_argument("--keys-dir", default=DEFAULT_KEYS_DIR)
    parser.add_argument("--env-file", default=os.path.join(REPO, ".env.test"), help="where X_API_KEY_CONSOLE is read (staff phase only)")
    parser.add_argument("--out", default=os.path.join(REPO, "e2e-output"))
    args = parser.parse_args(argv)
    if not args.tenant and not args.all:
        parser.error("give --tenant <name> or --all")
    tenants = list(TENANT_IDS) if args.all else [args.tenant]
    base_url = args.base_url or default_base_url()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    root = os.path.join(args.out, stamp)
    phases = parse_phases(args.phases) if args.phases else None
    resume = os.path.realpath(args.resume) if args.resume else None
    console_key = {"console": read_env_value(args.env_file, "X_API_KEY_CONSOLE")} if os.path.exists(args.env_file) and read_env_value(args.env_file, "X_API_KEY_CONSOLE") else {}
    print(f"Target {base_url}\nOutput {os.path.relpath(root, REPO)}" + ("" if console_key else "\nNo console key in the env file: the staff phase is skipped"))
    total_failed = 0
    summary = []
    for tenant in tenants:
        keys = dict(read_keys(tenant, args.keys_dir))
        other = TENANT_IDS[(TENANT_IDS.index(tenant) + 1) % len(TENANT_IDS)]
        keys["other"] = read_keys(other, args.keys_dir)["admin"]
        keys.update(console_key)
        run = run_tenant(tenant, base_url, keys, HttpTransport(base_url), os.path.join(root, tenant), phases, resume, staff=read_staff(tenant, args.keys_dir))
        total, passed, failed = run.counts()
        total_failed += len(failed)
        summary.append((tenant, total, passed, len(failed)))
        print(f"\n{tenant}: {passed}/{total} as expected" + (f", {len(failed)} NOT as expected: see {os.path.relpath(root, REPO)}/{tenant}/report.md" if failed else ""))
    latest = os.path.join(args.out, "latest")
    try:
        if os.path.islink(latest):
            os.unlink(latest)
        os.symlink(os.path.basename(root), latest)
    except OSError:
        pass
    with open(os.path.join(root, "index.md"), "w") as fh:
        fh.write("# Scenario run " + stamp + "\n\n| tenant | steps | as expected | not as expected |\n|---|---|---|---|\n")
        for tenant, total, passed, bad in summary:
            fh.write(f"| [{tenant}]({tenant}/report.md) | {total} | {passed} | {bad} |\n")
    return 1 if total_failed else 0


if __name__ == "__main__":
    sys.exit(main())
