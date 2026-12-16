import time
import base64
import json

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError
from functools import singledispatch
from decimal import Decimal

from src.config.config import config
from src.utils.utils import convert_floats_to_decimal, remove_none
from src.exceptions import TenantMismatchError
from src.utils.tenant_context import get_current_tenant
import logging
logger = logging.getLogger(__name__)

# ── Tenant barriers (docs/MULTI_TENANCY_ROADMAP.md; Phase 3 record 3.8 / P2) ─
# All tenants share one table per model per environment ("nh_Orders").
# Barrier 1: tenant_id is the partition key of every tenant table and of every
#            index on it (BaseModel.table_key_schema() / table_indexes()).
#            Every key, query and scan here adds the CURRENT tenant's id from
#            the tenant context, never the caller's, so a read or write can
#            only ever address the current tenant's records.
# Barrier 2: every record carries TENANT_FIELD. Writes set it from the tenant
#            context and refuse an item already carrying another tenant's id;
#            reads check it and raise TenantMismatchError on any other value.
#            Models carry it too, as a visible `tenant_id` attribute
#            (BaseModel.current_tenant_id()).
# Both barriers apply only when a model class is passed. A bare string table
# name gets neither, so tenant data must always be accessed through its model.
TENANT_FIELD = "tenant_id"


def resolve_table_name(cls_or_name):
    """Physical table name for a model class (resolved per request) or a raw string."""
    if isinstance(cls_or_name, str):
        return cls_or_name
    return cls_or_name.get_table_name()


def _is_tenant_scoped(cls_or_name):
    return not isinstance(cls_or_name, str) and getattr(cls_or_name, "tenant_scoped", False)


def _stamp_tenant(cls_or_name, item: dict) -> dict:
    """
    Return a copy of item stamped with the current tenant's id (tenant tables
    only). An item that already names a different tenant is refused: it means
    a model built for one tenant is being written under another.
    """
    if not _is_tenant_scoped(cls_or_name):
        return item
    tenant_id = get_current_tenant().tenant_id
    owner = item.get(TENANT_FIELD)
    if owner is not None and owner != tenant_id:
        logger.critical(
            "[tenant_mismatch_write] table=%s request_tenant=%s item_tenant=%s",
            resolve_table_name(cls_or_name), tenant_id, owner,
        )
        raise TenantMismatchError("Refusing to write another tenant's record")
    stamped = dict(item)
    stamped[TENANT_FIELD] = tenant_id
    return stamped


def check_tenant_items(cls_or_name, items):
    """
    Barrier 2 on read. For a tenant table, every raw item must carry the
    current tenant's id. Any other value (or none) raises TenantMismatchError;
    it means barrier 1 failed, so it is logged as critical. Returns the items
    unchanged (TENANT_FIELD kept). Raw dicts in, raw dicts out.
    """
    if not _is_tenant_scoped(cls_or_name):
        return list(items)
    tenant = get_current_tenant()
    checked = []
    for item in items:
        owner = item.get(TENANT_FIELD)
        if owner != tenant.tenant_id:
            logger.critical(
                "[tenant_mismatch] table=%s request_tenant=%s record_tenant=%s",
                resolve_table_name(cls_or_name), tenant.tenant_id, owner,
            )
            raise TenantMismatchError("Record does not belong to the current tenant")
        checked.append(item)
    return checked


def _to_models(cls_or_name, items):
    """Check tenant ownership, then build model instances (or return raw dicts for a string table)."""
    items = check_tenant_items(cls_or_name, items)
    if hasattr(cls_or_name, "from_dict"):
        return [cls_or_name.from_dict(item) for item in items]
    return items


def _encode_cursor(last_evaluated_key):
    """Encode a DynamoDB LastEvaluatedKey to an opaque URL-safe cursor string."""
    if not last_evaluated_key:
        return None
    return base64.urlsafe_b64encode(
        json.dumps(last_evaluated_key, default=str).encode()
    ).decode()


def _decode_cursor(cursor):
    """Decode a cursor string back to a DynamoDB ExclusiveStartKey dict."""
    if not cursor:
        return None
    try:
        raw = json.loads(base64.urlsafe_b64decode(cursor.encode()).decode())
        # DynamoDB key values stored as strings need to stay as strings (S type)
        return raw
    except Exception:
        raise ValueError("Invalid pagination cursor")

