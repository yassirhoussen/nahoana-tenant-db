import time

from src.core.base_dao import BaseDAO
from src.models.tenant.auth_attempt import AuthAttempt
from src.services.dynamodb_service import update_item


class AuthAttemptDAO(BaseDAO):
    model_cls = AuthAttempt
    requires_tenant = False  # platform table

    @classmethod
    def hit(cls, scope, subject, window_seconds):
        """
        Count one attempt in the current fixed window and return the new count.
        Atomic (UpdateItem ADD), so concurrent attempts can't undercount.
        """
        now = int(time.time())
        window = now // window_seconds
        bucket = f"{scope}#{subject}#{window}"
        attrs = update_item(
            AuthAttempt, {"bucket": bucket}, "ADD #c :one SET #t = :ttl",
            values={":one": 1, ":ttl": (window + 2) * window_seconds},
            names={"#c": "count", "#t": "ttl"}, return_values="UPDATED_NEW",
        )
        return int(attrs["count"])

    @classmethod
    def release(cls, scope, subject, window_seconds):
        """Take back one `hit` in the current window (the action it guarded failed, so a retry must be allowed)."""
        window = int(time.time()) // window_seconds
        update_item(AuthAttempt, {"bucket": f"{scope}#{subject}#{window}"}, "ADD #c :minus",
                    values={":minus": -1}, names={"#c": "count"}, return_values="NONE")

    @classmethod
    def retry_after(cls, window_seconds):
        """Seconds until the current window ends."""
        return window_seconds - (int(time.time()) % window_seconds)
