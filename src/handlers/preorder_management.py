from quart import Blueprint, request, g
from collections import defaultdict
from datetime import datetime
import json

# utils
from src.utils.response import success_response, error_response
from src.utils.geocoding import resolve_delivery_address

# service
from src.services.dynamodb_service import get_table

# models
from src.models.client import Client
from src.models.address import Address
from src.models.user import User
from src.models.order import Order, OrderItem
from src.models.constants import OrderStatus
from src.models.item import Item

# dao
from src.dao.client_dao import ClientDAO
from src.dao.order_dao import OrderDAO
from src.dao.user_dao import UserDAO
from src.dao.client_dao import ClientDAO
from src.dao.item_dao import ItemDAO
from src.dao.invoice_dao import InvoiceDAO

# bl
from src.business_logic.invoice_logic import InvoiceLogic
from src.business_logic.order_logic import OrderLogic
from src.config.config import config
from src.utils.utils import normalize_bool
from src.utils.access_control import (
    generate_access_token,
    hash_access_token,
    client_identity_matches,
)
from src.handlers.notification_management import send_order_confirmation
import logging
logger = logging.getLogger(__name__)

preorder_management = Blueprint("preorder_management", __name__)


async def create_client(data):
    try:
        if not data:
            return {"message": "not client data provided to insert "}, 400
        required_fields = [
            "first_name",
            "last_name",
            "email",
            "phone_number",
            "billing_address",
        ]
        if not all(field in data for field in required_fields):
            return {"message": f"Missing required fields: {', '.join(required_fields)}"}

        billing_address = (
            Address(**data["billing_address"]) if "billing_address" in data else None
        )

        # Validate client data format
        passValidation = Client.validate(data)

        # Create Client object
        client = Client.from_dict(data)
        client.addNotes("Client record created")
        if passValidation:
            ClientDAO.save(client)
            return {
                "message": "client record successfully created",
                "data": client.to_dict(),
            }, 200
        else:
            return {"message": "Client data validation failed"}, 400
    except Exception as e:
        logger.error("Error in create_client: %s", e)
        logger.error("traceback: %s", e.__traceback__.tb_lineno)
        return {"message": f"Error creating client: {str(e)}"}, 500


async def create_order(data, client_id):
    try:
        if not data:
            return {"message": "not order data provided to insert "}, 400
        if not client_id:
            return {
                "message": "not order cannot be created without client_id provided to insert"
            }, 400

        delivery_method = data.get("delivery_method", "pickup")
        delivery_address = None
        if data.get("delivery_address"):
            delivery_address = await resolve_delivery_address(
                data["delivery_address"], delivery_method
            )

        discount_ids = data.get("discount_ids", [])
        if len(discount_ids) > 1:
            return {"message": "Only one discount_id is allowed per order"}, 422

        order_items = data.get("orderItems", [])
        if not order_items:
            return {"message": "orderItems cannot be empty"}, 400

        # Fetch item master data to resolve is_taxable (payload does not carry it).
        # Tip sentinel items are excluded from the catalogue lookup.
        tip_taxable = normalize_bool(config["TIP_TAXABLE"], default=False)
        catalogue_ids = list({
            oi["item_id"] for oi in order_items
            if "item_id" in oi and oi["item_id"] != OrderLogic.TIP_SENTINEL
        })
        items_master = {item.item_id: item for item in ItemDAO.batch_get(catalogue_ids)}

        built_order_items = []
        for oi in order_items:
            item_id = oi.get("item_id")
            if item_id == OrderLogic.TIP_SENTINEL:
                built_order_items.append(OrderItem.from_dict({**oi, "is_taxable": tip_taxable}))
                continue
            master = items_master.get(item_id)
            is_taxable = master.is_taxable if master is not None else True
            customizations = oi.get("customizations") or None
            if master and master.to_dict().get("customization_groups"):
                try:
                    OrderLogic.validate_customizations(oi, master)
                except ValueError as ve:
                    return {"message": str(ve)}, 422
                customizations = OrderLogic.snapshot_customizations(customizations, master)
            if master and customizations and oi.get("option_id"):
                master_dict = master.to_dict()
                option = next(
                    (o for o in master_dict.get("options", []) if o.get("option_id") == oi["option_id"]),
                    None,
                )
                if option:
                    resolved_price = OrderLogic.resolve_customization_price(option, customizations, master)
                    built_order_items.append(OrderItem.from_dict({**oi, "is_taxable": is_taxable, "price": str(resolved_price), "customizations": customizations}))
                    continue
            built_order_items.append(OrderItem.from_dict({**oi, "is_taxable": is_taxable, "customizations": customizations}))

        # Build order object
        order_data = {
            "client_id": client_id,
            "status": data.get("order_status", "Draft"),
            "delivery_address": delivery_address if delivery_address else None,
            "orderItems": built_order_items,
            "delivery_date": data.get("delivery_date"),
            "delivery_note": data.get("delivery_note"),
            "delivery_method": data.get("delivery_method", "pickup"),
            "discount_ids": discount_ids,
            "created_at": datetime.now(),
            "updated_at": datetime.now(),
            "allow_partial_payment": data.get("allow_partial_payment", False),
            "source": data.get("source", "in-store"),
        }
        access_token = generate_access_token()
        order_data["access_token_hash"] = hash_access_token(access_token)
        order = Order(**order_data)
        OrderDAO.save(order)
        return {
            "message": "Order record successfully created",
            "data": order.to_dict(),
            "access_token": access_token,  # shown once, caller must persist it
        }, 200
    except Exception as e:
        logger.error("Error in create_client: %s", e)
        logger.error("traceback: %s", e.__traceback__.tb_lineno)
        return {"message": f"Error creating client: {str(e)}"}, 500


