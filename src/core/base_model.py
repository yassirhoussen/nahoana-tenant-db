
from src.services.dynamodb_service import ensure_table, delete_table, table_exist, update_table_definition, query_by_gsi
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
    # False for platform tables (Tenants, TenantApiKeys): they keep their
    # declared key, need no tenant context, and records in them carry no
    # tenant_id stamp. True: tenant_id is the partition key (table_key_schema()).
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

    # Tenant tables: every tenant's records live in the same table, keyed by
    # tenant_id first (Phase 3 record 3.8 / P2). Models declare only their own
    # ID and indexes, as before; the physical key and indexes are derived here.
    TENANT_KEY = "tenant_id"

    @classmethod
    def get_table_name(cls):
        """
        Physical DynamoDB table name: TABLE_PREFIX (environment: "nh_" prod,
        "nh_test_" test) + base_table_name, e.g. "nh_Orders". The same table
        for every tenant; records are separated by tenant_id, the partition
        key of every tenant table (see table_key_schema()).
        """
        if not cls.base_table_name:
            raise TypeError(f"{cls.__name__} has no base_table_name")
        return f"{config.get('TABLE_PREFIX', '') or ''}{cls.base_table_name}"

    @classmethod
    def get_key_schema(cls):
        """The model's declared key (its own ID), without tenant_id."""
        return cls.key_schema

    @classmethod
    def id_attribute(cls):
        """The model's own ID attribute (e.g. "order_id")."""
        return cls.key_schema[0]["AttributeName"]

    @classmethod
    def _declared_type(cls, attribute):
        for definition in cls.attribute_definitions or []:
            if definition["AttributeName"] == attribute:
                return definition["AttributeType"]
        return "S"

    @classmethod
    def _require_single_attribute_key(cls):
        if len(cls.key_schema) != 1:
            raise TypeError(
                f"{cls.__name__}: a tenant table declares a one-attribute key "
                f"(tenant_id is added as partition key); got {cls.key_schema}"
            )

    @classmethod
    def table_key_schema(cls):
        """
        Physical primary key. Tenant table: partition key tenant_id, sort key
        the declared ID. Platform table: the declared key, unchanged.
        """
        if not cls.tenant_scoped:
            return cls.key_schema
        cls._require_single_attribute_key()
        return [
            {"AttributeName": cls.TENANT_KEY, "KeyType": "HASH"},
            {"AttributeName": cls.id_attribute(), "KeyType": "RANGE"},
        ]

    @classmethod
    def index_partition_attribute(cls, index_name):
        """The attribute an index was declared on (its declared HASH key)."""
        for index in cls.global_secondary_indexes or []:
            if index["IndexName"] == index_name:
                return next(k["AttributeName"] for k in index["KeySchema"] if k["KeyType"] == "HASH")
        raise KeyError(f"{cls.__name__} has no index {index_name!r}")

    @classmethod
    def table_indexes(cls):
        """
        Physical indexes. Tenant table: each declared index becomes tenant_id
        (partition) + its declared HASH attribute (sort), so a lookup by code,
        SKU, email, number, ... only ever finds the current tenant's records.
        A declared RANGE attribute (e.g. status) is not part of the physical
        index; callers that query on it get it as a filter.
        """
        indexes = [dict(i) for i in (cls.global_secondary_indexes or [])]
        if not cls.tenant_scoped:
            return indexes
        for index in indexes:
            index["KeySchema"] = [
                {"AttributeName": cls.TENANT_KEY, "KeyType": "HASH"},
                {"AttributeName": cls.index_partition_attribute(index["IndexName"]), "KeyType": "RANGE"},
            ]
        return indexes

    @classmethod
    def table_attribute_definitions(cls):
        """Definitions for exactly the attributes used by the physical key and indexes."""
        names = [k["AttributeName"] for k in cls.table_key_schema()]
        for index in cls.table_indexes():
            names += [k["AttributeName"] for k in index["KeySchema"]]
        unique = list(dict.fromkeys(names))
        return [{"AttributeName": n, "AttributeType": cls._declared_type(n)} for n in unique]

    @classmethod
    def create_table(cls):
        ensure_table(
            cls,
            cls.table_key_schema(),
            cls.table_attribute_definitions(),
            cls.table_indexes(),
            cls.provisioned_throughput,
        )
        if getattr(cls, "ttl_attribute", None):
            # Best-effort: a role without UpdateTimeToLive still gets a working table
            # (expired rows are then only filtered or kept, not deleted).
            try:
                from src.services.dynamodb_service import enable_ttl
                enable_ttl(cls, cls.ttl_attribute)
            except Exception:  # noqa: BLE001
                import logging
                logging.getLogger(__name__).warning("could not enable TTL on %s", cls.base_table_name)

    @classmethod
    def update_table(cls):
        update_table_definition(cls, cls.table_attribute_definitions(), cls.table_indexes(), cls.provisioned_throughput)

    @classmethod
    def drop_table(cls):
        delete_table(cls)
        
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
    def generate_object_id(cls, just_uuid=False, length=12):
        """
        Generate a unique object ID for the model.
        This can be overridden by subclasses to provide custom ID generation.
        """
        
        # Built from base_table_name, never the resolved name, so an ID never
        # reveals which tenant (or environment) created it. 12 random hex
        # characters (48 bits) by default (Phase 3 record, P1).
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
        docs/archive/ORDER_NUMBER_HUMAN_READABLE_REQUEST.md), verified unique against
        the given GSI before being returned. Random, not a counter — the GSI
        check is what actually guarantees uniqueness, not the format itself.
        Raises RuntimeError if max_attempts is exhausted, which should be
        treated as a bug to investigate (e.g. the GSI query failing silently)
        rather than a routine retry outcome given the namespace size.
        """
        from src.config.tenant_settings import current_settings
        tenant_prefix = current_settings().order_number_prefix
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