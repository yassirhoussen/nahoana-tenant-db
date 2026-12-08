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
)
import src.services.cache as _cache
from src.utils.tenant_context import TenantContextError, TenantMismatchError
import logging
logger = logging.getLogger(__name__)

class BaseDAO:
    """
    Generic DAO for CRUD operations using DynamoDB.
    Subclasses should set the `model_cls` attribute to the model class.
    Set `cacheable = True` on a subclass to enable in-memory TTL caching for
    get() and batch_get(). Writes (create, save) automatically invalidate the
    cache entry so stale data is never served.
    """

    model_cls = None  # Should be set in subclass
    cacheable = False  # Opt-in per subclass

    # ------ cache helpers ------

    @classmethod
    def _cache_ns(cls) -> str:
        # The physical table name, resolved per request, so each tenant has
        # its own cache namespace.
        return cls.model_cls.get_table_name()

    @classmethod
    def _pk_name(cls) -> str:
        return cls.model_cls.key_schema[0]["AttributeName"]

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
    def get(cls, key):
        """
        Retrieve a single item or multiple items by their primary key(s).
        - If key is a list, fetch each item by its key (dict or string).
        - If key is a dict, fetch a single item by key.
        - If key is a string, fetch a single item by primary key attribute.
        Cache is checked/populated for simple single-PK lookups when cacheable=True.
        """
        if cls.cacheable:
            pk_val = cls._extract_pk(key)
            if pk_val:
                cached = _cache.get(cls._cache_ns(), pk_val)
                if cached is not None:
                    return cached

        result = cls._get_from_db(key)

        if cls.cacheable:
            pk_val = cls._extract_pk(key)
            if pk_val and result is not None:
                _cache.set(cls._cache_ns(), pk_val, result)

        return result

    @classmethod
    def _get_from_db(cls, key):
        if isinstance(key, list):
            results = []
            for k in key:
                if isinstance(k, dict):
                    results.append(get_item_by_key(cls.model_cls, k))
                else:
                    pk_name = cls._pk_name()
                    results.append(get_item_by_key(cls.model_cls, {pk_name: k}))
            return results
        elif isinstance(key, dict):
            values = list(key.values())
            if isinstance(values, list) and len(values) > 1:
                return scan_by_attribute(cls.model_cls, list(key.keys())[0], values)
            else:
                return get_item_by_key(cls.model_cls, key)
        elif isinstance(key, str):
            if hasattr(cls.model_cls, "key_schema") and cls.model_cls.key_schema:
                pk_name = cls._pk_name()
                return get_item_by_key(cls.model_cls, {pk_name: key})
            else:
                return get_item_by_key(cls.model_cls, key)
        else:
            pk_name = cls._pk_name()
            return get_item_by_key(cls.model_cls, {pk_name: key})


    @classmethod
    def batch_get(cls, ids_or_keys):
        """
        Batch retrieve records by primary key using DynamoDB batch_get_item.
        Accepts:
        - list of primary key values: ["id1", "id2"]
        - list of key dicts: [{"item_id": "id1"}, {"item_id": "id2"}]

        Returns model instances.
        """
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
                    cached = _cache.get(ns, pk_val)
                    if cached is not None:
                        hit_map[pk_val] = cached
                        continue
                misses.append(value)
        else:
            misses = list(ids_or_keys)

        # Fetch misses from DynamoDB
        fetched = []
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
                    keys.append(key)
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
                                _cache.set(ns, pk_val, item)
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
        if not ids:
            return []
        return cls.batch_get(ids)
    
    @classmethod
    def all(cls):
        """
        Retrieve all items from the table.
        Returns model instances if cls_or_name has from_dict, else dicts.
        """
        return cls.get_all()
    
    @classmethod
    def scan(cls):
        """
        Retrieve all items from the table.
        Returns model instances if cls_or_name has from_dict, else dicts.
        """
        return cls.get_all()
        
    @classmethod
    def get_all(cls):
        """
        Retrieve all items from the table.
        """
        return scan_table(cls.model_cls)

    @classmethod
    def list_page(cls, limit=20, cursor=None, filter_attr=None, filter_value=None, exclude_filter=False):
        """
        Paginated full-table scan.
        Returns (items, next_cursor). next_cursor is None on the last page.

        filter_attr / filter_value — optional single-attribute filter.
        exclude_filter=True        — filter becomes attr != value instead of eq.
        """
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
        return query_by_gsi(cls.model_cls, index_name, key_name, key_value)
    
    
    @classmethod
    def get_by_secondary_key_2(cls, index_name, **key_conditions):
        """
        Retrieve items using a Global Secondary Index (GSI).
        Returns model instances if cls_or_name has from_dict, else dicts.
        """
        return query_by_gsi_2(cls.model_cls, index_name, **key_conditions)
    
    @classmethod
    def find_by_attribute(cls, attr_name, attr_values):
        """
        Retrieve items by attribute (single value or list of values).
        returns model instances if cls_or_name has from_dict, else dicts.
        return is a list of items matching the attribute.
        """
        if not attr_values:
            return []
        return scan_by_attribute(cls.model_cls, attr_name, attr_values)

    @classmethod
    def _invalidate_cache(cls, obj) -> None:
        if not cls.cacheable:
            return
        pk_val = getattr(obj, cls._pk_name(), None)
        if pk_val:
            _cache.invalidate(cls._cache_ns(), pk_val)

    @classmethod
    def create(cls, obj):
        """
        Create an object.
        Set created_at if the field exists and is empty.
        returns the created object.
        """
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
        return put_item_if_absent(cls.model_cls, obj, condition_expr)

    @classmethod
    def save(cls, obj):
        """
        update an object.
        Always update updated_at if the field exists.
        returns the updated object.
        If created_at is not set, it will be set to now.
        """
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
        Delete an item by its primary key.
        """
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
        Hard delete an item by its primary key.
        """
        try :
            delete_item(cls.model_cls, key)
            return True
        except (TenantContextError, TenantMismatchError):
            # Tenant-barrier failures keep their type (fail closed, alarmable).
            raise
        except Exception as e:
            raise Exception(f"Error deleting item: {e}")

    @classmethod
    def search_table(cls, query):
        """
        Search the table for items matching the query.
        Returns model instances if cls_or_name has from_dict, else dicts.
        """
