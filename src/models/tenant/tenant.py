from datetime import datetime

from src.core.base_model import BaseModel
from src.models.tenant.tenant_settings import TenantSettings
from src.core.model_helpers.model_fields import to_iso


class TenantStatus:
    ACTIVE = "active"
    SUSPENDED = "suspended"
    OFFBOARDING = "offboarding"  # exported to the offboarding bucket; keys and staff stopped; records kept until delete_after
    DELETED = "deleted"          # records and keys removed; the registry row stays for audit
    ALL = (ACTIVE, SUSPENDED, OFFBOARDING, DELETED)


class Tenant(BaseModel):
    """
    One business served by this backend (docs/MULTI_TENANCY_ROADMAP.md).

    Platform table: it keeps its own key and needs no tenant context,
    because it is what the tenant context is built from.

    - tenant_id: the partition key of the tenant's records in every shared
      tenant table (Phase 3 record 3.8). Validated by validate_tenant_id()
      (src/utils/tenant_ids.py), immutable after provisioning.
    - settings: per-tenant business settings (moved here from env in Phase 2).
    - legacy_token_secret: sign links with the raw master secret (Sweet
      Vanilla only, Phase 10). Used from Phase 2.
    """

    base_table_name = "Tenants"
    tenant_scoped = False
    key_schema = [{"AttributeName": "tenant_id", "KeyType": "HASH"}]
    attribute_definitions = [{"AttributeName": "tenant_id", "AttributeType": "S"}]
    global_secondary_indexes = None
    provisioned_throughput = None

    def __init__(
        self,
        tenant_id,
        name,
        status=TenantStatus.ACTIVE,
        settings=None,
        legacy_token_secret=False,
        created_at=None,
        updated_at=None,
        slug=None,
        config_version=1,
        data_versions=None,
        offboarded_at=None,
        delete_after=None,
        export_location=None,
        deleted_at=None,
    ):
        self.tenant_id = tenant_id
        # The public name in the console URL (/t/<slug>/...); defaults to the
        # tenant_id. Unique across tenants (TenantSlugs table, Phase 4 record 4.18).
        self.slug = slug or tenant_id
        # Bumped on every save of the tenant (settings, status, ...), so a
        # consumer can tell when its copy of the settings is stale.
        self.config_version = int(config_version or 1)
        # table -> a counter bumped by every write to that cached tenant table (CACHE VERSION_STAMP): how a
        # container tells another container wrote. Only TenantDAO.bump_data_version changes it.
        self.data_versions = {k: int(v) for k, v in (data_versions or {}).items()}
        # Offboarding (Phase 7): when it started, the earliest day its records may be deleted (retention), where the
        # export was written (s3://bucket/prefix/), and when the records were deleted.
        self.offboarded_at = offboarded_at
        self.delete_after = delete_after
        self.export_location = export_location
        self.deleted_at = deleted_at
        self.name = name
        self.status = status
        # Business settings: a TenantSettings object (src/models/tenant/tenant_settings.py).
        # A plain dict (e.g. from a script or a test) is converted.
        if isinstance(settings, TenantSettings):
            self.settings = settings
        else:
            self.settings = TenantSettings.from_dict(settings or {})
        self.legacy_token_secret = bool(legacy_token_secret)
        self.created_at = created_at or datetime.now().isoformat()
        self.updated_at = updated_at

    @property
    def is_active(self):
        return self.status == TenantStatus.ACTIVE

    def to_dict(self):
        return {
            "tenant_id": self.tenant_id,
            "slug": self.slug,
            "config_version": self.config_version,
            "data_versions": dict(self.data_versions),
            "name": self.name,
            "status": self.status,
            "settings": self.settings.to_dict(),
            "legacy_token_secret": self.legacy_token_secret,
            "offboarded_at": to_iso(self.offboarded_at),
            "delete_after": to_iso(self.delete_after),
            "export_location": self.export_location,
            "deleted_at": to_iso(self.deleted_at),
            "created_at": to_iso(self.created_at),
            "updated_at": to_iso(self.updated_at),
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            tenant_id=data.get("tenant_id"),
            name=data.get("name"),
            status=data.get("status", TenantStatus.ACTIVE),
            settings=data.get("settings") or {},
            legacy_token_secret=data.get("legacy_token_secret", False),
            created_at=data.get("created_at"),
            updated_at=data.get("updated_at"),
            slug=data.get("slug"),
            config_version=data.get("config_version", 1),
            data_versions=data.get("data_versions"),
            offboarded_at=data.get("offboarded_at"),
            delete_after=data.get("delete_after"),
            export_location=data.get("export_location"),
            deleted_at=data.get("deleted_at"),
        )
