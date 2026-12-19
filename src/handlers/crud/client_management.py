"""
Clients on BaseHandler (docs/new/CLIENT_INVOICE_PAYMENT_HANDLERS.md).

The standard routes (list, get, find by email / phone / status, create, update) and their schemas come from
BaseHandler and the Client model. Specific to clients: the typed billing address, merged accounts hidden from the
list, the duplicate hint on a single read, notes, store credit, and merging duplicate accounts (the multi-record
rules are in src/business_logic/customer/client_logic.py).

What changes for a caller:
  - a body field the API doesn't know is refused (400 VALIDATION_FAILED, per-field errors[]); update used to set
    anything on the record; `merged_into` and `notes` can't be written through create/update fields (notes: add-note);
  - email and phone are validated on update too, and a bad value is a 400 (it was a 500 on create);
  - `status` is `active`, `inactive` or `deleted` (`merged` only comes from a merge);
  - `GET /get/by/<action>/<value>` is deprecated: use `GET /email/<value>`, `/phone_number/<value>` or `/id/<value>`
    (they list every match: duplicates awaiting a merge are real).
"""
from quart import request

from src.dao.customer.client_dao import ClientDAO
from src.exceptions import ValidationFailed
from src.core.base_handler import BaseHandler, endpoint
from src.models.customer.client import Client
from src.models.constants import ClientStatus, ClientType
from src.core.api.lookup import Lookup
from src.core.api.request_schema import parse_body
from src.core.api.response import created, error_response, ok
from src.core.api.schema import Bool, DateTime, Email, Enum, Field, ListOf, Money, Obj, Phone, Schema, Str
from src.business_logic.customer.client_logic import ClientLogic
from src.business_logic.tenant.features import Features

STATUS = Enum((ClientStatus.ACTIVE, ClientStatus.INACTIVE, ClientStatus.DELETED))
ADDRESS = Obj(
    required=True,
    address_id=Str(max_length=64, nullable=True),
    civic_number=Str(required=True, allow_blank=False, max_length=30),
    street_name=Str(required=True, allow_blank=False, max_length=120),
    town=Str(required=True, allow_blank=False, max_length=120),
    province=Str(required=True, allow_blank=False, max_length=120),
    postal_code=Str(required=True, allow_blank=False, max_length=20),
    country=Str(max_length=120, nullable=True),
    latitude=Str(nullable=True), longitude=Str(nullable=True),     # never geocoded for a client: kept as sent
    geocode_source=Str(max_length=20, nullable=True),
)
NOTE = Obj(note=Str(required=True, allow_blank=False, max_length=5000), user_id=Str(max_length=64, nullable=True))


class Notes(Field):
    """On create: one note as text, or a list of `{note}` objects."""

    def clean(self, value):
        if isinstance(value, str):
            return [{"note": value}] if value.strip() else []
        return ListOf(NOTE, max_items=100).clean(value)


class AddNote(Schema):
    note = Str(allow_blank=False, max_length=5000)
    notes = Obj(note=Str(required=True, allow_blank=False, max_length=5000))     # legacy shape: {"notes": {"note": "..."}}


class MergeRequest(Schema):
    primary_id = Str(max_length=64)
    secondary_ids = ListOf(Str(max_length=64, allow_blank=False), max_items=100)
    secondary_id = Str(max_length=64)                    # legacy single form
    confirm = Bool(required=True)


class CreditRequest(Schema):
    amount = Money(required=True)
    reason = Str(required=True, allow_blank=False, max_length=500)
    source_payment_id = Str(max_length=64, nullable=True)
    valid_until = DateTime(nullable=True)


