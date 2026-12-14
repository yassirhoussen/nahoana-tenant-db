from src.models.base_model import BaseModel


class AuthAttempt(BaseModel):
    """
    Fixed-window counter for rate limits (per-IP login, per tenant+email
    forgot/reset). One row per bucket (e.g. "ip#1.2.3.4#<window>"); `count` is
    incremented atomically, `ttl` removes the row after the window. Platform table.
    """

    base_table_name = "AuthAttempts"
    tenant_scoped = False
    key_schema = [{"AttributeName": "bucket", "KeyType": "HASH"}]
    attribute_definitions = [{"AttributeName": "bucket", "AttributeType": "S"}]
    global_secondary_indexes = None
    provisioned_throughput = None
    ttl_attribute = "ttl"

    def __init__(self, bucket, count=0, ttl=None):
        self.bucket = bucket
        self.count = int(count or 0)
        self.ttl = ttl

    def to_dict(self):
        return {"bucket": self.bucket, "count": self.count, "ttl": self.ttl}

    @classmethod
    def from_dict(cls, data):
        return cls(bucket=data.get("bucket"), count=data.get("count", 0), ttl=data.get("ttl"))
