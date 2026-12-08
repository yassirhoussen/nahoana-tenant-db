import base64
import json as _json
from quart import Blueprint, request
from src.utils.response import success_response, error_response
from src.utils.utils import parse_pagination_params, build_pagination
from src.models.client import Client
from src.models.address import Address
from src.models.constants import ClientStatus
from src.dao.client_dao import ClientDAO
from src.dao.order_dao import OrderDAO
from src.dao.invoice_dao import InvoiceDAO
from src.dao.payment_dao import PaymentDAO
import logging
logger = logging.getLogger(__name__)

client_management = Blueprint('client_management', __name__)

@client_management.route('/create', methods=['POST'])
async def create_client():
    """
    This endpoint creates a new client.
    It expects a JSON payload with the following fields:
    - first_name: First name of the client
    - last_name: Last name of the client
    - email: Email address of the client
    - phone_number: Phone number of the client
    - billing_address: Billing address of the client (should be an Address object)
    
    Returns a JSON response with the created client details or an error message.
    """
    try:
        data = await request.get_json()
        logger.debug(data)
        if not data:
            return await error_response("Invalid JSON payload", 400)
        # {'first_name': 'Romy',
        # 'last_name': 'Lai', 
        # 'email': 'laimany.romy@gmail.com', 
        # 'phone_number': '5068981684',
        # 'billing_address[civic_number]': '152', 'billing_address[street_name]': 'Arlington Cres', 'billing_address[town]': 'Saint John', 'billing_address[province]': 'New Brunswick', 'billing_address[postal_code]': 'E2K 0G2', 'billing_address[country]': 'Canada', 'billing_same_as_delivery': 'on', 'client_type': 'individual', 'status': 'active', 'notes': ''}
        required_fields = ['first_name', 'last_name', 'email', 'phone_number', 'billing_address']
        if not all(field in data for field in required_fields):
            return await error_response(f"Missing required fields: {', '.join(required_fields)}", 400)
        
        # Create Address object if billing_address is provided
        billing_address = Address(**data['billing_address']) if 'billing_address' in data else None
        
        # Validate client data format
        passValidation = Client.validate(data)
        
        # Create Client object
        client = Client.from_dict(data)
        client.addNotes("Client record created")
        if passValidation:
            logger.debug("Client data validation passed")
            # Save the client to the database
            print ("Client to be saved:", client)
            ClientDAO.save(client)
            return await success_response("client record successfully created", data=client.to_dict(), status_code=201)
        else:
            return await error_response("Client data validation failed", 400)
    except Exception as e:
        print ("Error in create_client:", e)
        print (e.__traceback__.tb_lineno)
        return await error_response(f"Error creating client: {str(e)}", 500)
        
def _pick_client(matches):
    """
    One client from an email or phone lookup. find_by_attribute() returns a
    list (the handler used to call .to_dict() on it: every match was a 500,
    inherited from sw-db-lambda). Several clients can share an email or phone
    (duplicates awaiting a merge): an active record is preferred over a
    merged one, then the oldest.
    """
    if not matches:
        return None
    return sorted(
        matches,
        key=lambda c: (getattr(c, "status", None) == ClientStatus.MERGED, str(getattr(c, "created_at", "") or "")),
    )[0]


@client_management.route('/get/by/<action>/<action_value>', methods=['GET'])
async def get_client_by(action, action_value):
    """
    This endpoint allows you to fetch client details based on different attributes.
    It supports searching by client ID, email, or phone number.
    the action parameter specifies the attribute to search by.
    the action can be 'id', 'email', or 'phone'.
    the action_value parameter is the value to search for.
    If there is an error, it returns a JSON object with an error message:
    {
        "error": "Error message"
    }
    If the client is found, it returns a JSON object with the client details:
    {
        "client_id": "12345",
        "first_name": "John",
        "last_name": "Doe",
        ... other client attributes 
    }
    Args:
        action (String): the attribute to search by ('id', 'email', 'phone').
        action_value (String): the value to search for based on the action.

    Returns:
        JSON: A JSON response containing the client details if found, or an error message if not found.
    """
    try:
        if action not in ['id', 'email', 'phone']:
            return await error_response("Invalid action specified", 400)
        if action_value is None:
            return await error_response("Action value cannot be None", 400)
        client = None
        match action:
            case 'id':
                client = ClientDAO.get({"client_id": action_value})
            case 'email':
                client = _pick_client(ClientDAO.find_by_attribute("email", action_value))
            case 'phone':
                client = _pick_client(ClientDAO.find_by_attribute("phone_number", action_value))
        if not client:
            return await error_response("Client not found", 404)
        else: 
            return await success_response("client record successfully fetched", client.to_dict())
    except Exception as e: 
        print (f"Error in get_client_by: action: {action}, value {action_value}", e)
        return await error_response(f"Error retrieving client: {str(e)}", 500)

