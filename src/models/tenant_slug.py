from datetime import datetime

from src.models.base_model import BaseModel


class TenantSlug(BaseModel):
    """
    Claim on a tenant slug (the public name in the console URL /t/<slug>/...).
    One row per slug, written with a condition so two tenants can never hold
    the same slug. Platform table: read before any tenant is known.
    """

    base_table_name = "TenantSlugs"
    tenant_scoped = False
    key_schema = [{"AttributeName": "slug", "KeyType": "HASH"}]
    attribute_definitions = [{"AttributeName": "slug", "AttributeType": "S"}]
    global_secondary_indexes = None
    provisioned_throughput = None

    def __init__(self, slug, tenant_id, created_at=None):
        self.slug = slug
        self.tenant_id = tenant_id
        self.created_at = created_at or datetime.now().isoformat()

    def to_dict(self):
        return {"slug": self.slug, "tenant_id": self.tenant_id, "created_at": self.created_at}

    @classmethod
    def from_dict(cls, data):
        return cls(slug=data.get("slug"), tenant_id=data.get("tenant_id"), created_at=data.get("created_at"))