async def full_order_payload(order_id, order, client):
    # Generate Invoice
    # invoice = InvoiceLogic.generate_invoice_data(order_id)

    # Get item details (avoid duplicates)
    items_map = {}
    enriched_items = []

    item_ids = list({oi["item_id"] for oi in order["orderItems"]})
    items = ItemDAO.batch_get(item_ids)

    items_map = {item.item_id: item.to_dict() for item in items}
    for oi in order["orderItems"]:
        item_id = oi["item_id"]
        enriched_items.append(
            {
                **items_map[item_id],
                "quantity": oi["quantity"],
                "price": oi["price"],
                "option_id": getattr(oi, "option_id", None),
            }
        )

        # 5. Build response
    return {"order": order, "client": client, "items": enriched_items, "invoice": None}


###
# pyload we are supposed to receive
# {
#  client: {
#    first_name,
#    last_name,
#    email,
#    phone_number,
#    billing_address
#  },
#  order: {
#    delivery_method,
#    delivery_date,
#    delivery_address,
#    delivery_note,
#    orderItems
#  }
# }
#
##
@preorder_management.route("/create", methods=["POST"])
async def preorder_create():
    try:
        data = await request.get_json()
        if not data:
            return await error_response("Invalid JSON payload", 400)
        if "client" not in data or not data["client"]:
            return await error_response("client payload is required", 400)
        if "order" not in data or not data["order"]:
            return await error_response("order payload is required", 400)

        suppress_confirmation = bool(data.get("suppress_confirmation", False))
        return await _preorder_create_core(data, send_confirmation_email=not suppress_confirmation)
    except Exception as e:
        logger.error("Error in pre-order create: %s", e)
        logger.error("traceback: %s", e.__traceback__.tb_lineno)
        return await error_response(f"Error pre-order create: {str(e)}", 500)


async def _preorder_create_core(data, send_confirmation_email: bool):
    try:
        existing_client_id = data["client"].get("client_id")
        if existing_client_id:
            existing_client = ClientDAO.get({"client_id": existing_client_id})
            if not existing_client:
                return await error_response(f"Client {existing_client_id} not found", 404)
            if g.get("api_scope") == "admin" or client_identity_matches(existing_client, data["client"]):
                client = {"message": "existing client", "data": existing_client.to_dict()}
                client_status = 200
            else:
                # client_id doesn't match the submitted contact details (guessable 6-char
                # id) — don't attach to a client we can't verify ownership of. Fall back to
                # creating a new client record instead of erroring; duplicates are handled
                # by the existing client merge flow.
                logger.warning(
                    f"[preorder_create] client_id {existing_client_id} did not match "
                    "submitted contact details — creating new client instead"
                )
                client, client_status = await create_client(data["client"])
                if client_status != 200:
                    return await error_response(client["message"], client_status)
        else:
            client, client_status = await create_client(data["client"])
            if client_status != 200:
                return await error_response(client["message"], client_status)

        order, order_status = await create_order(
            data["order"], client["data"]["client_id"]
        )
        if order_status != 200:
            return await error_response(order["message"], order_status)

        full_order = await full_order_payload(
            order["data"]["order_id"], order["data"], client["data"]
        )

        # Fire-and-forget confirmation email — never fails the order
        if send_confirmation_email:
            notification_result = {"success": False, "error": "not attempted"}
            try:
                notification_result = await send_order_confirmation(
                    order["data"]["order_id"], client["data"]["client_id"],
                    access_token=order.get("access_token"),
                )
            except Exception as notif_err:
                logger.error(f"[preorder_create] Confirmation email failed (non-blocking): {notif_err}")
                notification_result = {"success": False, "error": str(notif_err)}
        else:
            notification_result = {"success": False, "skipped": True, "reason": "suppressed"}

        return await success_response(
            "client and order record successfully created",
            {
                **full_order,
                "notification": notification_result,
                "access_token": order.get("access_token"),
            },
            201,
        )
    except Exception as e:
        logger.error("Error in pre-order create: %s", e)
        logger.error("traceback: %s", e.__traceback__.tb_lineno)
        return await error_response(f"Error pre-order create: {str(e)}", 500)