@client_management.route('/update/<client_id>', methods=['PUT'])
async def update_client(client_id):
    """
    This endpoint allows you to update client details.
    It expects a JSON body with the updated client details.
    If the client is not found, it returns a 404 error.
    If the update is successful, it returns a success response.
    If there is an error, it returns a JSON object with an error message:
    {
        "error": "Error message"
    }
    the client_id parameter is the ID of the client to update.
    the request body should contain the updated client details.
    Example request body:
    {
        "first_name": "John",
        "last_name": "Doe",
        "email": "qwerty@qwerty.com",
        billing_address: {
            "street": "123 Main St",
            "city": "Anytown",
            "state": "CA",
            "zip_code": "12345"
        },
        ... other client attributes
    }
    Args:
        client_id (String): The ID of the client to update. 
    """
    try:
        data = await request.get_json()
        if not data:
            return await error_response("No data provided", 400)
        client = ClientDAO.get({"client_id": client_id})
        if not client:
            return await error_response("Client not found", 404)
        # Update client attributes
        for key, value in data.items():
            # Convert nested dict objects to their proper types
            if key == 'billing_address' and isinstance(value, dict):
                value = Address(**value)
            setattr(client, key, value)
        # Save updated client
        ClientDAO.save(client)
        return await success_response("client record updated successfully", client.to_dict(), 200)
    except Exception as e:
        print ("Error in update_client:", e)
        return await error_response(f"Error updating client: {str(e)}", 500)  

@client_management.route('/<client_id>/add-note', methods=['PUT'])
async def add_note_to_client(client_id):
    """
    This endpoint allows you to add a note to a client's record.
    It expects a JSON body with the note to be added.
    If the client is not found, it returns a 404 error.
    If the note is added successfully, it returns a success response.
    If there is an error, it returns a JSON object with an error message:
    {
        "error": "Error message"
    }
    the client_id parameter is the ID of the client to update.
    the request body should contain the note to be added.
    Example request body:
    {
        "note": "This is a new note for the client."
    }
    Args:
        client_id (String): The ID of the client to update. 
    """
    try:
        data = await request.get_json()
        logger.debug("Data received is:", data)
        # Check for notes and note key
        if not data or 'notes' not in data or 'note' not in data['notes']:
            return await error_response("No note provided", 400)
        client = ClientDAO.get({"client_id": client_id})
        if not client:
            return await error_response("Client not found", 404)
        # Add note to client's notes list
        if not hasattr(client, 'notes') or client.notes is None:
            client.notes = []
        Client.addNotes(client, data['notes']['note'])    
        logger.debug("Updated client notes:", client)
        # Save updated client
        ClientDAO.save(client)
        return await success_response("client note added", client.to_dict())
    except Exception as e:
        print ("Error in add_note_to_client:", e)
        return await error_response(f"Error adding note to client: {str(e)}", 500)
    
    
@client_management.route('/list', methods=['GET'])
async def get_all_clients():
    """
    List clients with optional fuzzy search.

    Query params:
      ?q=<text>             — case-insensitive contains match across first_name,
                              last_name, email, phone_number.
      ?include_merged=true  — include records with status="merged" (default: excluded).
      ?limit=N&cursor=<str> — standard pagination envelope.

    Merged client records are hidden by default because the secondary account
    no longer owns any orders/invoices after a merge.  Pass include_merged=true
    to see them (e.g. for an audit view).
    """
    try:
        limit, cursor = parse_pagination_params(request.args)
        q = (request.args.get("q") or "").strip().lower()
        include_merged = (request.args.get("include_merged") or "").lower() == "true"

        if not q and not include_merged:
            # Fast path — no text filter and merged records excluded.
            # DynamoDB scan_table_paginated supports a single filter attr;
            # use it to skip merged records at the DB level when possible.
            clients, next_cursor = ClientDAO.list_page(
                limit=limit,
                cursor=cursor,
                filter_attr="status",
                filter_value=ClientStatus.MERGED,
                exclude_filter=True,
            )
            return await success_response(
                "Client list retrieved successfully",
                [client.to_dict() for client in clients],
                200,
                pagination=build_pagination(limit, cursor, next_cursor),
            )

        # Filtered path — full scan + Python filter + manual offset pagination.
        all_clients = ClientDAO.scan()

        def _matches(c):
            if not include_merged and getattr(c, "status", None) == ClientStatus.MERGED:
                return False
            if q:
                return (
                    q in (c.first_name or "").lower()
                    or q in (c.last_name or "").lower()
                    or q in (c.email or "").lower()
                    or q in (c.phone_number or "").lower()
                )
            return True

        filtered = [c for c in all_clients if _matches(c)]

        start = 0
        if cursor:
            try:
                start = int(_json.loads(base64.b64decode(cursor).decode()).get("offset", 0))
            except Exception:
                start = 0

        page = filtered[start : start + limit]
        next_cursor = None
        if start + limit < len(filtered):
            next_cursor = base64.b64encode(
                _json.dumps({"offset": start + limit}).encode()
            ).decode()

        return await success_response(
            "Client list retrieved successfully",
            [client.to_dict() for client in page],
            200,
            pagination=build_pagination(limit, cursor, next_cursor),
        )
    except Exception as e:
        logger.error("Error in get_all_clients: %s", e)
        return await error_response(f"Error retrieving clients: {str(e)}", 500)
    