def table_key(cls_or_name, key):
    """
    The physical primary key for `key` (the model's own ID attribute, e.g.
    {"order_id": "orders_…"}). Tenant tables get tenant_id added from the
    tenant context; a key naming another tenant is refused.
    """
    if not _is_tenant_scoped(cls_or_name):
        return key
    tenant_id = get_current_tenant().tenant_id
    given = key.get(TENANT_FIELD)
    if given is not None and given != tenant_id:
        logger.critical(
            "[tenant_mismatch_key] table=%s request_tenant=%s key_tenant=%s",
            resolve_table_name(cls_or_name), tenant_id, given,
        )
        raise TenantMismatchError("Refusing a key for another tenant")
    physical = dict(key)
    physical[TENANT_FIELD] = tenant_id
    return physical


def _tenant_key_condition():
    return Key(TENANT_FIELD).eq(get_current_tenant().tenant_id)


def _start_key(cls_or_name, cursor):
    """A decoded cursor, pinned to the current tenant for a tenant table."""
    start = _decode_cursor(cursor)
    if start and _is_tenant_scoped(cls_or_name):
        start[TENANT_FIELD] = get_current_tenant().tenant_id
    return start


def _all_pages(operation, **kwargs):
    """Every item of a query or scan, following LastEvaluatedKey (each call returns at most 1 MB)."""
    items = []
    while True:
        response = operation(**kwargs)
        items.extend(response.get("Items", []))
        last = response.get("LastEvaluatedKey")
        if not last:
            return items
        kwargs["ExclusiveStartKey"] = last


def _index_query_kwargs(cls_or_name, index_name, conditions):
    """
    KeyConditionExpression (+ FilterExpression) for an index query.
    Tenant table: tenant_id + the index's declared attribute are the key;
    any other condition (e.g. a declared RANGE such as status) is a filter.
    """
    kwargs = {"IndexName": index_name}
    if not _is_tenant_scoped(cls_or_name):
        expr = None
        for name, value in conditions.items():
            cond = Key(name).eq(value)
            expr = cond if expr is None else expr & cond
        kwargs["KeyConditionExpression"] = expr
        return kwargs
    declared = cls_or_name.index_partition_attribute(index_name)
    if declared not in conditions:
        raise ValueError(f"{index_name} query needs a value for {declared!r}")
    kwargs["KeyConditionExpression"] = _tenant_key_condition() & Key(declared).eq(conditions[declared])
    rest = None
    for name, value in conditions.items():
        if name == declared:
            continue
        cond = Attr(name).eq(value)
        rest = cond if rest is None else rest & cond
    if rest is not None:
        kwargs["FilterExpression"] = rest
    return kwargs


_dynamodb = None
_table_cache: dict = {}


def get_dynamodb():
    """Lazily create and return the boto3 DynamoDB resource."""
    global _dynamodb
    if _dynamodb is not None:
        return _dynamodb

    env = config.get("ENVIRONMENT", "development")
    kwargs = {"region_name": config.get("AWS_REGION")}
    if env != "production":
        endpoint = config.get("DYNAMODB_HOST")
        if endpoint:
            kwargs["endpoint_url"] = endpoint
        ak = config.get("AWS_ACCESS_KEY_ID")
        sk = config.get("AWS_SECRET_ACCESS_KEY")
        if ak and sk:
            kwargs["aws_access_key_id"] = ak
            kwargs["aws_secret_access_key"] = sk

    _dynamodb = boto3.resource("dynamodb", **kwargs)
    return _dynamodb


def get_table(cls_or_name):
    """
    Accepts a model class (its table is resolved for the current request) or
    a string table name. Table objects are cached per physical name for the
    lifetime of the Lambda container, so tenants never share an entry.
    Raw access through the returned Table bypasses the tenant_id check; use
    check_tenant_items() on anything read that way.
    """
    table_name = resolve_table_name(cls_or_name)
    if table_name not in _table_cache:
        _table_cache[table_name] = get_dynamodb().Table(table_name)
    return _table_cache[table_name]

