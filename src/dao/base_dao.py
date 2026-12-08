from datetime import datetime
from src.services.dynamodb_service import (
    get_item_by_key,
    scan_by_attribute,
    scan_table,
    scan_table_paginated,
    query_by_gsi_paginated,
    put_item,
    put_item_if_absent,
    delete_item,
    query_by_gsi,
    get_table,
    query_by_gsi_2,
    check_tenant_items,
    table_key,
)
import src.services.cache as _cache
from src.exceptions import TenantContextError, TenantMismatchError, TenantNotSetError
from src.utils.tenant_context import get_current_tenant_or_none
import logging
logger = logging.getLogger(__name__)

class BaseDAO:
    """
    Generic DAO for CRUD operations using DynamoDB.
    Subclasses should set the `model_cls` attribute to the model class.
    Set `cacheable = True` on a subclass to enable in-memory TTL caching for
    get() and batch_get(). Writes (create, save) automatically invalidate the
    cache entry so stale data is never served.

    Tenancy (docs/MULTI_TENANCY_ROADMAP.md, Phase 1): every public method of a
    DAO whose model is a tenant table starts with require_tenant_id(), which
    raises TenantNotSetError when no tenant is resolved for the request. The
    tenant is never a method argument: it comes from the authenticated
    request (check_api_key) or tenant_scope() in scripts and tests, so a
    caller can't pass one taken from a payload. Below the DAO, the storage
    layer (src/services/dynamodb_service.py) resolves the tenant's own table,
    stamps tenant_id on writes, refuses another tenant's record on reads,
    and makes deletes conditional on ownership. Subclass methods that reach
    DynamoDB directly must call require_tenant_id() first, too.

    Platform DAOs (model.tenant_scoped = False: TenantDAO, TenantApiKeyDAO)
    need no tenant.
    """

    model_cls = None  # Should be set in subclass
    cacheable = False  # Opt-in per subclass
    # Every DAO declares this itself, so each DAO file shows whether it needs a
    # tenant: True for tenant tables (every method raises TenantNotSetError
    # without one), False for platform tables. Checked against
    # model_cls.tenant_scoped when the subclass is defined.
    requires_tenant = None

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if "requires_tenant" not in vars(cls) or cls.requires_tenant not in (True, False):
            raise TypeError(f"{cls.__name__} must declare requires_tenant = True or False")
        model_scoped = getattr(cls.model_cls, "tenant_scoped", True)
        if cls.requires_tenant != model_scoped:
            raise TypeError(
                f"{cls.__name__}.requires_tenant = {cls.requires_tenant}, but "
                f"{cls.model_cls.__name__}.tenant_scoped = {model_scoped}"
            )

    # ------ tenant ------

    @classmethod
    def require_tenant_id(cls):
        """
        The current tenant's id for a tenant-table DAO; None for a platform DAO.
        Raises TenantNotSetError when the DAO needs a tenant and none is set.
        """
        if not cls.requires_tenant:
            return None
        tenant = get_current_tenant_or_none()
        if tenant is None or not getattr(tenant, "tenant_id", None):
            raise TenantNotSetError(
                f"{cls.__name__} reads and writes tenant data ({cls.model_cls.__name__}), "
                "but no tenant is set for this request. Call it from an authenticated "
                "request or inside tenant_scope()."
            )
        return tenant.tenant_id

    @classmethod
    def _check_owner(cls, obj, tenant_id):
        """Refuse to write a model instance built for another tenant."""
        owner = getattr(obj, "tenant_id", None)
        if tenant_id is not None and owner is not None and owner != tenant_id:
            logger.critical(
                "[tenant_mismatch_write] dao=%s request_tenant=%s object_tenant=%s",
                cls.__name__, tenant_id, owner,
            )
            raise TenantMismatchError("Refusing to write another tenant's record")

    # ------ cache helpers ------

    @classmethod
    def _cache_ns(cls) -> str:
        # The table; the tenant separation comes from the cache owner (one
        # dictionary per tenant, src/services/cache.py).
        return cls.model_cls.get_table_name()

    @classmethod
    def _cache_owner(cls, tenant_id) -> str:
        return tenant_id if tenant_id is not None else _cache.PLATFORM_OWNER

    @classmethod
    def _cache_ttl(cls):
        """The current tenant's TTL for this table (settings.cache), or None
        for the platform default. Platform tables always use the platform TTL,
        so a tenant can't delay its own suspension or key revocation."""
        if not cls.requires_tenant:
            return None
        from src.config.tenant_settings import current_settings
        return current_settings().cache.ttl_for(cls.model_cls.base_table_name)

    @classmethod
    def _cache_get(cls, ns, pk_val, tenant_id):
        """
        A cached model from the current tenant's own cache, checked again
        against the current tenant (barrier 2 on a cache hit). A mismatch
        drops the entry and raises TenantMismatchError.
        """
        owner_key = cls._cache_owner(tenant_id)
        cached = _cache.get(owner_key, ns, pk_val)
        if cached is None or tenant_id is None:
            return cached
        owner = getattr(cached, "tenant_id", None)
        if owner != tenant_id:
            _cache.invalidate(owner_key, ns, pk_val)
            logger.critical(
                "[tenant_mismatch_cache] dao=%s namespace=%s request_tenant=%s cached_tenant=%s",
                cls.__name__, ns, tenant_id, owner,
            )
            raise TenantMismatchError("Cached record does not belong to the current tenant")
        return cached

    @classmethod
    def _pk_name(cls) -> str:
        return cls.model_cls.key_schema[0]["AttributeName"]

    @classmethod
    def _key_attribute_names(cls) -> set:
        """Every attribute of the table's primary key (one, or two for a HASH + RANGE key)."""
        return {k["AttributeName"] for k in cls.model_cls.key_schema}

    @classmethod
    def _extract_pk(cls, key) -> str | None:
        """Return the primary key value as a string if key is a simple single-PK lookup."""
        pk = cls._pk_name()
        if isinstance(key, str):
            return key
        if isinstance(key, dict) and len(key) == 1 and pk in key:
            return key[pk]
        return None

    # ------ get ------

    @classmethod
    def get(cls, key, consistent=False):
        """
        Retrieve a single item or multiple items by their primary key(s).
        - If key is a list, fetch each item by its key (dict or string).
        - If key is a dict, fetch a single item by key; a dict holding every
          attribute of a two-attribute (HASH + RANGE) key is a direct key read.
        - If key is a string, fetch a single item by primary key attribute.
        Cache is checked/populated for simple single-PK lookups when cacheable=True.

        consistent=True: strongly consistent read, for a caller that must see a
        write that just completed (e.g. the winner of a race). It never reads
        from or writes to the cache, so it always reflects the table.
        """
        tenant_id = cls.require_tenant_id()
        if consistent:
            return cls._get_from_db(key, consistent=True)
        if cls.cacheable:
            pk_val = cls._extract_pk(key)
            if pk_val:
                cached = cls._cache_get(cls._cache_ns(), pk_val, tenant_id)
                if cached is not None:
                    return cached

        result = cls._get_from_db(key)

        if cls.cacheable:
            pk_val = cls._extract_pk(key)
            if pk_val and result is not None:
                _cache.set(cls._cache_owner(tenant_id), cls._cache_ns(), pk_val, result, ttl=cls._cache_ttl())

        return result

    @classmethod
    def _get_from_db(cls, key, consistent=False):
        pk_name = cls._pk_name()
        if isinstance(key, list):
            return [cls._get_from_db(k, consistent) for k in key]
        if isinstance(key, dict):
            if set(key) == cls._key_attribute_names():
                # The full primary key (one attribute, or HASH + RANGE): direct read.
                return get_item_by_key(cls.model_cls, key, consistent=consistent)
            values = list(key.values())
            if len(values) > 1:
                # Legacy: not a primary key, treated as a scan by the first attribute.
                return scan_by_attribute(cls.model_cls, list(key.keys())[0], values)
            return get_item_by_key(cls.model_cls, key, consistent=consistent)
        return get_item_by_key(cls.model_cls, {pk_name: key}, consistent=consistent)

    @classmethod
    def batch_get(cls, ids_or_keys):
        """
        Batch retrieve records by primary key using DynamoDB batch_get_item.
        Accepts:
        - list of primary key values: ["id1", "id2"]
        - list of key dicts: [{"item_id": "id1"}, {"item_id": "id2"}]

        Returns model instances.
        """
        tenant_id = cls.require_tenant_id()
        if not ids_or_keys:
            return []

        pk_name = cls._pk_name()
        ns = cls._cache_ns()

        # Separate cache hits from misses when cacheable
        hit_map = {}
        misses = []
        if cls.cacheable:
            for value in ids_or_keys:
                pk_val = value if isinstance(value, str) else (value.get(pk_name) if isinstance(value, dict) else None)
                if pk_val:
                    cached = cls._cache_get(ns, pk_val, tenant_id)
                    if cached is not None:
                        hit_map[pk_val] = cached
                        continue
                misses.append(value)
        else:
            misses = list(ids_or_keys)

        # Fetch misses from DynamoDB
        fetched = []
        ttl = cls._cache_ttl() if cls.cacheable else None
        if misses:
            table = get_table(cls.model_cls)
            table_name = table.name
            client = table.meta.client
            keys = []
            seen = set()
            for value in misses:
                if isinstance(value, dict):
                    key = value
                    unique_value = tuple(sorted(value.items()))
                else:
                    key = {pk_name: value}
                    unique_value = value
                if unique_value not in seen:
                    keys.append(table_key(cls.model_cls, key))
                    seen.add(unique_value)

            # DynamoDB batch_get_item supports max 100 keys per request
            for i in range(0, len(keys), 100):
                chunk = keys[i:i + 100]
                request_items = {table_name: {"Keys": chunk}}
                while request_items:
                    response = client.batch_get_item(RequestItems=request_items)
                    raw_items = check_tenant_items(
                        cls.model_cls, response.get("Responses", {}).get(table_name, [])
                    )
                    for raw_item in raw_items:
                        item = cls.model_cls.from_dict(raw_item) if hasattr(cls.model_cls, "from_dict") else raw_item
                        fetched.append(item)
                        if cls.cacheable:
                            pk_val = getattr(item, pk_name, None)
                            if pk_val:
                                _cache.set(cls._cache_owner(tenant_id), ns, pk_val, item, ttl=ttl)
                    request_items = response.get("UnprocessedKeys", {})

        if not cls.cacheable:
            return fetched

        # Reconstruct in original order
        fetched_map = {getattr(i, pk_name, None): i for i in fetched}
        results = []
        for value in ids_or_keys:
            pk_val = value if isinstance(value, str) else (value.get(pk_name) if isinstance(value, dict) else None)
            item = hit_map.get(pk_val) or fetched_map.get(pk_val)
            if item:
                results.append(item)
        return results

    @classmethod
    def get_by_ids(cls, ids):
        """
        Retrieve all records by a given list of primary key values.
        Returns a list of model instances or dicts.
        """
        cls.require_tenant_id()
        if not ids:
            return []
        return cls.batch_get(ids)
    
    @classmethod
    def scan(cls):
        """
        Retrieve all items from the table.
        Returns model instances if cls_or_name has from_dict, else dicts.
        """
        cls.require_tenant_id()
        return cls.get_all()
        
    @classmethod
    def get_all(cls):
        """
        Retrieve all items from the table.
        """
        cls.require_tenant_id()
        return scan_table(cls.model_cls)

    @classmethod
    def list_page(cls, limit=20, cursor=None, filter_attr=None, filter_value=None, exclude_filter=False):
        """
        Paginated full-table scan.
        Returns (items, next_cursor). next_cursor is None on the last page.

        filter_attr / filter_value — optional single-attribute filter.
        exclude_filter=True        — filter becomes attr != value instead of eq.
        """
        cls.require_tenant_id()
        return scan_table_paginated(
            cls.model_cls,
            limit=limit,
            cursor=cursor,
            filter_attr=filter_attr,
            filter_value=filter_value,
            exclude_filter=exclude_filter,
        )

    @classmethod
    def list_page_by_gsi(cls, index_name, key_name, key_value, limit=20, cursor=None):
        """
        Paginated GSI query.
        Returns (items, next_cursor). next_cursor is None on the last page.
        """
        cls.require_tenant_id()
        return query_by_gsi_paginated(
            cls.model_cls,
            index_name=index_name,
            key_name=key_name,
            key_value=key_value,
            limit=limit,
            cursor=cursor,
        )

    @classmethod
    def get_by_secondary_key(cls, index_name, key_name, key_value):
        """
        Retrieve items by a secondary index.
        Returns model instances if cls_or_name has from_dict, else dicts.
        """
        cls.require_tenant_id()
        return query_by_gsi(cls.model_cls, index_name, key_name, key_value)
    
    
    @classmethod
    def get_by_secondary_key_2(cls, index_name, **key_conditions):
        """
        Retrieve items using a Global Secondary Index (GSI).
        Returns model instances if cls_or_name has from_dict, else dicts.
        """
        cls.require_tenant_id()
        return query_by_gsi_2(cls.model_cls, index_name, **key_conditions)
    
    @classmethod
    def find_by_attribute(cls, attr_name, attr_values):
        """
        Retrieve items by attribute (single value or list of values).
        returns model instances if cls_or_name has from_dict, else dicts.
        return is a list of items matching the attribute.
        """
        cls.require_tenant_id()
        if not attr_values:
            return []
        return scan_by_attribute(cls.model_cls, attr_name, attr_values)

    @classmethod
    def _invalidate_cache(cls, obj) -> None:
        if not cls.cacheable:
            return
        pk_val = getattr(obj, cls._pk_name(), None)
        if pk_val:
            _cache.invalidate(cls._cache_owner(cls.require_tenant_id()), cls._cache_ns(), pk_val)

    @classmethod
    def _invalidate_cache_key(cls, key) -> None:
        if not cls.cacheable:
            return
        pk_val = cls._extract_pk(key)
        if pk_val:
            _cache.invalidate(cls._cache_owner(cls.require_tenant_id()), cls._cache_ns(), pk_val)

    @classmethod
    def create(cls, obj):
        """
        Create an object.
        Set created_at if the field exists and is empty.
        returns the created object.
        """
        tenant_id = cls.require_tenant_id()
        cls._check_owner(obj, tenant_id)
        try:
            if hasattr(obj, "created_at") and (getattr(obj, "created_at") is None or getattr(obj, "created_at") == ""):
                setattr(obj, "created_at", datetime.now())
            put_item(cls.model_cls, obj)
            cls._invalidate_cache(obj)
            return obj
        except (TenantContextError, TenantMismatchError):
            # Tenant-barrier failures keep their type (fail closed, alarmable).
            raise
        except Exception as e:
            raise Exception(f"Error creating object: {e}")
        
    @classmethod
    def create_if_absent(cls, obj, condition_expr):
        """
        Conditional create — atomic insert-if-absent using DynamoDB's
        ConditionExpression (e.g. "attribute_not_exists(pk)"). Returns True if
        the item was created, False if the condition failed (already exists).
        Use only where an exactly-once guarantee is required; create()/save()
        remain the default for everything else.
        """
        cls._check_owner(obj, cls.require_tenant_id())
        return put_item_if_absent(cls.model_cls, obj, condition_expr)

    @classmethod
    def save(cls, obj):
        """
        update an object.
        Always update updated_at if the field exists.
        returns the updated object.
        If created_at is not set, it will be set to now.
        """
        tenant_id = cls.require_tenant_id()
        cls._check_owner(obj, tenant_id)
        try :
            if hasattr(obj, "updated_at"):
                setattr(obj, "updated_at", datetime.now())
            put_item(cls.model_cls, obj)
            cls._invalidate_cache(obj)
            return obj
        except (TenantContextError, TenantMismatchError):
            # Tenant-barrier failures keep their type (fail closed, alarmable).
            raise
        except Exception as e:
            raise Exception(f"Error saving object: {e}")
        
    @classmethod
    def delete(cls, key_or_obj):
        """
        Soft-delete an item by its primary key (or save the object passed).
        """
        cls.require_tenant_id()
        try:
            if isinstance(key_or_obj, str):
                key_id = cls.model_cls.key_schema[0]['AttributeName']  # Get primary key name
                return cls._soft_delete({key_id: key_or_obj})
            elif isinstance(key_or_obj, object) and hasattr(key_or_obj, "to_dict"):
                return cls.save(key_or_obj)
            elif isinstance(key_or_obj, dict):
                    return cls._soft_delete(key_or_obj)
        except (TenantContextError, TenantMismatchError):
            # Tenant-barrier failures keep their type (fail closed, alarmable).
            raise
        except Exception as e:
            raise Exception(f"Error deleting item: {e}")
        
        
    @classmethod
    def _soft_delete(cls, key):
        """
        Soft delete an item by setting a 'deleted' flag or status.
        Assumes the model has a 'deleted' attribute or a 'status' attribute.
        """
        try:
            item = cls.get(key)
            if item:
                # Check for 'deleted' or 'status' attribute
                has_deleted = hasattr(item, "deleted")
                has_status = hasattr(item, "status")
                if not (has_deleted or has_status):
                    raise ValueError("Model does not support soft delete (missing 'deleted' or 'status' attribute)")
                if has_status:
                    item.status = "deleted"
                if has_deleted:
                    item.deleted = True
                if hasattr(item, "updated_at"):
                    item.updated_at = datetime.now()
                return cls.save(item)
            return None
        except (TenantContextError, TenantMismatchError):
            # Tenant-barrier failures keep their type (fail closed, alarmable).
            raise
        except Exception as e:
            raise Exception(f"Error soft deleting item: {e}")
        
        
    @classmethod
    def hard_delete(cls, key):
        """
        Hard delete an item by its primary key. For a tenant table the delete
        only succeeds on the current tenant's record (TenantMismatchError
        otherwise; see dynamodb_service.delete_item).
        """
        cls.require_tenant_id()
        try :
            delete_item(cls.model_cls, key)
            cls._invalidate_cache_key(key)
            return True
        except (TenantContextError, TenantMismatchError):
            # Tenant-barrier failures keep their type (fail closed, alarmable).
            raise
        except Exception as e:
            raise Exception(f"Error deleting item: {e}")