def _find_duplicate_hint(client):
    """
    Scan for another active client sharing the same email OR phone_number.
    Returns a duplicate_hint dict or None.
    """
    all_clients = ClientDAO.scan()
    for other in all_clients:
        if other.client_id == client.client_id:
            continue
        if getattr(other, "status", None) in (ClientStatus.DELETED, ClientStatus.MERGED):
            continue
        email_match = (
            client.email
            and other.email
            and client.email.lower() == other.email.lower()
        )
        phone_match = (
            client.phone_number
            and other.phone_number
            and client.phone_number == other.phone_number
        )
        if email_match and phone_match:
            return {"client_id": other.client_id, "match_reason": "both"}
        if email_match:
            return {"client_id": other.client_id, "match_reason": "email"}
        if phone_match:
            return {"client_id": other.client_id, "match_reason": "phone"}
    return None


@client_management.route('/id/<client_id>', methods=['GET'])
async def get_client_by_id(client_id):
    """
    Retrieve a client by their ID.
    If another active client shares the same email OR phone_number a
    ``duplicate_hint`` field is included in the response data.
    """
    try:
        client = ClientDAO.get({"client_id": client_id})
        if not client:
            return await error_response("Client not found", status_code=404)
        data = client.to_dict()
        hint = _find_duplicate_hint(client)
        if hint:
            data["duplicate_hint"] = hint
        return await success_response("Client retrieved successfully", data, 200)
    except Exception as e:
        logger.error("Error in get_client_by_id: %s", e)
        return await error_response(f"Error retrieving client: {str(e)}", status_code=500)


# ---------------------------------------------------------------------------
# Client merge helpers
# ---------------------------------------------------------------------------

def _merge_safe_to_merge(primary, secondary):
    """Return (safe_to_merge: bool, match_reason: str)."""
    email_match = (
        primary.email
        and secondary.email
        and primary.email.lower() == secondary.email.lower()
    )
    phone_match = (
        primary.phone_number
        and secondary.phone_number
        and primary.phone_number == secondary.phone_number
    )
    if email_match and phone_match:
        return True, "both"
    if email_match:
        return True, "email"
    if phone_match:
        return True, "phone"
    return False, "none"


@client_management.route('/<client_id>/merge-preview', methods=['GET'])
async def merge_preview(client_id):
    """
    GET /api/clients/<client_id>/merge-preview?secondary_id=<id>[&secondary_id=<id2>…]

    Accepts one or more secondary_id query params (repeated) or a single
    comma-separated value.  Returns the primary record plus a per-secondary
    breakdown with order/invoice counts and a safe_to_merge flag for each.

    safe_to_merge is True for a given secondary only when at least one
    invariant (email OR phone) matches the primary.
    all_safe is True only when every secondary passes the check.
    """
    try:
        # Support ?secondary_id=a&secondary_id=b  OR  ?secondary_id=a,b
        raw = request.args.getlist("secondary_id")
        secondary_ids = []
        for v in raw:
            secondary_ids.extend([s.strip() for s in v.split(",") if s.strip()])

        if not secondary_ids:
            return await error_response("At least one secondary_id query param is required", 400)

        primary = ClientDAO.get({"client_id": client_id})
        if not primary:
            return await error_response(f"Primary client {client_id} not found", 404)

        primary_orders   = OrderDAO.get_by_secondary_key("ClientIdIndex", "client_id", client_id)
        primary_invoices = InvoiceDAO.find_by_attribute("client_id", client_id) or []

        secondaries = []
        all_safe = True
        for sid in secondary_ids:
            secondary = ClientDAO.get({"client_id": sid})
            if not secondary:
                return await error_response(f"Secondary client {sid} not found", 404)

            safe, match_reason = _merge_safe_to_merge(primary, secondary)
            if not safe:
                all_safe = False

            sec_orders   = OrderDAO.get_by_secondary_key("ClientIdIndex", "client_id", sid) or []
            sec_invoices = InvoiceDAO.find_by_attribute("client_id", sid) or []

            secondaries.append({
                "client":        secondary.to_dict(),
                "match_reason":  match_reason,
                "safe_to_merge": safe,
                "order_count":   len(sec_orders),
                "invoice_count": len(sec_invoices),
            })

        return await success_response(
            "Merge preview ready",
            {
                "primary":              primary.to_dict(),
                "primary_order_count":  len(primary_orders or []),
                "primary_invoice_count": len(primary_invoices),
                "secondaries":          secondaries,
                "all_safe":             all_safe,
            },
        )
    except Exception as e:
        logger.error("Error in merge_preview: %s", e)
        return await error_response(f"Error generating merge preview: {str(e)}", 500)


