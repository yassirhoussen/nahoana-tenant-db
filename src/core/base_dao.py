from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from botocore.exceptions import ClientError
from src.services.dynamodb_service import (
    read_back,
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
    query_index_range,
    check_tenant_items,
    table_key,
)
import src.services.cache as _cache
from src.config.config import config
from src.exceptions import TenantContextError, TenantMismatchError, TenantNotSetError
from src.utils.tenant_context import get_current_tenant_or_none
import logging
logger = logging.getLogger(__name__)

# Tables written inside `BaseDAO.deferred_stamp()`: their version stamp is bumped once, when the block ends.
_deferred_stamps: ContextVar = ContextVar("deferred_stamps", default=None)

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
            cls._check_stamp()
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
        
    SCAN_CACHE_ID = "__all__"   # cache id of the whole-table scan; a record id can't be this

    @classmethod
    def scan_cached(cls):
        """
        scan(), served from the current tenant's read cache when this DAO is cacheable and the tenant's
        TTL for the table is not 0; otherwise a plain scan. Any write through this DAO drops the entry
        (drop_scan_cache), and every hit is checked again against the current tenant like a get() hit.
        Callers decide *when* a cached read is acceptable (BaseHandler: a route the manifest marks
        cacheable, while the tenant has a live staff session).
        """
        tenant_id = cls.require_tenant_id()
        if not cls.cacheable:
            return cls.scan()
        owner, ns = cls._cache_owner(tenant_id), cls._cache_ns()
        ttl = cls._cache_ttl()
        if ttl == 0:
            return cls.scan()
        cls._check_stamp()
        cached = _cache.get(owner, ns, cls.SCAN_CACHE_ID)
        if cached is not None:
            if any(getattr(r, "tenant_id", None) != tenant_id for r in cached):
                _cache.invalidate(owner, ns, cls.SCAN_CACHE_ID)
                logger.critical("[tenant_mismatch_cache] dao=%s namespace=%s request_tenant=%s cached=scan",
                                cls.__name__, ns, tenant_id)
                raise TenantMismatchError("Cached records do not belong to the current tenant")
            return cached
        records = cls.scan()
        if len(records) <= cls.scan_cache_limit():
            _cache.set(owner, ns, cls.SCAN_CACHE_ID, records, ttl=ttl)
        return records

    @classmethod
    def scan_cache_limit(cls) -> int:
        cls.require_tenant_id()
        return config.get("CACHE", {}).get("SCAN_MAX_RECORDS", 2000)

    @classmethod
    def scan_cache_enabled(cls) -> bool:
        """Whether a cached scan is possible at all for the current tenant: a cacheable DAO and a TTL above 0."""
        cls.require_tenant_id()
        return bool(cls.cacheable) and cls._cache_ttl() != 0

    @classmethod
    def peek_scan_cache(cls):
        """The current tenant's cached whole-table scan, or None when there isn't one. Never reads the table."""
        tenant_id = cls.require_tenant_id()
        if not cls.cacheable:
            return None
        cls._check_stamp()
        records = _cache.get(cls._cache_owner(tenant_id), cls._cache_ns(), cls.SCAN_CACHE_ID)
        if records is not None and any(getattr(r, "tenant_id", None) != tenant_id for r in records):
            cls.drop_scan_cache()
            raise TenantMismatchError("Cached records do not belong to the current tenant")
        return records

    @classmethod
    def drop_scan_cache(cls, tenant_id=None) -> None:
        """Forget the cached whole-table scan (this tenant's, or `tenant_id`'s)."""
        if not cls.cacheable:
            return
        tenant_id = tenant_id or cls.require_tenant_id()
        _cache.invalidate(cls._cache_owner(tenant_id), cls._cache_ns(), cls.SCAN_CACHE_ID)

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
    def lookup_by_index(cls, index_name, attr_name, value):
        """
        Records whose `attr_name` equals `value`, read through `index_name` (a Query). A table that does not have the
        index yet (scripts/add_gsi.py not run in this environment) falls back to the filtered read, so deploying the
        code before the index exists is safe, only slower.
        """
        cls.require_tenant_id()
        try:
            return query_by_gsi(cls.model_cls, index_name, attr_name, value)
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") != "ValidationException":
                raise
            logger.warning("[missing_index] %s is not on %s: filtered read (run scripts/add_gsi.py)",
                           index_name, cls.model_cls.get_table_name())
            return scan_by_attribute(cls.model_cls, attr_name, value)

    @classmethod
    def lookup_by_index_range(cls, index_name, low=None, high=None, fallback=None):
        """
        Records whose index attribute is between `low` and `high` (either may be None), a Query on the tenant's
        partition. `fallback` is a callable returning a superset (the caller filters again) used when the index is
        missing on the live table.
        """
        cls.require_tenant_id()
        try:
            return query_index_range(cls.model_cls, index_name, low, high)
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") != "ValidationException":
                raise
            logger.warning("[missing_index] %s is not on %s: scanning (run scripts/add_gsi.py)",
                           index_name, cls.model_cls.get_table_name())
            return fallback() if fallback else cls.scan()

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

    # ------ the version stamp: how one container learns another container wrote (CACHE VERSION_STAMP) ------

    STAMP_CACHE_ID = "__stamp__"   # cache id of the table version this container's entries were loaded at

    @classmethod
    def stamp_enabled(cls) -> bool:
        """Version stamping is on (config CACHE VERSION_STAMP) and applies to this DAO: a cacheable tenant table."""
        cls.require_tenant_id()
        return bool(cls.cacheable and cls.requires_tenant and config.get("CACHE", {}).get("VERSION_STAMP"))

    @classmethod
    def _current_stamp(cls):
        """The table's write counter as the current request's tenant row says (fresh on staff calls), or None."""
        tenant = get_current_tenant_or_none()
        if tenant is None:
            return None
        return int((getattr(tenant, "data_versions", None) or {}).get(cls._cache_ns(), 0))

    @classmethod
    def _check_stamp(cls) -> None:
        """
        Before a cached read: if the table's counter is not the one this container's entries were loaded
        at, someone else wrote, so every cached record and list of the table is dropped (and the counter
        adopted). No stamp on record counts as stale, so entries can never outlive their stamp.
        """
        if not cls.stamp_enabled():
            return
        current = cls._current_stamp()
        if current is None:
            return
        owner, ns = cls._cache_owner(cls.require_tenant_id()), cls._cache_ns()
        if _cache.get(owner, ns, cls.STAMP_CACHE_ID) != current:
            _cache.invalidate_namespace(owner, ns)
            _cache.set(owner, ns, cls.STAMP_CACHE_ID, current, ttl=_cache.CONTAINER)

    @classmethod
    def _bump_stamp(cls) -> None:
        """
        Call after a committed write: add 1 to the table's counter on the tenant row (one more write, only
        with VERSION_STAMP on), so other containers drop their copies at their next cached read. If this
        container's own entries were loaded at exactly the previous counter they stay valid; if the counter
        jumped by more, someone else wrote in between and they are dropped. Inside `deferred_stamp()` it
        only notes the table. A failure is logged, never raised: the write already happened.
        """
        if not cls.stamp_enabled():
            return
        pending = _deferred_stamps.get()
        if pending is not None:
            pending.add(cls)
            return
        from src.dao.tenant.tenant_dao import TenantDAO
        tenant_id = cls.require_tenant_id()
        owner, ns = cls._cache_owner(tenant_id), cls._cache_ns()
        try:
            known = _cache.get(owner, ns, cls.STAMP_CACHE_ID)
            new = TenantDAO.bump_data_version(tenant_id, ns)
            if known is None or new != known + 1:
                _cache.invalidate_namespace(owner, ns)           # someone else wrote in between (or we never knew)
            _cache.set(owner, ns, cls.STAMP_CACHE_ID, new, ttl=_cache.CONTAINER)
            tenant = get_current_tenant_or_none()
            if tenant is not None and getattr(tenant, "data_versions", None) is not None:
                tenant.data_versions[ns] = new                   # this request's own view stays consistent
        except TenantContextError:
            raise
        except Exception:  # noqa: BLE001
            logger.warning("[cache_stamp_failed] dao=%s: dropping its cache entries", cls.__name__, exc_info=True)
            _cache.invalidate_namespace(owner, ns)

    @classmethod
    @contextmanager
    def deferred_stamp(cls):
        """
        Several writes, one bump of the version stamp: `with Dao.deferred_stamp(): ...writes...` (a bulk
        request). The bump happens when the block ends, even if it ends in an error, since the writes before
        it were committed. Nested blocks join the outer one.
        """
        cls.require_tenant_id()
        if _deferred_stamps.get() is not None:
            yield
            return
        token = _deferred_stamps.set(set())
        try:
            yield
        finally:
            pending = _deferred_stamps.get()
            _deferred_stamps.reset(token)
            for dao in pending:
                dao._bump_stamp()

    # ------ keeping the cache in step with a committed write ------

    @classmethod
    def _after_write(cls, obj) -> None:
        """
        Call after a write has been committed. For a cacheable tenant table the cache is updated in place
        instead of dropped, so the next read doesn't go back to the table (reads and writes cost money):
        the record's own entry is replaced by the record as a read would return it, and the cached
        whole-table scan, if there is one, has that record replaced or added (its expiry is not extended).
        If anything about that fails the entries are dropped instead; a cache problem never fails a write.
        """
        if not cls.cacheable:
            return
        if not cls.requires_tenant:            # platform tables (tenants, API keys) keep drop-on-write
            cls._invalidate_cache(obj)
            return
        cls._bump_stamp()
        try:
            tenant_id = cls.require_tenant_id()
            owner, ns, pk = cls._cache_owner(tenant_id), cls._cache_ns(), cls._pk_name()
            fresh = read_back(cls.model_cls, obj)
            key = getattr(fresh, pk)
            ttl = cls._cache_ttl()
            _cache.set(owner, ns, key, fresh, ttl=ttl)      # ttl 0: stores nothing and clears the entry

            def put_in(records):
                for i, existing in enumerate(records):
                    if getattr(existing, pk, None) == key:
                        records[i] = fresh
                        break
                else:
                    records.append(fresh)
                if len(records) > cls.scan_cache_limit():
                    raise OverflowError("scan entry outgrew its cap")

            _cache.mutate(owner, ns, cls.SCAN_CACHE_ID, lambda records: put_in(records))
        except TenantContextError:
            raise
        except Exception:  # noqa: BLE001
            logger.warning("[cache_write_through_failed] dao=%s: dropping its cache entries", cls.__name__, exc_info=True)
            cls._invalidate_cache(obj)

    @classmethod
    def _after_remove(cls, key) -> None:
        """Call after a hard delete has been committed: the record leaves its own entry and the cached scan."""
        if not cls.cacheable:
            return
        cls._bump_stamp()
        pk_val = cls._extract_pk(key)
        if not pk_val:
            cls.drop_scan_cache()
            return
        try:
            owner = cls._cache_owner(cls.require_tenant_id())
            ns, pk = cls._cache_ns(), cls._pk_name()
            _cache.invalidate(owner, ns, pk_val)
            _cache.mutate(owner, ns, cls.SCAN_CACHE_ID,
                          lambda records: records.__setitem__(slice(None), [r for r in records if getattr(r, pk, None) != pk_val]))
        except TenantContextError:
            raise
        except Exception:  # noqa: BLE001
            logger.warning("[cache_write_through_failed] dao=%s: dropping its cache entries", cls.__name__, exc_info=True)
            cls._invalidate_cache_key(key)

    @classmethod
    def _invalidate_cache(cls, obj) -> None:
        if not cls.cacheable:
            return
        pk_val = getattr(obj, cls._pk_name(), None)
        if pk_val:
            _cache.invalidate(cls._cache_owner(cls.require_tenant_id()), cls._cache_ns(), pk_val)
        cls.drop_scan_cache()

    @classmethod
    def _invalidate_cache_key(cls, key) -> None:
        if not cls.cacheable:
            return
        pk_val = cls._extract_pk(key)
        if pk_val:
            _cache.invalidate(cls._cache_owner(cls.require_tenant_id()), cls._cache_ns(), pk_val)
        cls.drop_scan_cache()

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
            cls._after_write(obj)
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
            cls._after_write(obj)
            return obj
        except (TenantContextError, TenantMismatchError):
            # Tenant-barrier failures keep their type (fail closed, alarmable).
            raise
        except Exception as e:
            raise Exception(f"Error saving object: {e}")
        
    @classmethod
    def save_if_unchanged(cls, obj, expected_updated_at: str, *extra_ops):
        """
        save(), but only if the stored record's `updated_at` is still `expected_updated_at` (the text a read
        showed, i.e. the ETag the caller holds): one conditional write, so two writers who read the same
        version can't both win. Returns the saved object, or None when the record changed (or is gone) since;
        nothing was written then. For a model without `updated_at` this can't work and is refused.
        With `extra_ops` (e.g. the audit record of the change) the write and they are one transaction.
        """
        tenant_id = cls.require_tenant_id()
        cls._check_owner(obj, tenant_id)
        if not hasattr(obj, "updated_at"):
            raise ValueError(f"{cls.model_cls.__name__} has no updated_at: it can't be saved conditionally")
        obj.updated_at = datetime.now()
        if extra_ops:
            from src.services.dynamodb_service import transact_write
            reasons = transact_write([("put", cls.model_cls, obj, "updated_at = :expected", {":expected": expected_updated_at}),
                                      *extra_ops])
            if reasons is not None:
                if reasons[0] == "ConditionalCheckFailed":
                    return None
                raise RuntimeError(f"Transaction cancelled: {reasons}")
            cls._after_write(obj)
            return obj
        saved = put_item_if_absent(cls.model_cls, obj, "updated_at = :expected",
                                   values={":expected": expected_updated_at})
        if not saved:
            return None
        cls._after_write(obj)
        return obj

    @classmethod
    def save_with(cls, obj, *extra_ops):
        """
        save(), but in one transaction with `extra_ops` (transact_write ops, e.g. the audit record of
        the action: `UserDAO.save_with(user, audit.op(event))`). All or nothing.
        """
        from src.services.dynamodb_service import transact_write

        tenant_id = cls.require_tenant_id()
        cls._check_owner(obj, tenant_id)
        if hasattr(obj, "updated_at"):
            setattr(obj, "updated_at", datetime.now())
        reasons = transact_write([("put", cls.model_cls, obj, None), *extra_ops])
        if reasons is not None:
            raise RuntimeError(f"Transaction cancelled: {reasons}")
        cls._after_write(obj)
        return obj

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
    def hard_delete_with(cls, key, *extra_ops):
        """
        hard_delete(), but in one transaction with `extra_ops` (e.g. the audit record of the purge). All or
        nothing; the cache is updated only once it has committed.
        """
        from src.services.dynamodb_service import transact_write

        cls.require_tenant_id()
        reasons = transact_write([("delete", cls.model_cls, key if isinstance(key, dict) else {cls._pk_name(): key}, None), *extra_ops])
        if reasons is not None:
            raise RuntimeError(f"Transaction cancelled: {reasons}")
        cls._after_remove(key)
        return True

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
            cls._after_remove(key)
            return True
        except (TenantContextError, TenantMismatchError):
            # Tenant-barrier failures keep their type (fail closed, alarmable).
            raise
        except Exception as e:
            raise Exception(f"Error deleting item: {e}")