def get_item_by_key(cls_or_name, key, consistent=False):
    """
    Retrieve a single item by its primary key (the model's own ID; tenant_id
    is added for a tenant table). If a class is passed, returns an instance;
    if a string, returns a dict. consistent=True makes a strongly consistent
    read (sees every write that completed before it; costs twice the read
    capacity).
    """
    table = get_table(cls_or_name)
    response = table.get_item(Key=table_key(cls_or_name, key), ConsistentRead=bool(consistent))
    item = response.get("Item")
    if not item:
        return item
    return _to_models(cls_or_name, [item])[0]

#Search user by email
#users = query_by_gsi(User, "EmailIndex", "email", "someone@example.com")
# Search user by username
#users = query_by_gsi(User, "UsernameIndex", "username", "myusername")
def query_by_gsi(cls_or_name, index_name, key_name, key_value):
    """
    Query an index (e.g. 'EmailIndex' on 'email'), all pages. For a tenant
    table only the current tenant's records are searched. Returns model
    instances if cls_or_name has from_dict, else dicts.
    """
    return query_by_gsi_2(cls_or_name, index_name, **{key_name: key_value})


def query_by_gsi_2(cls_or_name, index_name, **key_conditions):
    """
    Query an index with one or more equality conditions, all pages. For a
    tenant table the index's declared attribute is the key and any other
    condition is applied as a filter (see _index_query_kwargs).
    """
    table = get_table(cls_or_name)
    items = _all_pages(table.query, **_index_query_kwargs(cls_or_name, index_name, key_conditions))
    return _to_models(cls_or_name, items)


def query_index_range(cls_or_name, index_name, low=None, high=None):
    """
    Every record (all pages) whose index attribute is between `low` and `high` (either may be None for an
    open end), sorted by that attribute. A tenant table's index is tenant_id (partition) + the declared
    attribute (sort), so only the current tenant's records are read. Raises ClientError if the index does
    not exist yet on the table (see scripts/add_gsi.py).
    """
    if not _is_tenant_scoped(cls_or_name):
        raise ValueError("query_index_range is for tenant tables")
    sort = cls_or_name.index_partition_attribute(index_name)
    condition = _tenant_key_condition()
    if low is not None and high is not None:
        condition &= Key(sort).between(low, high)
    elif low is not None:
        condition &= Key(sort).gte(low)
    elif high is not None:
        condition &= Key(sort).lte(high)
    items = _all_pages(get_table(cls_or_name).query, IndexName=index_name, KeyConditionExpression=condition)
    return _to_models(cls_or_name, items)


def scan_table(cls_or_name):
    """
    Every item of the table, all pages. For a tenant table this is a query on
    the current tenant's partition: other tenants' records are never read.
    """
    table = get_table(cls_or_name)
    if _is_tenant_scoped(cls_or_name):
        items = _all_pages(table.query, KeyConditionExpression=_tenant_key_condition())
    else:
        items = _all_pages(table.scan)
    return _to_models(cls_or_name, items)


def scan_by_attribute(cls_or_name, attr_name, attr_values):
    """
    Items where attr_name == attr_values (or is in the list), all pages.
    For a tenant table: a filtered query on the current tenant's partition.
    """
    table = get_table(cls_or_name)
    if isinstance(attr_values, list):
        expr = Attr(attr_name).is_in(attr_values)
    else:
        expr = Attr(attr_name).eq(attr_values)
    if _is_tenant_scoped(cls_or_name):
        items = _all_pages(table.query, KeyConditionExpression=_tenant_key_condition(), FilterExpression=expr)
    else:
        items = _all_pages(table.scan, FilterExpression=expr)
    return _to_models(cls_or_name, items)


def scan_table_paginated(
    cls_or_name,
    limit=20,
    cursor=None,
    filter_attr=None,
    filter_value=None,
    exclude_filter=False,
):
    """
    One page of the table.
    - limit: max items to return per page (capped by caller)
    - cursor: opaque string from a previous response's next_cursor
    - filter_attr / filter_value: optional FilterExpression
    - exclude_filter: when True, the filter becomes attr != value (ne) instead of eq
    Returns (items, next_cursor) — next_cursor is None on the last page.

    For a tenant table: a query on the current tenant's partition (other
    tenants' records are never read; a cursor is pinned to the tenant).
    DynamoDB applies Limit before FilterExpression, so with a filter a page
    may hold fewer items than limit even when has_more is True.
    """
    table = get_table(cls_or_name)
    kwargs = {"Limit": limit}
    start = _start_key(cls_or_name, cursor)
    if start:
        kwargs["ExclusiveStartKey"] = start
    if filter_attr is not None and filter_value is not None:
        expr = Attr(filter_attr).ne(filter_value) if exclude_filter else Attr(filter_attr).eq(filter_value)
        kwargs["FilterExpression"] = expr

    if _is_tenant_scoped(cls_or_name):
        response = table.query(KeyConditionExpression=_tenant_key_condition(), **kwargs)
    else:
        response = table.scan(**kwargs)
    items = response.get("Items", [])
    next_cursor = _encode_cursor(response.get("LastEvaluatedKey"))

    return _to_models(cls_or_name, items), next_cursor