@client_management.route('/<client_id>/merge', methods=['POST'])
async def merge_clients(client_id):
    """
    POST /api/clients/<client_id>/merge
    Body: {
        "primary_id":    "...",
        "secondary_ids": ["...", "..."],   # one or more duplicates to absorb
        "confirm":       true
    }

    Backwards-compatible: "secondary_id" (single string) is still accepted and
    is normalised to a one-element list internally.

    For each secondary, re-points all orders, invoices, and payments to the
    primary, then marks the secondary status="merged" / merged_into=primary_id.
    Secondaries are NOT deleted (kept for audit).

    Rollback: if any write fails mid-merge every already-saved record across
    all secondaries processed so far is reverted before the 500 is returned.
    """
    try:
        data = await request.get_json()
        if not data:
            return await error_response("Request body is required", 400)

        primary_id = data.get("primary_id")
        confirm    = data.get("confirm")

        # Accept both "secondary_ids": [...] and legacy "secondary_id": "..."
        raw_ids = data.get("secondary_ids") or []
        if not raw_ids and data.get("secondary_id"):
            raw_ids = [data["secondary_id"]]
        # Flatten in case caller sends a bare string inside the list
        secondary_ids = [s for s in (raw_ids if isinstance(raw_ids, list) else [raw_ids]) if s]

        if not confirm:
            return await error_response("confirm: true must be present in the request body", 400)
        if not primary_id:
            return await error_response("primary_id is required", 400)
        if not secondary_ids:
            return await error_response("secondary_ids (array) is required", 400)
        if primary_id in secondary_ids:
            return await error_response("primary_id must not appear in secondary_ids", 400)
        if len(secondary_ids) != len(set(secondary_ids)):
            return await error_response("secondary_ids must not contain duplicates", 400)

        primary = ClientDAO.get({"client_id": primary_id})
        if not primary:
            return await error_response(f"Primary client {primary_id} not found", 404)

        # Validate all secondaries up-front before touching anything
        secondaries = []
        for sid in secondary_ids:
            sec = ClientDAO.get({"client_id": sid})
            if not sec:
                return await error_response(f"Secondary client {sid} not found", 404)
            safe, _ = _merge_safe_to_merge(primary, sec)
            if not safe:
                return await error_response(
                    f"Merge blocked: client {sid} does not share a matching email or phone number with the primary",
                    400,
                )
            secondaries.append(sec)

        # ------------------------------------------------------------------
        # Collect ALL records across ALL secondaries before any write.
        # Maps record → original_secondary_id so rollback can restore correctly.
        # ------------------------------------------------------------------
        # saved_* are lists of (record, original_secondary_id) tuples.
        saved_orders:   list = []
        saved_invoices: list = []
        saved_payments: list = []

        try:
            for secondary in secondaries:
                sid = secondary.client_id

                sec_orders = OrderDAO.get_by_secondary_key(
                    "ClientIdIndex", "client_id", sid
                ) or []

                sec_invoices = InvoiceDAO.find_by_attribute("client_id", sid) or []

                # Collect payments via OrderIdIndex (reliable for old records
                # that predate the client_id field on Payment).
                sec_payments = []
                seen_order_ids: set = set()
                for order in sec_orders:
                    pmts = PaymentDAO.get_by_secondary_key(
                        "OrderIdIndex", "order_id", order.order_id
                    ) or []
                    sec_payments.extend(pmts)
                    seen_order_ids.add(order.order_id)

                # Also catch payments with client_id set but no linked order.
                extra = PaymentDAO.find_by_attribute("client_id", sid) or []
                for pmt in extra:
                    if pmt.order_id not in seen_order_ids:
                        sec_payments.append(pmt)

                # ---- Write for this secondary ----
                for order in sec_orders:
                    order.client_id = primary_id
                    OrderDAO.save(order)
                    saved_orders.append((order, sid))

                for inv in sec_invoices:
                    inv.client_id = primary_id
                    InvoiceDAO.save(inv)
                    saved_invoices.append((inv, sid))

                for pmt in sec_payments:
                    pmt.client_id = primary_id
                    PaymentDAO.save(pmt)
                    saved_payments.append((pmt, sid))

                # Mark secondary as merged
                secondary.status      = ClientStatus.MERGED
                secondary.merged_into = primary_id
                ClientDAO.save(secondary)

        except Exception as write_err:
            logger.error(f"Merge write failed: {write_err}. Rolling back…")
            _rollback_merge(saved_orders, saved_invoices, saved_payments)
            raise

        return await success_response(
            "Accounts merged successfully",
            {
                "primary_id":      primary_id,
                "secondary_ids":   secondary_ids,
                "orders_moved":    len(saved_orders),
                "invoices_moved":  len(saved_invoices),
                "payments_moved":  len(saved_payments),
            },
        )
    except Exception as e:
        logger.error("Error in merge_clients: %s", e)
        return await error_response(f"Error merging clients: {str(e)}", 500)


