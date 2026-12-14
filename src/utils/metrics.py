"""
Per-tenant CloudWatch metrics in Embedded Metric Format (Phase 6).

`emit()` writes one JSON line to stdout. In Lambda, stdout goes to CloudWatch Logs, which turns a line
with an `_aws` block into metrics: no API call, no latency, no IAM. Every metric gets two dimension
sets, `TenantId` (one tenant's numbers) and none (all tenants together, for platform alarms).

    metrics.emit("OrdersCreated")                      # tenant from the request context
    metrics.emit("Latency", 83, "Milliseconds")

Names in use: Requests, Errors (5xx), Latency, RateLimited, OrdersCreated, PaymentsCreated, EmailsSent,
EmailsFailed, EmailsCapped, TenantMismatch (any value is critical). Alarm definitions:
deploy/cloudwatch/alarms.yaml.
"""
import json
import sys
import time

from src.utils.tenant_context import get_current_tenant_or_none

NAMESPACE = "Nahoana/TenantDb"
PLATFORM = "platform"

# Where lines go. Tests replace it to read them back.
_sink = sys.stdout


def set_sink(sink):
    global _sink
    previous, _sink = _sink, sink
    return previous


def emit(name, value=1, unit="Count", tenant_id=None):
    """Record one metric value for `tenant_id` (default: the current tenant, else 'platform'). Never raises."""
    try:
        if tenant_id is None:
            tenant = get_current_tenant_or_none()
            tenant_id = getattr(tenant, "tenant_id", None) or PLATFORM
        line = {
            "_aws": {
                "Timestamp": int(time.time() * 1000),
                "CloudWatchMetrics": [{
                    "Namespace": NAMESPACE,
                    "Dimensions": [["TenantId"], []],
                    "Metrics": [{"Name": name, "Unit": unit}],
                }],
            },
            "TenantId": tenant_id,
            name: value,
        }
        _sink.write(json.dumps(line) + "\n")
        _sink.flush()
    except Exception:  # a metric must never break a request
        pass