def query_by_gsi_paginated(cls_or_name, index_name, key_name, key_value, limit=20, cursor=None):
    """
    One page of an index query (current tenant only for a tenant table).
    Returns (items, next_cursor) — next_cursor is None on the last page.
    """
    table = get_table(cls_or_name)
    kwargs = _index_query_kwargs(cls_or_name, index_name, {key_name: key_value})
    kwargs["Limit"] = limit
    start = _start_key(cls_or_name, cursor)
    if start:
        kwargs["ExclusiveStartKey"] = start

    response = table.query(**kwargs)
    items = response.get("Items", [])
    next_cursor = _encode_cursor(response.get("LastEvaluatedKey"))

    return _to_models(cls_or_name, items), next_cursor


def query_key_range(cls_or_name, sort_key, low, high, partition=None, start_key=None, limit=100,
                    newest_first=True, filter_expression=None):
    """
    One query over a key range of the table itself (not an index): for a tenant table the current
    tenant's rows whose `sort_key` is between low and high; for a platform table the rows of the
    `partition` value (its declared HASH key). Returns (models, last_evaluated_key). Used by the
    audit log, whose event ids sort by time.
    """
    table = get_table(cls_or_name)
    if _is_tenant_scoped(cls_or_name):
        partition_key, partition_value = TENANT_FIELD, get_current_tenant().tenant_id
    else:
        partition_key = cls_or_name.key_schema[0]["AttributeName"]
        partition_value = partition
    kwargs = {
        "KeyConditionExpression": Key(partition_key).eq(partition_value) & Key(sort_key).between(low, high),
        "ScanIndexForward": not newest_first,
        "Limit": limit,
    }
    if filter_expression is not None:
        kwargs["FilterExpression"] = filter_expression
    if start_key:
        kwargs["ExclusiveStartKey"] = start_key
    response = table.query(**kwargs)
    return _to_models(cls_or_name, response.get("Items", [])), response.get("LastEvaluatedKey")


def _index_only_key_attributes(cls_or_name):
    """Attributes that key an index but not the table itself."""
    if not hasattr(cls_or_name, "table_indexes"):
        return set()
    table_keys = {k["AttributeName"] for k in cls_or_name.table_key_schema()}
    return {
        k["AttributeName"]
        for index in cls_or_name.table_indexes()
        for k in index["KeySchema"]
    } - table_keys


def _prepare_item(cls_or_name, item):
    """
    The item as written: dict, tenant stamped, floats as Decimal, no None.

    Also drops an index key attribute whose value is "" (e.g. an item with no
    SKU): DynamoDB rejects an empty string in any
    key attribute, index keys included, so such a write used to fail
    (ValidationException; inherited from sw-db-lambda, found by the Phase 3
    live exit check, 3.D9: no offline test had created an item without SKU).
    Without the attribute the record just isn't in that (sparse) index, and
    models read the missing value back as their default. The table's own key
    attributes are never dropped: an empty ID still fails loudly.
    """
    if hasattr(item, "to_dict"):
        item = item.to_dict()
    item = remove_none(convert_floats_to_decimal(_stamp_tenant(cls_or_name, item)))
    for attr in _index_only_key_attributes(cls_or_name):
        if item.get(attr) == "":
            del item[attr]
    return item


def put_item(cls_or_name, item):
    """
    Put (create or update) an item in the table.
    Accepts a class instance or dict. For a tenant table the item is stamped
    with the current tenant's id, which is also its partition key.
    """
    table = get_table(cls_or_name)
    table.put_item(Item=_prepare_item(cls_or_name, item))


