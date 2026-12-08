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

# ── Tenant barriers (docs/MULTI_TENANCY_ROADMAP.md, Phase 1) ────────────────
# Barrier 1: table names resolve per request to the tenant's own tables
#            (BaseModel.get_table_name()).
# Barrier 2: every record in a tenant table carries TENANT_FIELD. Writes
#            set it from the tenant context and refuse an item already
#            carrying another tenant's id; reads check it and raise
#            TenantMismatchError on any other value. Models carry it too, as
#            a visible `tenant_id` attribute (BaseModel.current_tenant_id()).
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
    current tenant's id. A record with no id is accepted only for a tenant
    flagged allow_untagged_records (Sweet Vanilla before its backfill,
    roadmap Phase 10). Any other value raises TenantMismatchError; it means
    barrier 1 failed, so it is logged as critical. Returns the items
    unchanged (TENANT_FIELD kept). Raw dicts in, raw dicts out.
    """
    if not _is_tenant_scoped(cls_or_name):
        return list(items)
    tenant = get_current_tenant()
    checked = []
    for item in items:
        owner = item.get(TENANT_FIELD)
        if owner != tenant.tenant_id and not (owner is None and getattr(tenant, "allow_untagged_records", False)):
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
    Retrieve a single item by its primary key.
    If a class is passed, returns an instance; if a string, returns a dict.
    consistent=True makes a strongly consistent read (sees every write that
    completed before it; costs twice the read capacity).
    """
    table = get_table(cls_or_name)
    response = table.get_item(Key=key, ConsistentRead=bool(consistent))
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
    Query the table using a Global Secondary Index (GSI).
    - cls_or_name: model class or table name
    - index_name: name of the GSI (e.g., 'EmailIndex')
    - key_name: attribute to query (e.g., 'email')
    - key_value: value to search for
    Returns model instances if cls_or_name has from_dict, else dicts.
    """
    table = get_table(cls_or_name)
    response = table.query(
        IndexName=index_name,
        KeyConditionExpression=boto3.dynamodb.conditions.Key(key_name).eq(key_value)
    )
    items = response.get("Items", [])
    return _to_models(cls_or_name, items)


def query_by_gsi_2(cls_or_name, index_name, **key_conditions):
    """
    Scan the table using a Global Secondary Index (GSI).
    - cls_or_name: model class or table name
    - index_name: name of the GSI (e.g., 'EmailIndex')
    - key_conditions: conditions to filter results
    Returns model instances if cls_or_name has from_dict, else dicts.
    """
    table = get_table(cls_or_name)
    # Build KeyConditionExpression for multiple keys
    expr = None
    for key, value in key_conditions.items():
        cond = Key(key).eq(value)
        expr = cond if expr is None else expr & cond

    response = table.query(
        IndexName=index_name,
        KeyConditionExpression=expr
    )
    items = response.get("Items", [])
    return _to_models(cls_or_name, items)

    
def scan_table(cls_or_name):
    """
    Scan the entire table and return all items.
    If a class is passed, returns instances; if a string, returns dicts.
    """
    table = get_table(cls_or_name)
    response = table.scan()
    items = response.get("Items", [])
    return _to_models(cls_or_name, items)

def scan_by_attribute(cls_or_name, attr_name, attr_values):
    """
    Scan the table for items where attr_name == attr_value or in attr_values.
    If a class is passed, returns instances; if a string, returns dicts.
    """
    table = get_table(cls_or_name)
    if not isinstance(attr_values, list):
        response = table.scan(
            FilterExpression=Attr(attr_name).eq(attr_values)
        )
    else:
        response = table.scan(
            FilterExpression=Attr(attr_name).is_in(attr_values)
        )
    items = response.get("Items", [])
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
    Paginated table scan.
    - limit: max items to return per page (capped by caller)
    - cursor: opaque string from a previous response's next_cursor
    - filter_attr / filter_value: optional FilterExpression
    - exclude_filter: when True, the filter becomes attr != value (ne) instead of eq
    Returns (items, next_cursor) — next_cursor is None on the last page.

    Note: DynamoDB applies Limit *before* FilterExpression, so a page may
    return fewer items than limit even when has_more is True.  For strict
    page sizes use the Python-filter + offset-cursor path in the handler.
    """
    table = get_table(cls_or_name)
    kwargs = {"Limit": limit}
    if cursor:
        kwargs["ExclusiveStartKey"] = _decode_cursor(cursor)
    if filter_attr is not None and filter_value is not None:
        expr = Attr(filter_attr).ne(filter_value) if exclude_filter else Attr(filter_attr).eq(filter_value)
        kwargs["FilterExpression"] = expr

    response = table.scan(**kwargs)
    items = response.get("Items", [])
    next_cursor = _encode_cursor(response.get("LastEvaluatedKey"))

    return _to_models(cls_or_name, items), next_cursor