class ClientHandler(BaseHandler):
    blueprint_name = "client_management"
    model = Client
    dao = ClientDAO
    field_rules = {
        "first_name": Str(required=True, allow_blank=False, max_length=120),
        "last_name": Str(required=True, allow_blank=False, max_length=120),
        "email": Email(required=True, max_length=254),
        "phone_number": Phone(required=True, max_length=20),
        "billing_address": ADDRESS,
        "client_type": Enum(ClientType),
        "status": STATUS,
        "notes": Notes(),
    }
    readonly = ("merged_into",)
    show = ("credit_balance",)
    searchable = ("first_name", "last_name", "email", "phone_number")
    filters = ("status", "client_type")
    sortable = ("first_name", "last_name", "email", "created_at", "status")
    default_sort = ("last_name", "first_name")
    list_params = ("include_merged",)
    exposes = ("list", "get", "create", "update")
    audit_mask = ("email", "phone_number", "billing_address", "notes")     # personal data: an update says it changed, not to what
    lookups = {
        "email": Lookup(),                                   # not unique: duplicates wait for a merge
        "phone_number": Lookup(),
        "status": Lookup(values=(*STATUS.allowed, ClientStatus.MERGED)),
    }
    label = "Client"
    resource = "clients"

    # ----- hooks -------------------------------------------------------------------------------------

    def build(self, data):
        client = super().build(data)
        client.addNotes("Client record created")
        return client

    def apply(self, record, data):
        if "notes" in data:
            raise ValidationFailed("notes can't be replaced: add one with PUT /api/clients/<client_id>/add-note")
        super().apply(record, data)

    async def list_records(self, query):
        """Merged accounts no longer own anything, so they are hidden unless asked for (?include_merged=true, or ?status=merged)."""
        show_merged = (request.args.get("include_merged") or "").lower() == "true" or query.filters.get("status") == ClientStatus.MERGED
        records = self.records()
        return await self._page(records if show_merged else [c for c in records if c.status != ClientStatus.MERGED], query)

    def dump_one(self, record):
        shown = super().dump_one(record)
        hint = ClientLogic.duplicate_hint(record, self.records())
        if hint:
            shown["duplicate_hint"] = hint
        return shown

    # ----- legacy read -------------------------------------------------------------------------------

    @endpoint("/get/by/<action>/<action_value>", methods=["GET"], operation="clients.get_by")
    async def get_by(self, action, action_value):
        """Deprecated: one client by id, email or phone (a merged one last). Use GET /email/<v>, /phone_number/<v>, /id/<v>."""
        if action not in ("id", "email", "phone"):
            return await error_response("Invalid action specified", 400)
        if action == "id":
            client = self.dao.get({"client_id": action_value})
        else:
            client = ClientLogic.pick_one(self.find_by("email" if action == "email" else "phone_number", action_value))
        if not client:
            return await error_response("Client not found", 404)
        return await ok(self.response_schema.dump(client), "client record successfully fetched")

    # ----- notes -------------------------------------------------------------------------------------

    @endpoint("/<client_id>/add-note", methods=["PUT", "POST"], operation="clients.add_note")
    async def add_note(self, client_id):
        data = await parse_body(AddNote)
        text = data.get("note") or (data.get("notes") or {}).get("note")
        if not text:
            return await error_response("No note provided", 400)
        client = self.dao.get({"client_id": client_id})
        if not client:
            return await self._not_found()
        before = self.audit_snapshot(client)
        client.addNotes(text)
        self.save_audited(client, "update", before)
        return await ok(self.response_schema.dump(client), "client note added")

    # ----- merging duplicates ------------------------------------------------------------------------

    @endpoint("/<client_id>/merge-preview", methods=["GET"], operation="clients.merge_preview")
    async def merge_preview(self, client_id):
        ids = [s.strip() for raw in request.args.getlist("secondary_id") for s in raw.split(",") if s.strip()]
        if not ids:
            return await error_response("At least one secondary_id query param is required", 400)
        return await ok(ClientLogic.preview(client_id, ids), "Merge preview ready")

    @endpoint("/<client_id>/merge", methods=["POST"], operation="clients.merge")
    async def merge(self, client_id):
        data = await parse_body(MergeRequest)
        if not data["confirm"]:
            return await error_response("confirm: true must be present in the request body", 400)
        primary_id = data.get("primary_id") or client_id
        if primary_id != client_id:
            return await error_response("primary_id must be the client in the URL", 400)
        ids = data.get("secondary_ids") or ([data["secondary_id"]] if data.get("secondary_id") else [])
        if not ids:
            return await error_response("secondary_ids (array) is required", 400)
        if primary_id in ids:
            return await error_response("primary_id must not appear in secondary_ids", 400)
        if len(ids) != len(set(ids)):
            return await error_response("secondary_ids must not contain duplicates", 400)
        return await ok(ClientLogic.merge(primary_id, ids), "Accounts merged successfully")

    # ----- store credit ------------------------------------------------------------------------------

    @endpoint("/<client_id>/credit", methods=["POST"], operation="clients.issue_credit")
    @Features.require_feature("store_credit")
    async def issue_credit(self, client_id):
        data = await parse_body(CreditRequest)
        entry = ClientLogic.issue_credit(client_id, data["amount"], data["reason"], data.get("source_payment_id"), data.get("valid_until"))
        return await created(entry.to_dict(), "Credit issued successfully")


client_management = ClientHandler()
