"""
Structured JSON logs, one object per line, tagged with the tenant (Phase 6, docs/MULTI_TENANCY_ROADMAP.md).

Every line carries `tenant_id` (from the tenant context; "-" outside a tenant request), `api_scope`
and `request_id`, so CloudWatch Logs Insights can filter one tenant's traffic:

    fields @timestamp, level, message | filter tenant_id = "alpha" and level = "ERROR"

    install()                      # once, at start-up (quart_app.py)
    begin_request(request_id, ...) # per request (before_request); the id is echoed as X-Request-Id

Keys and tokens never reach a log line: the formatter masks tenant API keys (`nk_<scope>_...`),
`Bearer <token>` and the value of `X-API-KEY` / `X-Order-Token` / `X-Pay-Link-Token` before writing,
whatever the caller logged.
"""
import json
import logging
import re
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone

from src.utils.tenant_context import get_current_tenant_or_none

_request_id: ContextVar = ContextVar("request_id", default="-")
_api_scope: ContextVar = ContextVar("api_scope", default="-")

_SECRETS = (
    (re.compile(r"nk_[a-z]+_[A-Za-z0-9_-]{16,}"), "nk_[hidden]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"), r"\1[hidden]"),
    (re.compile(r"(?i)((?:x-api-key|x-order-token|x-pay-link-token)['\"]?\s*[:=]\s*['\"]?)[^\s,'\"}]+"), r"\1[hidden]"),
)


def new_request_id():
    return uuid.uuid4().hex[:16]


def begin_request(request_id=None, api_scope="-"):
    """Start a request's log context; returns the request id in use."""
    request_id = request_id or new_request_id()
    _request_id.set(request_id)
    _api_scope.set(api_scope or "-")
    return request_id


def set_scope(api_scope):
    _api_scope.set(api_scope or "-")


def current_request_id():
    return _request_id.get()


def mask_secrets(text):
    for pattern, replacement in _SECRETS:
        text = pattern.sub(replacement, text)
    return text


class TenantLogFilter(logging.Filter):
    """Adds tenant_id, api_scope and request_id to every record."""

    def filter(self, record):
        tenant = get_current_tenant_or_none()
        record.tenant_id = getattr(tenant, "tenant_id", None) or "-"
        record.api_scope = _api_scope.get()
        record.request_id = _request_id.get()
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record):
        entry = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": mask_secrets(record.getMessage()),
            "tenant_id": getattr(record, "tenant_id", "-"),
            "api_scope": getattr(record, "api_scope", "-"),
            "request_id": getattr(record, "request_id", "-"),
        }
        if record.exc_info:
            entry["exception"] = mask_secrets(self.formatException(record.exc_info))
        return json.dumps(entry, default=str)


def install(root=None, json_logs=True):
    """Tag every record with the tenant context and (json_logs) write it as JSON. Idempotent."""
    root = root or logging.getLogger()
    if not root.handlers:
        root.addHandler(logging.StreamHandler())
    for handler in root.handlers:
        if not any(isinstance(f, TenantLogFilter) for f in handler.filters):
            handler.addFilter(TenantLogFilter())
        if json_logs:
            handler.setFormatter(JsonFormatter())
    return root
