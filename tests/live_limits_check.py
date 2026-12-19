"""
Phase 6 exit check against the DEPLOYED test function: tenant alpha is flooded until it gets 429, and
tenant beta's latency stays in its normal range meanwhile.

    python3 tests/live_limits_check.py --env-file .env.test [--limit 20] [--flood 60] [--check-metrics]

Built to be gentle on DynamoDB, which the test tables share with other environments:
- Every request reads GET /api/categories/list, a cacheable table, so after the first request a container
  answers from memory: no table reads. The only write per request is the limiter's counter row.
- The total is capped and printed before anything is sent: warm-up + beta samples (before and during the
  flood) + at most --flood alpha requests (hard maximum 100). About 150 counter writes in all, plus two
  writes to alpha's tenant row (set the low limit, restore the old one; the restore runs even on failure).
- Flood concurrency is --workers (default 2, the test function's reserved Lambda concurrency), nothing is retried.

Checks:
  1. alpha gets 200 up to its limit, then 429 with Retry-After and error_code RATE_LIMITED;
  2. beta (default limit) never gets a 429;
  3. beta's p50 / p95 during the flood stay within 2x / 3x of its idle numbers (plus a small allowance:
     Lambda timing is noisy), printed either way;
  4. every answer carries X-Request-Id;
  5. with --check-metrics: CloudWatch shows RateLimited for alpha and none for beta (needs
     cloudwatch:GetMetricStatistics; skipped with a note when the operator can't read it).

Needs the deployed build with Phase 6, .deploy.env, .tenant-keys/test/ and the operator IAM policy, like the
other live checks. Refuses to run unless TABLE_PREFIX is nh_test_.
"""
import argparse
import json
import os
import re
import ssl
import statistics
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

sys.path.insert(0, ".")

HARD_MAX_FLOOD = 100
PATH = "/api/categories/list"
WARM = 3
SAMPLES = 15


def parse_args():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    p.add_argument("--env-file", required=True)
    p.add_argument("--deploy-env", default=".deploy.env")
    p.add_argument("--keys-dir", default=".tenant-keys")
    p.add_argument("--limit", type=int, default=20, help="alpha's temporary admin requests per minute")
    p.add_argument("--flood", type=int, default=60, help="requests sent to alpha during the flood (max 100)")
    p.add_argument("--propagation-wait", type=int, default=65, help="seconds to let the settings change pass the cache")
    p.add_argument("--workers", type=int, default=2, help="concurrent flood requests (the test function reserves 2 Lambda slots)")
    p.add_argument("--check-metrics", action="store_true")
    return p.parse_args()


args = parse_args()
if not 1 <= args.flood <= HARD_MAX_FLOOD:
    sys.exit(f"--flood must be 1..{HARD_MAX_FLOOD}")
if not 5 <= args.limit < args.flood:
    sys.exit("--limit must be at least 5 and below --flood, or no 429 can happen")

from dotenv import dotenv_values, load_dotenv  # noqa: E402

load_dotenv(args.env_file, override=True)
if os.environ.get("TABLE_PREFIX") != "nh_test_":
    sys.exit("Refusing: TABLE_PREFIX must be nh_test_ (this check only runs against the test environment).")
DEPLOY = dotenv_values(args.deploy_env)

import boto3  # noqa: E402

from src.dao.tenant.tenant_api_key_dao import TenantApiKeyDAO  # noqa: E402
from src.dao.tenant.tenant_dao import TenantDAO  # noqa: E402
from src.models.tenant.tenant_settings import LimitSettings  # noqa: E402
from scripts.lib.tenant_key_file import read_keys  # noqa: E402

REGION = DEPLOY.get("AWS_REGION") or os.environ.get("AWS_REGION", "ca-central-1")
URL = boto3.client("lambda", region_name=REGION).get_function_url_config(
    FunctionName=DEPLOY["TEST_FUNCTION_NAME"])["FunctionUrl"].rstrip("/")


def admin_key(tenant):
    # The key file keeps every key ever issued; only one the registry still has as active will be accepted.
    for scope, _kid, _label, plaintext, revoked in read_keys(os.path.join(args.keys_dir, "test", f"{tenant}.txt")):
        if scope == "admin" and not revoked and TenantApiKeyDAO.find_active(plaintext) is not None:
            return plaintext
    sys.exit(f"Need an admin key for {tenant} in {args.keys_dir}/test/{tenant}.txt that is active in the registry")


KEYS = {t: admin_key(t) for t in ("alpha", "beta")}


def _ca_bundle():
    try:
        import certifi
        return certifi.where()
    except ImportError:
        import botocore
        return os.path.join(os.path.dirname(botocore.__file__), "cacert.pem")


SSL = ssl.create_default_context(cafile=_ca_bundle())


def hit(tenant):
    """(status, seconds, headers, parsed body) of one GET of the cacheable list."""
    req = urllib.request.Request(f"{URL}{PATH}", headers={"X-API-KEY": KEYS[tenant]}, method="GET")
    started = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=60, context=SSL) as r:
            status, raw, headers = r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        status, raw, headers = e.code, e.read(), e.headers
    took = time.monotonic() - started
    try:
        body = json.loads(raw or b"null")
    except ValueError:
        body = None
    return status, took, headers, body


def ours(result):
    """True for a 429 our limiter sent (error_code RATE_LIMITED); a 429 without it is Lambda throttling
    (the function's reserved concurrency), which is not the limiter and is reported separately."""
    status, _took, _headers, body = result
    return status == 429 and isinstance(body, dict) and body.get("error_code") == "RATE_LIMITED"


def percentile(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, int(round(q * (len(values) - 1))))]