def query_by_gsi_paginated(cls_or_name, index_name, key_name, key_value, limit=20, cursor=None):
    """
    Paginated GSI query.
    - limit: max items per page
    - cursor: opaque string from a previous response's next_cursor
    Returns (items, next_cursor) — next_cursor is None on the last page.
    """
    table = get_table(cls_or_name)
    kwargs = {
        "IndexName": index_name,
        "KeyConditionExpression": Key(key_name).eq(key_value),
        "Limit": limit,
    }
    if cursor:
        kwargs["ExclusiveStartKey"] = _decode_cursor(cursor)

    response = table.query(**kwargs)
    items = response.get("Items", [])
    next_cursor = _encode_cursor(response.get("LastEvaluatedKey"))

    return _to_models(cls_or_name, items), next_cursor


def put_item(cls_or_name, item):
    """
    Put (create or update) an item in the table.
    Accepts a class instance or dict.
    """
    table = get_table(cls_or_name)
    if hasattr(item, "to_dict"):
        item = item.to_dict()
    item = _stamp_tenant(cls_or_name, item)
    item = convert_floats_to_decimal(item)
    item = remove_none(item)  # Ensure no None values are present
    logger.debug("DEBUG DynamoDB item:", item)  # Add this line
    table.put_item(Item=item)


def put_item_if_absent(cls_or_name, item, condition_expr):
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
    if hasattr(item, "to_dict"):
        item = item.to_dict()
    item = _stamp_tenant(cls_or_name, item)
    item = convert_floats_to_decimal(item)
    item = remove_none(item)
    try:
        table.put_item(Item=item, ConditionExpression=condition_expr)
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


def transact_put(puts):
    """
    Write several items, possibly across tables, all-or-nothing.
    puts: list of (model_cls, item, condition_expr or None).
    Returns None on success. If DynamoDB cancels the transaction, returns one
    reason code per put, in order (e.g. ["ConditionalCheckFailed", "None"]).
    """
    actions = []
    for cls_or_name, item, condition_expr in puts:
        if hasattr(item, "to_dict"):
            item = item.to_dict()
        put = {
            "TableName": get_table(cls_or_name).name,
            "Item": remove_none(convert_floats_to_decimal(_stamp_tenant(cls_or_name, item))),
        }
        if condition_expr:
            put["ConditionExpression"] = condition_expr
        actions.append({"Put": put})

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
    Delete an item by its primary key.

    Barrier 2 on delete: for a tenant table the delete is conditional on the
    record belonging to the current tenant (or not existing, so deleting a
    missing key stays a no-op). A record owned by another tenant is not
    deleted and raises TenantMismatchError. A tenant flagged
    allow_untagged_records may also delete records with no tenant_id.
    """
    table = get_table(cls_or_name)
    if not _is_tenant_scoped(cls_or_name):
        table.delete_item(Key=key)
        return
    tenant = get_current_tenant()
    pk = cls_or_name.key_schema[0]["AttributeName"]
    condition = Attr(pk).not_exists() | Attr(TENANT_FIELD).eq(tenant.tenant_id)
    if getattr(tenant, "allow_untagged_records", False):
        condition = condition | Attr(TENANT_FIELD).not_exists()
    try:
        table.delete_item(Key=key, ConditionExpression=condition)
    except ClientError as e:
        if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        logger.critical(
            "[tenant_mismatch_delete] table=%s request_tenant=%s key=%s",
            resolve_table_name(cls_or_name), tenant.tenant_id, key,
        )
        raise TenantMismatchError("Refusing to delete another tenant's record")
    
 # Ensure the table exists, creating it if necessary. 
 # each index should be a dict with 'IndexName', 'KeySchema', 'Projection', and 'ProvisionedThroughput'.
 # @param cls: The class that defines the table schema.
 # @param key_schema: The key schema for the table.
 # @param attribute_definitions: The attribute definitions for the table.
 # @param global_secondary_indexes: Optional list of global secondary indexes. 
 # @param provisioned_throughput: Optional provisioned throughput settings.
 # @param  billing_mode='PAY_PER_REQUEST' or 'PROVISIONED' // see dynamodb doc @https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-dynamodb-table.html?#cfn-dynamodb-table-billingmode
 # @raises ClientError: If the table creation fails.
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
    table.wait_until_exists()
    return table
        
def delete_table(cls):
    """
    Delete the table if it exists.
    """
    try:
        table = get_table(cls.get_table_name())
        table.delete()
        table.wait_until_not_exists()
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