def read_back(cls_or_name, item):
    """
    `item` as a read would return it: the stored form (tenant stamped, floats as Decimal, no None) run
    through the model's from_dict, exactly like a scan or get does. Used to keep a cache in step with
    a write without another read: the cached copy has the same types as one read from the table.
    """
    return _to_models(cls_or_name, [_prepare_item(cls_or_name, item)])[0]


def put_item_if_absent(cls_or_name, item, condition_expr, values=None, names=None):
    """
    Conditional put — succeeds only if condition_expr evaluates true against
    the table (e.g. "attribute_not_exists(pk)" for an insert-if-absent /
    reserve-once semantic). Returns True if the write happened, False if the
    condition failed (item already existed). Unlike put_item(), this is
    opt-in and used only where a genuine single-use/exactly-once guarantee is
    required — every other table in this codebase relies on put_item()'s
    unconditional overwrite semantics.
    """
    table = get_table(cls_or_name)
    kwargs = {"ConditionExpression": condition_expr}
    if values:
        kwargs["ExpressionAttributeValues"] = convert_floats_to_decimal(values)
    if names:
        kwargs["ExpressionAttributeNames"] = names
    try:
        table.put_item(Item=_prepare_item(cls_or_name, item), **kwargs)
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


def enable_ttl(cls_or_name, attribute):
    """Turn on DynamoDB TTL for `attribute` (no-op if already enabled)."""
    table_name = resolve_table_name(cls_or_name)
    client = get_dynamodb().meta.client
    current = client.describe_time_to_live(TableName=table_name)["TimeToLiveDescription"]
    if current.get("TimeToLiveStatus") in ("ENABLED", "ENABLING"):
        return
    client.update_time_to_live(
        TableName=table_name, TimeToLiveSpecification={"Enabled": True, "AttributeName": attribute}
    )


def update_item(cls_or_name, key, update_expression, values=None, names=None, condition=None, return_values="NONE"):
    """
    Atomic UpdateItem on one item (its primary key; tenant_id is added for a
    tenant table). Used where a read-then-write would lose concurrent changes
    (login counters, rate-limit buckets, session attempts).

    Returns the attributes asked for by `return_values` ({} for "NONE"), or
    None when `condition` is false (nothing was written).
    """
    kwargs = {
        "Key": table_key(cls_or_name, key),
        "UpdateExpression": update_expression,
        "ReturnValues": return_values,
    }
    if values:
        kwargs["ExpressionAttributeValues"] = convert_floats_to_decimal(values)
    if names:
        kwargs["ExpressionAttributeNames"] = names
    if condition:
        kwargs["ConditionExpression"] = condition
    try:
        response = get_table(cls_or_name).update_item(**kwargs)
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return None
        raise
    return response.get("Attributes") or {}


def transact_put(puts):
    """
    Write several items, possibly across tables, all-or-nothing.
    puts: list of (model_cls, item, condition_expr or None).
    Returns None on success. If DynamoDB cancels the transaction, returns one
    reason code per put, in order (e.g. ["ConditionalCheckFailed", "None"]).
    """
    return transact_write([("put", cls_or_name, item, condition_expr) for cls_or_name, item, condition_expr in puts])


def transact_write(ops):
    """
    Puts and deletes, possibly across tables, all-or-nothing.
    ops: list of ("put", model_cls, item, condition_expr or None) or
         ("delete", model_cls, key_dict, condition_expr or None); an op may carry a fifth element, the
         ExpressionAttributeValues its condition uses (e.g. {":expected": "..."}).
    Returns None on success, or one reason code per op, in order, when
    DynamoDB cancels the transaction.
    """
    actions = []
    for kind, cls_or_name, item, condition_expr, *rest in ops:
        if kind == "put":
            action = {
                "TableName": get_table(cls_or_name).name,
                "Item": _prepare_item(cls_or_name, item),
            }
        elif kind == "delete":
            action = {"TableName": get_table(cls_or_name).name, "Key": table_key(cls_or_name, item)}
        else:
            raise ValueError(f"unknown transaction op {kind!r}")
        if condition_expr:
            action["ConditionExpression"] = condition_expr
            if rest and rest[0]:
                action["ExpressionAttributeValues"] = convert_floats_to_decimal(rest[0])
        actions.append({"Put" if kind == "put" else "Delete": action})

    # The resource's client accepts plain Python values (no {"S": ...} wrapping).
    client = get_dynamodb().meta.client
    try:
        client.transact_write_items(TransactItems=actions)
        return None
    except ClientError as e:
        if e.response["Error"]["Code"] != "TransactionCanceledException":
            raise
        reasons = e.response.get("CancellationReasons")
        if not reasons:
            raise
        return [r.get("Code") for r in reasons]