MAX_TRANSACTION_ITEMS = 100          # DynamoDB's limit for one TransactWriteItems


def transact_save(pairs, *extra_ops):
    """
    Save several records, possibly of different tables, together with `extra_ops` (audit events) in one transaction:
    all of it or none of it. `pairs` is [(dao, record), ...]. Each record gets the same tenant-owner check and
    `updated_at` stamp as `save()`; the caches are updated only once the transaction has committed.
    Raises ValueError when the transaction would be over DynamoDB's 100-item limit (the caller decides what to do).
    """
    from src.services.dynamodb_service import transact_write

    if len(pairs) + len(extra_ops) > MAX_TRANSACTION_ITEMS:
        raise ValueError(f"A transaction holds at most {MAX_TRANSACTION_ITEMS} items (this one has {len(pairs) + len(extra_ops)})")
    ops, now = [], datetime.now()
    for dao, obj in pairs:
        dao._check_owner(obj, dao.require_tenant_id())
        if hasattr(obj, "updated_at"):
            obj.updated_at = now
        ops.append(("put", dao.model_cls, obj, None))
    reasons = transact_write([*ops, *extra_ops])
    if reasons is not None:
        raise RuntimeError(f"Transaction cancelled: {reasons}")
    for dao, obj in pairs:
        dao._after_write(obj)
    return [obj for _, obj in pairs]
