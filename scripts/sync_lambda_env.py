#!/usr/bin/env python3
"""Sync a local .env file against a Lambda function's environment variables.

Called by build_lambda.sh — not meant to be invoked directly, but safe to run
standalone: `python3 scripts/sync_lambda_env.py <mode> <function_name> <region> <env_path>`

Modes:
  push          Merge .env into Lambda's env vars. Local values win on conflict;
                keys that only exist on Lambda are left untouched (never clobbered).
  add-missing   Only add keys that exist in .env but are missing on Lambda. They
                are added with an EMPTY placeholder value, not the local value —
                this lets you sync the *shape* of the config without pushing
                secrets blind. Existing remote values are never touched.
  diff          Walk every key that differs between .env and Lambda and prompt,
                per key, which value to keep — local, remote, or a brand-new
                value typed at the console (written to BOTH .env and Lambda).
                Nothing is written until the final confirmation.
"""
import json
import os
import subprocess
import sys


def load_local_env(path):
    env = {}
    if not os.path.exists(path):
        return env
    with open(path) as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            env[key.strip()] = value.strip()
    return env


def load_remote_env(function_name, region):
    out = subprocess.check_output([
        "aws", "lambda", "get-function-configuration",
        "--function-name", function_name,
        "--region", region,
        "--output", "json",
    ])
    data = json.loads(out)
    return dict(data.get("Environment", {}).get("Variables", {}) or {})


def apply_remote_env(function_name, region, env):
    tmp_path = "/tmp/_lambda_env_payload.json"
    with open(tmp_path, "w") as f:
        json.dump({"Variables": env}, f)

    subprocess.check_call([
        "aws", "lambda", "update-function-configuration",
        "--function-name", function_name,
        "--region", region,
        "--environment", f"file://{tmp_path}",
        "--output", "text",
        "--query", "FunctionArn",
    ])

    print("⏳ Waiting for configuration update to complete...")
    subprocess.check_call([
        "aws", "lambda", "wait", "function-updated",
        "--function-name", function_name,
        "--region", region,
    ])
    os.remove(tmp_path)


def mode_push(local, remote):
    merged = dict(remote)
    merged.update(local)
    return merged


def mode_add_missing(local, remote):
    merged = dict(remote)
    for key in local:
        if key not in merged:
            merged[key] = ""
    return merged


def mode_diff(local, remote):
    """Returns (merged_remote, local_updates, remote_changed, local_changed).

    local_updates is a dict of key -> value that should be written back into
    the local .env file (only populated when the user types a new value).
    """
    keys = sorted(set(local) | set(remote))
    merged = dict(remote)
    local_updates = {}
    remote_changed = False
    local_changed = False

    print("\n--- Env diff (.env vs Lambda) ---")
    diffs = [k for k in keys if local.get(k) != remote.get(k)]

    if not diffs:
        print("No differences — Lambda already matches .env.")
        return merged, local_updates, False, False

    for key in diffs:
        local_value = local.get(key)
        remote_value = remote.get(key)
        print(f"\nKey: {key}")
        print(f"  local:  {local_value!r}")
        print(f"  remote: {remote_value!r}")

        if local_value is None:
            choice = input(
                "  Only on Lambda. Keep remote (r), delete from Lambda (d), "
                "or enter a new value for both (e)? [r]: "
            ).strip().lower() or "r"
            if choice == "d":
                merged.pop(key, None)
                remote_changed = True
            elif choice == "e":
                new_value = input(f"  New value for {key}: ")
                merged[key] = new_value
                local_updates[key] = new_value
                remote_changed = True
                local_changed = True
        elif remote_value is None:
            choice = input(
                "  Only in .env. Add to Lambda (a), skip (s), "
                "or enter a new value for both (e)? [a]: "
            ).strip().lower() or "a"
            if choice == "a":
                merged[key] = local_value
                remote_changed = True
            elif choice == "e":
                new_value = input(f"  New value for {key}: ")
                merged[key] = new_value
                local_updates[key] = new_value
                remote_changed = True
                local_changed = True
        else:
            choice = input(
                "  Keep local (l), keep remote (r), skip (s), "
                "or enter a new value for both (e)? [l]: "
            ).strip().lower() or "l"
            if choice == "l":
                merged[key] = local_value
                remote_changed = True
            elif choice == "e":
                new_value = input(f"  New value for {key}: ")
                merged[key] = new_value
                local_updates[key] = new_value
                remote_changed = True
                local_changed = True
            # "r" / "s" both mean: leave remote value as-is (no-op)

    return merged, local_updates, remote_changed, local_changed


def write_local_env_updates(path, updates):
    """Patches KEY=value lines in an existing .env file in place, preserving
    comments/ordering/blank lines. Keys not already present are appended."""
    if not updates:
        return

    with open(path) as f:
        lines = f.readlines()

    seen = set()
    new_lines = []
    for line in lines:
        stripped = line.rstrip("\n")
        if "=" in stripped and not stripped.strip().startswith("#"):
            key = stripped.split("=", 1)[0].strip()
            if key in updates:
                new_lines.append(f"{key}={updates[key]}\n")
                seen.add(key)
                continue
        new_lines.append(line)

    remaining = [k for k in updates if k not in seen]
    if remaining:
        if new_lines and new_lines[-1].strip() != "":
            new_lines.append("\n")
        new_lines.append("# Added via --env_action diff\n")
        for key in remaining:
            new_lines.append(f"{key}={updates[key]}\n")

    with open(path, "w") as f:
        f.writelines(new_lines)


def main():
    if len(sys.argv) != 5:
        print("Usage: sync_lambda_env.py <push|add-missing|diff> <function_name> <region> <env_path>", file=sys.stderr)
        sys.exit(1)

    mode, function_name, region, env_path = sys.argv[1:5]

    local = load_local_env(env_path)
    remote = load_remote_env(function_name, region)

    if mode == "push":
        merged = mode_push(local, remote)
        if merged == remote:
            print("✅ Lambda env already matches .env — nothing to push.")
            return
        apply_remote_env(function_name, region, merged)
        print("✅ Pushed .env to Lambda (remote-only keys preserved).")

    elif mode == "add-missing":
        merged = mode_add_missing(local, remote)
        if merged == remote:
            print("✅ No missing keys — nothing to add.")
            return
        added = sorted(set(merged) - set(remote))
        apply_remote_env(function_name, region, merged)
        print(f"✅ Added {len(added)} missing key(s) with empty placeholder values: {', '.join(added)}")

    elif mode == "diff":
        merged, local_updates, remote_changed, local_changed = mode_diff(local, remote)
        if not remote_changed and not local_changed:
            print("\nNo changes selected — nothing written.")
            return

        print("\nPending changes:")
        if remote_changed:
            print("  - Lambda environment variables will be updated.")
        if local_changed:
            print(f"  - {env_path} will be updated for: {', '.join(sorted(local_updates))}")

        confirm = input("\nApply these changes? [y/N]: ").strip().lower()
        if confirm == "y":
            if remote_changed:
                apply_remote_env(function_name, region, merged)
            if local_changed:
                write_local_env_updates(env_path, local_updates)
            print("✅ Applied.")
        else:
            print("Aborted — no changes applied.")

    else:
        print(f"❌ Unknown env sync mode: {mode}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