def _rollback_merge(saved_orders, saved_invoices, saved_payments):
    """
    Best-effort rollback: restore client_id to each record's original
    secondary_id.  Each argument is a list of (record, original_secondary_id).
    Errors are logged but not raised so every revert is attempted.
    """
    for order, original_sid in saved_orders:
        try:
            order.client_id = original_sid
            OrderDAO.save(order)
        except Exception as e:
            logger.error(f"Rollback failed for order {order.order_id}: {e}")

    for inv, original_sid in saved_invoices:
        try:
            inv.client_id = original_sid
            InvoiceDAO.save(inv)
        except Exception as e:
            logger.error(f"Rollback failed for invoice {inv.invoice_id}: {e}")

    for pmt, original_sid in saved_payments:
        try:
            pmt.client_id = original_sid
            PaymentDAO.save(pmt)
        except Exception as e:
            logger.error(f"Rollback failed for payment {pmt.payment_id}: {e}")


@client_management.route('/<client_id>/credit', methods=['POST'])
async def issue_credit(client_id):
    """
    Issue store credit to a client.

    POST /api/clients/<client_id>/credit
    Body: { amount, reason, source_payment_id, valid_until }

    Creates a +amount credit entry. Validates amount > 0 and (if source_payment_id
    is provided) amount <= payment.total. Optional valid_until date (ISO format).
    """
    from src.models.client_credit import ClientCreditEntry
    from src.dao.client_credit_dao import ClientCreditDAO
    from datetime import datetime
    from decimal import Decimal

    try:
        data = await request.get_json()
        if not data:
            return await error_response("No data provided", 400)

        # Validate client exists
        client = ClientDAO.get({"client_id": client_id})
        if not client:
            return await error_response("Client not found", 404)

        # Extract and validate amount
        try:
            amount = Decimal(str(data.get("amount", 0)))
        except (ValueError, TypeError):
            return await error_response("Invalid amount", 400)

        if amount <= 0:
            return await error_response("Amount must be positive", 400)

        reason = (data.get("reason") or "").strip()
        if not reason:
            return await error_response("Reason is required", 400)

        source_payment_id = data.get("source_payment_id")

        # If source_payment_id provided, validate amount <= payment.total
        if source_payment_id:
            source_payment = PaymentDAO.get({"payment_id": source_payment_id})
            if not source_payment:
                return await error_response("Source payment not found", 404)

            payment_total = Decimal(str(source_payment.total or 0))
            if amount > payment_total:
                return await error_response(
                    f"Credit amount {amount} exceeds payment total {payment_total}",
                    400
                )

        # Parse optional valid_until date
        valid_until = None
        if data.get("valid_until"):
            try:
                valid_until = datetime.fromisoformat(data["valid_until"])
            except (ValueError, TypeError):
                return await error_response("Invalid valid_until date format (use ISO format)", 400)

        # Create credit entry
        credit_entry = ClientCreditEntry(
            client_id=client_id,
            amount=amount,
            reason=reason,
            source_payment_id=source_payment_id,
            valid_until=valid_until,
        )
        credit_entry = ClientCreditDAO.save(credit_entry)

        return await success_response(
            "Credit issued successfully",
            credit_entry.to_dict(),
            201
        )
    except Exception as e:
        logger.error("Error in issue_credit: %s", e)
        return await error_response(str(e), 500)