def delete_item(cls_or_name, key):
    """
    Delete an item by its primary key (the model's own ID). For a tenant
    table the current tenant's id is part of the key, so only the current
    tenant's record can ever be deleted; another tenant's record with the
    same ID is a different item and is untouched. Deleting a missing key is
    a no-op.
    """
    get_table(cls_or_name).delete_item(Key=table_key(cls_or_name, key))
    
 # Ensure the table exists, creating it if necessary. 
 # each index should be a dict with 'IndexName', 'KeySchema', 'Projection', and 'ProvisionedThroughput'.
 # @param cls: The class that defines the table schema.
 # @param key_schema: The key schema for the table.
 # @param attribute_definitions: The attribute definitions for the table.
 # @param global_secondary_indexes: Optional list of global secondary indexes. 
 # @param provisioned_throughput: Optional provisioned throughput settings.
 # @param  billing_mode='PAY_PER_REQUEST' or 'PROVISIONED' // see dynamodb doc @https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-dynamodb-table.html?#cfn-dynamodb-table-billingmode
 # @raises ClientError: If the table creation fails.
TABLE_WAIT_DELAY_SECONDS = 1
TABLE_WAIT_MAX_ATTEMPTS = 120      # up to two minutes per table


def ensure_table(cls, key_schema, attribute_definitions, global_secondary_indexes=None, provisioned_throughput=None,  billing_mode='PAY_PER_REQUEST'):
    """
    Create the table if it does not exist (boto3 version).
    """
    """
    Create the table if it does not exist.
    Supports both PAY_PER_REQUEST and PROVISIONED billing modes.
    """
    try:
        table = get_table(cls.get_table_name())
        table.load()
        return table

    except ClientError as e:
        if e.response['Error']['Code'] != 'ResourceNotFoundException':
            raise

    params = {
        'TableName': cls.get_table_name(),
        'KeySchema': key_schema,
        'AttributeDefinitions': attribute_definitions,
        'BillingMode': billing_mode,
    }

    gsis = []
    if global_secondary_indexes:
        for gsi in global_secondary_indexes:
            gsi_copy = dict(gsi)

            if billing_mode == 'PAY_PER_REQUEST':
                # Remove provisioned throughput for on-demand tables
                gsi_copy.pop('ProvisionedThroughput', None)
            else:
                # Ensure throughput exists for provisioned tables
                if 'ProvisionedThroughput' not in gsi_copy:
                    gsi_copy['ProvisionedThroughput'] = provisioned_throughput or {
                        'ReadCapacityUnits': 1,
                        'WriteCapacityUnits': 1
                    }

            gsis.append(gsi_copy)

    if gsis:
        params['GlobalSecondaryIndexes'] = gsis

    if billing_mode == 'PROVISIONED':
        params['ProvisionedThroughput'] = provisioned_throughput or {
            'ReadCapacityUnits': 1,
            'WriteCapacityUnits': 1
        }

    dynamodb = get_dynamodb()
    dynamodb.create_table(**params)

    table = dynamodb.Table(cls.get_table_name())
    # boto3's default waiter polls every 20 s, which made 21 tables take 7 minutes (a request longer than most
    # clients wait). A table is usually there within a second or two.
    table.wait_until_exists(WaiterConfig={"Delay": TABLE_WAIT_DELAY_SECONDS, "MaxAttempts": TABLE_WAIT_MAX_ATTEMPTS})
    return table
        
def delete_table(cls):
    """
    Delete the table if it exists.
    """
    try:
        table = get_table(cls.get_table_name())
        table.delete()
        table.wait_until_not_exists(WaiterConfig={"Delay": TABLE_WAIT_DELAY_SECONDS, "MaxAttempts": TABLE_WAIT_MAX_ATTEMPTS})
    except ClientError as e:
        if e.response['Error']['Code'] != 'ResourceNotFoundException':
            raise

def table_exist(cls):
    """
    Check if a table exists.
    """
    try:
        table = get_table(cls.get_table_name())
        table.load()  # Will raise ResourceNotFoundException if not exists
        return True
    except ClientError as e:
        if e.response['Error']['Code'] == 'ResourceNotFoundException':
            return False
        else:
            raise


