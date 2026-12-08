import boto3
from botocore.exceptions import ClientError

from src.services.dynamodb_service import ensure_table, delete_item, delete_table, table_exist, update_table_definition, query_by_gsi
from src.utils.utils import generate_number, generate_uuid, generate_human_number
from src.config.config import config
import logging

logger = logging.getLogger(__name__)

class BaseModel:
    # Each model declares its unprefixed table name here (e.g. "Orders").
    # The physical table is resolved per request by get_table_name(); there
    # is deliberately no `table_name` attribute any more, so a stale reader
    # fails loudly instead of hitting an unprefixed table.
    base_table_name = None
    # False for platform tables (Tenants, TenantApiKeys): they get only the
    # environment prefix, need no tenant context, and records in them carry
    # no tenant_id stamp.
    tenant_scoped = True
    key_schema = None
    attribute_definitions = None
    global_secondary_indexes = None
    provisioned_throughput = None

    @classmethod
    def current_tenant_id(cls):
        """
        The tenant a new instance of a tenant table model belongs to: the
        tenant of the current request (or tenant_scope()). Every tenant table
        model sets `self.tenant_id = self.current_tenant_id()` in __init__,
        so the owning tenant is visible on the model, in to_dict() and in API
        responses. It is never taken from a payload: from_dict() doesn't read
        it, and __setattr__ below refuses to change it once set. Raises
        TenantContextError when no tenant is set (fail closed).

        The storage layer (src/services/dynamodb_service.py) remains the
        enforcement point: a write whose tenant_id differs from the current
        tenant, or a read of a record owned by another tenant, raises
        TenantMismatchError.
        """
        from src.utils.tenant_context import get_current_tenant
        return get_current_tenant().tenant_id

    def __setattr__(self, name, value):
        # tenant_id is set once. Handlers copy request-body keys onto models
        # with setattr(); a body carrying "tenant_id" must not re-home a record.
        if (
            name == "tenant_id"
            and self.tenant_scoped
            and "tenant_id" in self.__dict__
            and value != self.__dict__["tenant_id"]
        ):
            logger.warning(
                "[tenant_id_immutable] ignored attempt to change %s.tenant_id from %r to %r",
                type(self).__name__, self.__dict__["tenant_id"], value,
            )
            return
        super().__setattr__(name, value)

    @classmethod
    def get_table_name(cls):
        """
        Physical DynamoDB table name for the current request:
        TABLE_PREFIX (environment: "nh_" prod, "nh_test_" test) +
        tenant.table_prefix (e.g. "acme_") + base_table_name, e.g.
        "nh_acme_Orders". Platform tables skip the tenant
        part. Raises TenantContextError for a tenant table with no tenant
        in context (see src/utils/tenant_context.py).
        """
        if not cls.base_table_name:
            raise TypeError(f"{cls.__name__} has no base_table_name")
        env_prefix = config.get("TABLE_PREFIX", "") or ""
        if not cls.tenant_scoped:
            return f"{env_prefix}{cls.base_table_name}"
        from src.utils.tenant_context import get_current_tenant
        tenant = get_current_tenant()
        if not tenant.table_prefix:
            raise ValueError(f"Tenant {tenant.tenant_id!r} has no table_prefix")
        return f"{env_prefix}{tenant.table_prefix}{cls.base_table_name}"

    @classmethod
    def get_key_schema(cls):
        return cls.key_schema
    
    @classmethod
    def create_table(cls):
        # Check if class has 'global_secondary_indexes' attribute and it's not None
        global_secondary_indexes = []
        if hasattr(cls, 'global_secondary_indexes') and cls.global_secondary_indexes:
            global_secondary_indexes = cls.global_secondary_indexes
        ensure_table(
            cls,
            cls.key_schema,
            cls.attribute_definitions,
            global_secondary_indexes,
            cls.provisioned_throughput
        )
    
    @classmethod
    def update_table(cls):
        if not cls.global_secondary_indexes: 
            cls.global_secondary_indexes = []
        update_table_definition(cls, cls.attribute_definitions, cls.global_secondary_indexes, cls.provisioned_throughput) 
    
    @classmethod
    def drop_table(cls):
        delete_table(cls)
        
    @classmethod
    def delete_item(cls, key):
        """
        Deletes an item from the table by its primary key.
        """
        delete_item(cls, key)
    
    @classmethod
    def table_exists(cls):
        return table_exist(cls)
    
    @classmethod
    def from_dict(cls, data):
        """
        Rebuilds an object of type `cls` from a dictionary.
        Assumes keys in the dictionary match the attributes of the class.
        """
        return cls.hydrate(data)
        
    @classmethod
    def hydrate(cls, data):
        """
        Rebuilds an object of type `cls` from a dictionary.
        Sets attributes directly, so keys do not have to match __init__.
        """
        obj = cls.__new__(cls)  # Create instance without calling __init__
        for key, value in data.items():
            setattr(obj, key, value)
        return obj
    
    def to_dict(self):
        result = {}
        for key, value in self.__dict__.items():
            if hasattr(value, "to_dict"):
                result[key] = value.to_dict()
            elif isinstance(value, list):
                result[key] = [
                    v.to_dict() if hasattr(v, "to_dict") else v for v in value
                ]
            else:
                result[key] = value
        return result
    
    
    @classmethod
    def generate_object_id(cls, just_uuid=False, length=6):
        """
        Generate a unique object ID for the model.
        This can be overridden by subclasses to provide custom ID generation.
        """
        
        # Built from base_table_name, never the resolved name, so an ID never
        # reveals which tenant (or environment) created it.
        return f"{str(cls.base_table_name).lower()}_{generate_uuid(length)}" if not just_uuid else f"{str(generate_uuid(length))}"
    
    @classmethod
    def get_table_id_name(cls):
        """
        Returns the name of the primary key attribute for the table.
        This is typically the first attribute in the key schema.
        """
        if cls.key_schema and isinstance(cls.key_schema, list) and len(cls.key_schema) > 0:
            return cls.key_schema[0]['AttributeName']
        
    @classmethod
    def generate_number(cls):
        """
        Generate a unique ID for the model.
        This can be overridden by subclasses to provide custom ID generation.
        """
        return generate_number()

    @classmethod
    def generate_unique_number(cls, index_name, key_name, random_digits=5, max_attempts=5):
        """
        Collision-checked "{PREFIX}-{YYMMDD}-{RANDOM}" number (see
        docs/ORDER_NUMBER_HUMAN_READABLE_REQUEST.md), verified unique against
        the given GSI before being returned. Random, not a counter — the GSI
        check is what actually guarantees uniqueness, not the format itself.
        Raises RuntimeError if max_attempts is exhausted, which should be
        treated as a bug to investigate (e.g. the GSI query failing silently)
        rather than a routine retry outcome given the namespace size.
        """
        tenant_prefix = config.get("ORDER_NUMBER_TENANT_PREFIX") or "NH"
        for _ in range(max_attempts):
            candidate = generate_human_number(tenant_prefix, random_digits)
            if not query_by_gsi(cls, index_name, key_name, candidate):
                return candidate
        raise RuntimeError(
            f"Could not generate a unique {key_name} for {cls.__name__} after {max_attempts} attempts"
        )

    @classmethod
    def serialize_list(cls, items):
        result = []
        for item in items:
            if isinstance(item, dict):
                result.append(item)
            elif hasattr(item, "to_dict"):
                result.append(item.to_dict())
            else:
                result.append(item)
        return result
    
    @classmethod
    def serialize(cls, item):
        if isinstance(item, dict):
            return item
        elif hasattr(item, "to_dict"):
            return item.to_dict()
        else:
            return item
    
    @classmethod
    def deserialize_list(cls, items):
        result = []
        for item in items:
            if isinstance(item, dict):
                result.append(cls.from_dict(item))
            else:
                result.append(item)
        return result
    
    @classmethod
    def partial_update(cls, original, updates):
        if (not isinstance(original, cls)) or (not isinstance(updates, dict)):
            raise ValueError("Invalid arguments for partial_update")
        else:
            if isinstance(original, dict):
                original = cls.from_dict(original)
            else:
                if not updates:
                    return original
                else:
                    for key, value in updates.items():
                        if hasattr(original, key):
                            setattr(original, key, value)
                    return original