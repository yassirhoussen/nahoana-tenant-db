from datetime import datetime

from botocore.exceptions import ClientError

from src.core.base_dao import BaseDAO
from src.models.tenant.tenant import Tenant
from src.exceptions import TenantVersionConflict
from src.services.dynamodb_service import put_item_if_absent, update_item
from src.utils.tenant_ids import validate_tenant_id


class TenantDAO(BaseDAO):
    """
    The platform `Tenants` table (one row per business). Platform table: no
    tenant context needed (it's what the tenant context is built from), so
    BaseDAO.require_tenant_id() returns None here.
    """

    model_cls = Tenant
    requires_tenant = False  # platform table
    # Read on every request by check_api_key(). Cached for the shared TTL
    # (src/services/cache.py, 60 s): a suspension takes effect within that.
    cacheable = True
    # The write goes through only if the stored version is the one that was read (a row from before the field has none).
    _VERSION_CONDITION = "attribute_not_exists(config_version) OR config_version = :loaded"

    @classmethod
    def create(cls, tenant):
        validate_tenant_id(tenant.tenant_id)
        return super().create(tenant)

    @classmethod
    def create_if_absent(cls, tenant, condition_expr="attribute_not_exists(tenant_id)"):
        validate_tenant_id(tenant.tenant_id)
        return super().create_if_absent(tenant, condition_expr)

    @classmethod
    def save(cls, tenant):
        """
        Write the tenant **only if it is still the version that was read** (optimistic lock): `config_version`
        in the table must equal the one the object carries (a row from before the field existed has none and is
        accepted). On success the version goes up by one, on the object too, so the same object can be saved
        again. If someone else changed the tenant meanwhile nothing is written and TenantVersionConflict (409)
        is raised: read it again (`get_fresh`) and re-apply the change. Read with `get_fresh`, not the
        cached `get`, before a change, or an old copy will conflict.
        """
        validate_tenant_id(tenant.tenant_id)
        loaded = int(tenant.config_version or 0)
        tenant.config_version = loaded + 1
        if hasattr(tenant, "updated_at"):
            tenant.updated_at = datetime.now()
        written = put_item_if_absent(
            cls.model_cls, tenant, cls._VERSION_CONDITION, values={":loaded": loaded})
        if not written:
            tenant.config_version = loaded
            raise TenantVersionConflict(tenant.tenant_id)
        cls._after_write(tenant)
        return tenant

    @classmethod
    def save_with(cls, tenant, *extra_ops):
        """`save()`, in one transaction with `extra_ops` (the audit event of the change): the same version check
        and the same `config_version` bump, all or nothing. A stale copy raises TenantVersionConflict."""
        from src.services.dynamodb_service import transact_write

        validate_tenant_id(tenant.tenant_id)
        loaded = int(tenant.config_version or 0)
        tenant.config_version = loaded + 1
        if hasattr(tenant, "updated_at"):
            tenant.updated_at = datetime.now()
        reasons = transact_write([("put", cls.model_cls, tenant, cls._VERSION_CONDITION, {":loaded": loaded}), *extra_ops])
        if reasons is not None:
            tenant.config_version = loaded
            if reasons and reasons[0] == "ConditionalCheckFailed":
                raise TenantVersionConflict(tenant.tenant_id)
            raise RuntimeError(f"Transaction cancelled: {reasons}")
        cls._after_write(tenant)
        return tenant

    @classmethod
    def get_fresh(cls, tenant_id):
        """The tenant straight from the table (strongly consistent, never the cache). Used on staff calls,
        so a suspension applies at once (Phase 4 record 4.16)."""
        return cls.get(tenant_id, consistent=True)

    @classmethod
    def bump_data_version(cls, tenant_id, table):
        """
        Atomically add 1 to the tenant's write counter for `table` and return the new value. Called after
        a write to a cached tenant table (CACHE VERSION_STAMP) so other containers can tell. The map is
        created on first use (a row from before this existed has none).
        """
        names, values = {"#t": table}, {":one": 1, ":zero": 0}
        expr = "SET data_versions.#t = if_not_exists(data_versions.#t, :zero) + :one"
        try:
            attrs = update_item(Tenant, {"tenant_id": tenant_id}, expr, values=values, names=names,
                                condition="attribute_exists(tenant_id)", return_values="UPDATED_NEW")
        except ClientError as e:
            if e.response["Error"]["Code"] != "ValidationException":
                raise
            # no data_versions map on this row yet: create it (only if still absent), then add
            update_item(Tenant, {"tenant_id": tenant_id}, "SET data_versions = :m", values={":m": {}},
                        condition="attribute_exists(tenant_id) AND attribute_not_exists(data_versions)")
            attrs = update_item(Tenant, {"tenant_id": tenant_id}, expr, values=values, names=names,
                                condition="attribute_exists(tenant_id)", return_values="UPDATED_NEW")
        cls._invalidate_cache_key({"tenant_id": tenant_id})      # this container's cached copy is now behind
        if attrs is None:
            raise ValueError(f"unknown tenant {tenant_id!r}")
        return int(attrs["data_versions"][table])