def wait_until_table_active(table_name, poll_seconds=5, timeout_seconds=900):
    dynamodb = get_dynamodb()
    client = dynamodb.meta.client

    start = time.time()
    while True:
        resp = client.describe_table(TableName=table_name)
        status = resp["Table"]["TableStatus"]

        if status == "ACTIVE":
            return resp

        if time.time() - start > timeout_seconds:
            raise TimeoutError(f"Timed out waiting for table {table_name} to become ACTIVE")

        time.sleep(poll_seconds)

     
def update_table_definition(
    cls,
    new_attribute_definitions=None,
    new_global_secondary_indexes=None,
    new_provisioned_throughput=None,
    new_billing_mode="PAY_PER_REQUEST",
    new_on_demand_throughput=None,
):
    """
    Update the table definition: add new attribute definitions, GSIs, or change throughput.
    Only supports adding new GSIs or updating throughput (DynamoDB limitation).
    usage:
    update_table_definition(
        cls,
        new_attribute_definitions=[{'AttributeName': 'new_attr', 'AttributeType': 'S'}],
        new_global_secondary_indexes=[
            {
                'IndexName': 'NewIndex',
                'KeySchema': [{'AttributeName': 'new_attr', 'KeyType': 'HASH'}],
                'Projection': {'ProjectionType': 'ALL'},
                'ProvisionedThroughput': {
                    'ReadCapacityUnits': 1,
                    'WriteCapacityUnits': 1
                    }
            }
        ],
        new_provisioned_throughput={
            'ReadCapacityUnits': 5,
            'WriteCapacityUnits': 5
        }
    )                

    Notes:
    - Only one UpdateTable operation can be in progress at a time.
    - Only one GSI can be created or deleted per UpdateTable call.
    """

    dynamodb = get_dynamodb()
    table = dynamodb.Table(cls.get_table_name())
    client = dynamodb.meta.client

    # Optional: switch billing mode first
    if new_billing_mode:
        update_kwargs = {"TableName": cls.get_table_name(), "BillingMode": new_billing_mode}

        if new_billing_mode == "PROVISIONED":
            update_kwargs["ProvisionedThroughput"] = new_provisioned_throughput or {
                "ReadCapacityUnits": 1,
                "WriteCapacityUnits": 1,
            }
        elif new_billing_mode == "PAY_PER_REQUEST":
            # Do not include ProvisionedThroughput in PAY_PER_REQUEST mode
            if new_on_demand_throughput:
                update_kwargs["OnDemandThroughput"] = new_on_demand_throughput

        client.update_table(**update_kwargs)
        wait_until_table_active(cls.get_table_name())

    # Optional: update throughput for existing table
    if new_provisioned_throughput:
        client.update_table(
            TableName=cls.get_table_name(),
            ProvisionedThroughput=new_provisioned_throughput
        )
        wait_until_table_active(cls.get_table_name())

    # Optional: update on-demand throughput caps, if you use them
    if new_on_demand_throughput:
        client.update_table(
            TableName=cls.get_table_name(),
            OnDemandThroughput=new_on_demand_throughput
        )
        wait_until_table_active(cls.get_table_name())

    # Optional: add GSIs one at a time
    if new_global_secondary_indexes:
        for gsi in new_global_secondary_indexes:
            gsi_copy = dict(gsi)

            billing_mode = getattr(cls, "billing_mode", "PAY_PER_REQUEST")

            if billing_mode == "PAY_PER_REQUEST":
                gsi_copy.pop("ProvisionedThroughput", None)
            else:
                if "ProvisionedThroughput" not in gsi_copy:
                    gsi_copy["ProvisionedThroughput"] = new_provisioned_throughput or {
                        "ReadCapacityUnits": 1,
                        "WriteCapacityUnits": 1,
                    }

            try:
                client.update_table(
                    TableName=cls.get_table_name(),
                    AttributeDefinitions=new_attribute_definitions or [],
                    GlobalSecondaryIndexUpdates=[
                        {
                            "Create": gsi_copy
                        }
                    ]
                )
                wait_until_table_active(cls.get_table_name())

            except ClientError as e:
                if e.response["Error"]["Code"] == "ResourceInUseException":
                    continue
                raise