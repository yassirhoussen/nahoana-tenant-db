"""
API_CONTRACT_V2.md is generated from the code and its recorded examples (offline, no AWS):

    python3 tests/test_api_contract_v2.py

It fails when the file on disk is not what `scripts/build_contract.py` produces now (a route, role, field or limit changed and
the contract was not rebuilt), when the document version at the top and the newest row of the version table disagree, or
when a credential-looking value reached the recorded examples.
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
os.environ.setdefault("ENVIRONMENT", "development")

import build_contract  # noqa: E402

DOC = open(os.path.join(ROOT, "API_CONTRACT_V2.md")).read()


def check_in_step_with_code():
    fresh = build_contract.build()
    assert DOC == fresh, "API_CONTRACT_V2.md is out of date: run `python3 scripts/build_contract.py`, review the diff, add a version row in docs/contract_v2/overview.md"
    print("PASS API_CONTRACT_V2.md is exactly what the code and its notes produce")


def check_version_control():
    head = re.search(r"\*\*Document version: `(V2-\d+\.\d+\.\d+)`\*\*", DOC)
    rows = re.findall(r"^\| (V2-\d+\.\d+\.\d+) \|", DOC, re.M)
    assert head and rows, "the version header and the version table are required"
    assert head.group(1) == rows[0], f"header says {head.group(1)} but the newest row is {rows[0]}"
    assert len(rows) == len(set(rows)), "a version appears twice"
    print(f"PASS version control: {head.group(1)} ({len(rows)} row(s))")


def check_no_secrets():
    assert not re.search(r"nk_(admin|ecom|platform|console)_[A-Za-z0-9_-]{20,}", DOC), "an API key reached the contract"
    assert "Bearer ey" not in DOC and not re.search(r"Bearer [A-Za-z0-9_-]{30,}", DOC), "a bearer token reached the contract"
    print("PASS no credentials in the contract or its examples")


def check_every_route_is_described():
    import quart_app
    shown = set(re.findall(r"^### (GET|POST|PUT|PATCH|DELETE) `(/[^`]*)`", DOC, re.M))
    aliases = set(re.findall(r"`(/api/[^`]+)`", " ".join(re.findall(r"\*\*Same view also at:\*\* (.*)", DOC))))
    missing = []
    for rule in quart_app.app.url_map.iter_rules():
        if not (rule.rule.startswith("/api") or rule.rule == "/") or re.match(r"^/api/v\d+/", rule.rule) or rule.rule.startswith("/static"):
            continue
        for method in rule.methods - {"HEAD", "OPTIONS"}:
            if (method, rule.rule) not in shown and rule.rule not in aliases:
                missing.append((method, rule.rule))
    assert not missing, f"routes with no entry in API_CONTRACT_V2.md: {missing[:10]}"
    print("PASS every mounted route has an entry (as a section or as an alias of one)")


if __name__ == "__main__":
    check_in_step_with_code()
    check_version_control()
    check_no_secrets()
    check_every_route_is_described()
    print("\nAll API contract V2 checks passed.")
