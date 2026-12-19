"""
Offboarding a tenant (Phase 7, docs/multi-tenancy/PHASE_07_TENANT_LIFECYCLE.md): export, retention, deletion.

    export_tenant(tenant)         every record of the tenant, one JSON-lines file per table, plus the registry row and
                                  a manifest, written to the private offboarding bucket (owner answer 7.Q2). The
                                  manifest is written last: a prefix without `manifest.json` is an incomplete export.
    export_exists(location)       whether that manifest is really in the bucket (checked again before any deletion)
    delete_tenant_data(tenant)    deletes the tenant's records in every shared table, its API keys and staff sessions,
                                  and returns the counts. The registry row is kept by the caller as `deleted`.

An export contains everything the tenant stored, including password hashes and key-less metadata: the bucket must
stay private, encrypted and readable by platform operators only (deploy/s3/offboarding-bucket-policy.json).
Records are read one table at a time into memory: fine for a tenant of this size, a streaming export is the change to
make if one ever outgrows a Lambda's memory.
"""
import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone

from src.config.config import config
from src.dao.tenant.tenant_api_key_dao import TenantApiKeyDAO
from src.exceptions import ExportFailedError
from src.models.tenant.staff_session import StaffSession
from src.models.tenant.tenant_api_key import TenantApiKey
from src.services.dynamodb_service import _all_pages, _tenant_key_condition, check_tenant_items, delete_item, get_table, \
    scan_by_attribute
from src.utils.tenant_context import tenant_scope
from src.core.base_logic import BaseLogic
from src.business_logic.tenant.db_setup import DbSetup
from src.business_logic.constants import EXPORT_FORMAT

logger = logging.getLogger(__name__)


class TenantLifecycle(BaseLogic):
    """Offboarding a tenant (Phase 7, docs/multi-tenancy/PHASE_07_TENANT_LIFECYCLE.md)."""

    @classmethod
    def _s3(cls):
        import boto3  # only an export / offboarding reads or writes S3: not imported for ordinary requests
        return boto3.client("s3", region_name=config.get("AWS_REGION", "ca-central-1"))

    @classmethod
    def now(cls):
        return datetime.now(timezone.utc)

    @classmethod
    def retention_deadline(cls, started_at=None):
        """The earliest moment a tenant offboarded at `started_at` (now) may have its records deleted."""
        return (started_at or cls.now()) + timedelta(days=config["LIFECYCLE"]["OFFBOARDING_RETENTION_DAYS"])

    @classmethod
    def parse_time(cls, text):
        moment = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
        return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)

    @classmethod
    def _put(cls, client, bucket, key, body):
        args = {"Bucket": bucket, "Key": key, "Body": body, "ContentType": "application/json"}
        kms = config["LIFECYCLE"]["OFFBOARDING_KMS_KEY_ID"]
        if kms:
            args.update(ServerSideEncryption="aws:kms", SSEKMSKeyId=kms)
        else:
            args.update(ServerSideEncryption="AES256")  # explicit, so a bucket policy that denies unencrypted puts passes
        client.put_object(**args)

    @classmethod
    def _lines(cls, items):
        return ("\n".join(json.dumps(i, default=str, sort_keys=True) for i in items) + "\n") if items else ""

    @classmethod
    def export_tenant(cls, tenant):
        """Write the tenant's records to the offboarding bucket. Returns {"location", "bucket", "prefix", "tables"}.
        Raises ExportFailedError (nothing about the tenant has changed) if anything cannot be read or written."""
        bucket = config["LIFECYCLE"]["OFFBOARDING_BUCKET"]
        stamp = cls.now()
        prefix = f"tenants/{tenant.tenant_id}/{stamp:%Y%m%dT%H%M%SZ}/"
        tables = []
        try:
            client = cls._s3()
            with tenant_scope(tenant):
                for model in DbSetup.tenant_tables():
                    items = _all_pages(get_table(model).query, KeyConditionExpression=_tenant_key_condition())
                    check_tenant_items(model, items)
                    body = cls._lines(items).encode("utf-8")
                    key = f"{prefix}{model.base_table_name}.jsonl"
                    cls._put(client, bucket, key, body)
                    tables.append({"table": model.base_table_name, "items": len(items), "bytes": len(body),
                                   "sha256": hashlib.sha256(body).hexdigest(), "key": key})
            registry = tenant.to_dict()
            registry["api_keys"] = [{"key_id": k.key_id, "scope": k.scope, "status": k.status, "label": k.label,
                                     "created_at": k.created_at, "revoked_at": k.revoked_at}
                                    for k in TenantApiKeyDAO.list_for_tenant(tenant.tenant_id)]
            cls._put(client, bucket, f"{prefix}_tenant.json", json.dumps(registry, default=str, sort_keys=True).encode("utf-8"))
            manifest = {"format": EXPORT_FORMAT, "tenant_id": tenant.tenant_id, "exported_at": stamp.isoformat(),
                        "tables": tables}
            cls._put(client, bucket, f"{prefix}manifest.json", json.dumps(manifest, sort_keys=True).encode("utf-8"))
        except ExportFailedError:
            raise
        except Exception as e:  # noqa: BLE001 - any read or write failure means no usable export
            logger.error("[tenant_export_failed] tenant=%s bucket=%s: %s", tenant.tenant_id, bucket, e, exc_info=True)
            raise ExportFailedError("The export could not be written; nothing was changed", error_code="EXPORT_FAILED") from e
        return {"location": f"s3://{bucket}/{prefix}", "bucket": bucket, "prefix": prefix, "tables": tables}

    @classmethod
    def export_exists(cls, location):
        """True when `location` (s3://bucket/prefix/) holds a manifest.json."""
        if not location or not str(location).startswith("s3://"):
            return False
        bucket, _, prefix = str(location)[5:].partition("/")
        try:
            cls._s3().head_object(Bucket=bucket, Key=f"{prefix}manifest.json")
            return True
        except Exception:  # noqa: BLE001 - missing, forbidden or unreachable: all mean "not proven"
            return False

    @classmethod
    def delete_tenant_data(cls, tenant):
        """Delete the tenant's records in every shared table, then its API keys and staff sessions. Returns the counts.
        Only this tenant's partition is touched. The caller has already checked status, retention and the export."""
        counts = {}
        with tenant_scope(tenant):
            for model in DbSetup.tenant_tables():
                table = get_table(model)
                names = [k["AttributeName"] for k in table.key_schema]
                placeholders = {f"#k{i}": n for i, n in enumerate(names)}
                items = _all_pages(table.query, KeyConditionExpression=_tenant_key_condition(),
                                   ProjectionExpression=", ".join(placeholders), ExpressionAttributeNames=placeholders)
                with table.batch_writer() as batch:
                    for item in items:
                        batch.delete_item(Key={n: item[n] for n in names})
                counts[model.base_table_name] = len(items)
        keys = scan_by_attribute(TenantApiKey, "tenant_id", tenant.tenant_id)
        for key in keys:
            delete_item(TenantApiKey, {"key_hash": key.key_hash})
        counts["TenantApiKeys"] = len(keys)
        sessions = scan_by_attribute(StaffSession, "tenant_id", tenant.tenant_id)
        for session in sessions:
            delete_item(StaffSession, {"token_hash": session.token_hash})
        counts["StaffSessions"] = len(sessions)
        return counts