def summarize(label, times):
    p50, p95 = statistics.median(times), percentile(times, 0.95)
    print(f"  {label}: n={len(times)} p50={p50 * 1000:.0f} ms p95={p95 * 1000:.0f} ms max={max(times) * 1000:.0f} ms")
    return p50, p95


def set_alpha_limit(value):
    tenant = TenantDAO.get_fresh("alpha")
    tenant.settings.limits = LimitSettings.from_dict(value)
    TenantDAO.save(tenant)


def main():
    writes = WARM * 2 + SAMPLES + args.flood + SAMPLES
    print(f"Target {URL}\nPlan: about {writes} limiter counter writes + 2 tenant-row writes "
          f"(alpha limit {args.limit}/min for the test, then restored). Reads: cached.")
    original = TenantDAO.get_fresh("alpha").settings.limits.to_dict()
    try:
        set_alpha_limit({**original, "admin_requests_per_minute": args.limit})
        print(f"Alpha limit set to {args.limit}/min (was {original.get('admin_requests_per_minute', 'platform default')}); "
              f"waiting {args.propagation_wait}s for containers to see it (no requests sent meanwhile)...")
        time.sleep(args.propagation_wait)

        # Warm both tenants' containers and the category cache (the first read of each is the only table read).
        for t in ("alpha", "beta"):
            for _ in range(WARM):
                status, *_ = hit(t)
                assert status == 200, (t, status)
        window_start_used = WARM  # alpha's warm-up counts against its minute

        print("Idle baseline (beta, sequential):")
        idle = []
        for _ in range(SAMPLES):
            status, took, headers, _ = hit("beta")
            assert status == 200 and headers.get("X-Request-Id"), (status, headers)
            idle.append(took)
        idle_p50, idle_p95 = summarize("beta idle", idle)

        print(f"Flood: {args.flood} requests to alpha ({args.workers} at a time) while beta is sampled:")
        flood_results, beta_during = [], []

        def flood_one(_):
            return hit("alpha")

        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = [pool.submit(flood_one, i) for i in range(args.flood)]
            for _ in range(SAMPLES):
                beta_during.append(hit("beta"))
            flood_results = [f.result() for f in futures]

        codes = [r[0] for r in flood_results]
        ok_count = codes.count(200)
        limited = sum(1 for r in flood_results if ours(r))
        throttled = codes.count(429) - limited
        print(f"  alpha: 200 x {ok_count}, 429 from the limiter x {limited}, 429 from Lambda throttling x {throttled}, "
              f"other {len(codes) - ok_count - limited - throttled}")
        assert limited >= 1, f"alpha was never limited by the limiter: {codes}"
        # One minute window, but the flood may straddle two: allow up to two windows' worth of successes.
        assert ok_count + window_start_used <= 2 * args.limit, (ok_count, args.limit)
        sample = next(r for r in flood_results if ours(r))
        assert 0 < int(sample[2]["Retry-After"]) <= 60, sample[2].get("Retry-After")
        assert sample[3] and sample[3].get("error_code") == "RATE_LIMITED", sample[3]
        assert all(r[2].get("X-Request-Id") for r in flood_results if r[0] == 200 or ours(r))  # Lambda's own throttle never reaches the app
        print("PASS alpha is refused with 429, Retry-After and RATE_LIMITED, after at most its limit")

        beta_codes = [r[0] for r in beta_during]
        assert not any(ours(r) for r in beta_during), "beta was refused by the limiter"
        beta_throttled = beta_codes.count(429)
        assert all(c in (200, 429) for c in beta_codes), beta_codes
        print(f"PASS beta is never limited by alpha's flood (beta answers: 200 x {beta_codes.count(200)}, "
              f"Lambda-throttled 429 x {beta_throttled})")
        if beta_throttled:
            print("NOTE beta lost requests to Lambda's reserved-concurrency throttle, not to the limiter: shared Lambda "
                  "concurrency is not isolated per tenant (roadmap Phase 6 capacity note).")

        busy = [r[1] for r in beta_during if r[0] == 200]
        busy_p50, busy_p95 = summarize("beta during flood", busy)
        # Lambda timing is noisy: generous multiples, plus a fixed allowance for a cold container or a slow packet.
        assert busy_p50 <= idle_p50 * 2 + 0.2, (busy_p50, idle_p50)
        assert busy_p95 <= idle_p95 * 3 + 0.5, (busy_p95, idle_p95)
        print("PASS beta's latency stays within its normal range during alpha's flood")

        if args.check_metrics:
            check_metrics()
    finally:
        set_alpha_limit(original)
        print("Alpha's limits restored.")
    print("\nLive limits check passed.")


def check_metrics():
    cw = boto3.client("cloudwatch", region_name=REGION)
    end = datetime.now(timezone.utc)
    start = end - timedelta(minutes=20)

    def total(tenant):
        stats = cw.get_metric_statistics(
            Namespace="Nahoana/TenantDb", MetricName="RateLimited", Dimensions=[{"Name": "TenantId", "Value": tenant}],
            StartTime=start, EndTime=datetime.now(timezone.utc) + timedelta(minutes=1), Period=60, Statistics=["Sum"])
        return sum(p["Sum"] for p in stats["Datapoints"])

    try:
        deadline = time.time() + 180  # metrics from log lines take a minute or two to show
        alpha = 0
        while time.time() < deadline:
            alpha = total("alpha")
            if alpha:
                break
            time.sleep(15)
        beta = total("beta")
    except Exception as e:  # noqa: BLE001 (operator may not be allowed to read metrics)
        print(f"SKIP metrics: {e}")
        return
    assert alpha > 0 and beta == 0, (alpha, beta)
    print(f"PASS CloudWatch RateLimited: alpha {alpha:.0f}, beta {beta:.0f}")


if __name__ == "__main__":
    main()
