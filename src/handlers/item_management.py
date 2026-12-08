import json
import traceback
from quart import Blueprint, jsonify, request
from src.dao.category_dao import CategoryDAO
from src.utils.response import success_response, error_response
from src.models.item import Item, ItemImage, ItemSize, ItemOption, CustomizationGroup, CustomizationChoice
from src.models.constants import ItemBundleType, ItemStatus
from src.dao.item_dao import ItemDAO
from src.utils.utils import normalize_bool, parse_pagination_params, build_pagination
import logging
logger = logging.getLogger(__name__)

# Define the blueprint for item management
# This will handle all item-related endpoints
# The blueprint will be registered in the main app file
# with the prefix '/api/items'
item_management = Blueprint("item_management", __name__)

# @item_management.before_request
# @require_auth
# @role_required(['user', 'admin'])
# async def before_request():
#     pass  # The decorators will enforce auth/role; no body needed


def _item_sort_key(item):
    sort_order = getattr(item, "sort_order", None)
    return (sort_order is None, sort_order or 0, (getattr(item, "name", "") or "").lower())


def _sort_items(items):
    return sorted(items, key=_item_sort_key)


def _next_item_sort_order(category_id):
    """Append-to-end default: max(sort_order) + 1 among items in the same
    category, 0 if none set. Item.sort_order is only meaningful within one
    category_id, per docs/CATEGORY_ITEM_SORT_ORDER_REQUEST.md."""
    existing = [
        i.sort_order for i in ItemDAO.find_by_attribute("category_id", category_id)
        if getattr(i, "sort_order", None) is not None
    ]
    return (max(existing) + 1) if existing else 0


def _assign_option_append_sort_order(options):
    """Assign append-to-end sort_order to every option in the list whose
    sort_order is None, scoped within this one item's own options (Gap 4,
    docs/CATEGORY_ITEM_SORT_ORDER_REQUEST.md). Options that already carry an
    explicit sort_order are left untouched."""
    existing = [o.sort_order for o in options if getattr(o, "sort_order", None) is not None]
    next_order = (max(existing) + 1) if existing else 0
    for opt in options:
        if getattr(opt, "sort_order", None) is None:
            opt.sort_order = next_order
            next_order += 1


def _assign_new_option_sort_order(existing_options, new_options):
    """Same as _assign_option_append_sort_order, but scoped to a set of
    newly-created options being merged into an item's existing option list —
    the append base is computed from the existing list, not the new one."""
    existing_vals = [o.sort_order for o in existing_options if getattr(o, "sort_order", None) is not None]
    next_order = (max(existing_vals) + 1) if existing_vals else 0
    for opt in new_options:
        if getattr(opt, "sort_order", None) is None:
            opt.sort_order = next_order
            next_order += 1


# --- Create Item Endpoints ---
@item_management.route("/create", methods=["POST"])
async def create_item():
    try:
        data = await request.get_json()
        logger.debug(f"Received data for item creation: {data}")
        if not data:
            return jsonify({"type": "error", "message": "No data provided"}), 400
        if not data.get("item_id"):
            data["item_id"] = (
                Item.generate_object_id()
            )  # Generate item_id if not provided
            data["is_taxable"] = normalize_bool(
                data.get("is_taxable", True), True
            )  # Normalize is_taxable to boolean
        item = Item.from_dict(data)
        if item.sort_order is None:
            item.sort_order = _next_item_sort_order(item.category_id)
        _assign_option_append_sort_order(item.options)
        ItemDAO.create(item)
        return (
            jsonify(
                {
                    "type": "success",
                    "message": "Item created successfully",
                    "result": item.to_dict(),
                }
            ),
            201,
        )
    except Exception as e:
        logger.error("Error creating item: %s", e)
        return (
            jsonify({"type": "error", "message": f"Error creating item: {str(e)}"}),
            400,
        )


@item_management.route("/create-item-option", methods=["POST"])
async def create_item_option():
    """
    Create a new item option.
    This endpoint will take the item option data as a JSON body
    and return the created item option data.
    expected data format:
    {
        "item_id": "12345",
        "options": [
            {
                "name": "Option 1",
                "price": "10.00",
                "status": "active"  # Optional, default is inactive
            },

            ...
        ]
    }
    item_id is the ID of the item to which the options belong
    The options should be a list of dictionaries with the following keys:
    - name: The name of the option
    - price: The price of the option (optional)
    - is_available: A boolean indicating if the option is available (default is True)
    If the creation is successful, it will return a 201 status code
    If there is an error, it will return a 400 status code with the error message
    """
    data = await request.get_json()
    if not data:
        return await error_response("No data provided", 400)
    if not data.get("item_id"):
        return await error_response("Item ID is required", 400)
    return await _create_item_cmp(data.get("item_id"), "options", ItemOption, data)


@item_management.route("/create-item-size", methods=["POST"])
async def create_item_size():
    """
    this endpoint is used to create a new item option
    It will take the item option data as a JSON body
    and return the created item option data.
    expected data format:
    {
        "item_id": "12345",
        "sizes": [
            {
                "name": "name",
                "size": "size",
                "price": "price",
                "status": "active"  # Optional, default is inactive
            },
            ...
        ]
    }
    item_id is the ID of the item to which the options belong
    The sizes should be a list of dictionaries with the following keys:
    - name: The name of the size
    - size: The size of the item
    - price: The price of the size (optional)
    - is_available: A boolean indicating if the size is available (default is True)
    If the creation is successful, it will return a 201 status code
    If there is an error, it will return a 400 status code with the error message

    """
    data = await request.get_json()
    if not data:
        return await error_response("No data provided", 400)
    if not data.get("item_id"):
        return await error_response("Item ID is required", 400)
    return await _create_item_cmp(data.get("item_id"), "sizes", ItemSize, data)


@item_management.route("/create-item-image", methods=["POST"])
async def create_item_image():
    """
    This endpoint is used to create a new item image.
    It will take the item image data as a JSON body
    and return the created item image data.
    expected data format:
    {
        "item_id": "12345",
        "images": [
            {
                "url": "https://example.com/image1.jpg",
                "sort_order": "0",  # sort order of the image, will be used to display images in a specific order
                "status": "active"  # Optional, default is inactive
            },
            ...
        ]
    }
    item_id is the ID of the item to which the images belong
    The images should be a list of dictionaries with the following keys:
    - url: The URL of the image
    - sort_order: The sort order of the image (optional, default is 0)
    - is_available: A boolean indicating if the image is available (default is True)
    If the creation is successful, it will return a 201 status code
    If there is an error, it will return a 400 status code with the error message
    Note: The sort_order is used to determine the order of the images when displayed.
    """
    data = await request.get_json()
    if not data:
        return await error_response("No data provided", 400)
    if not data.get("item_id"):
        return await error_response("Item ID is required", 400)
    return await _create_item_cmp(data.get("item_id"), "images", ItemImage, data)


# --- Helper function to create item components (options, sizes, images) ---
# This function is used to create item options, sizes, and images.
async def _create_item_cmp(item_id, type, cls, data):
    try:
        item = ItemDAO.get({"item_id": item_id})
        if not item:
            return await error_response("Item not found", 404)
        cmp_list = []
        # Ensure existing list is always a list of objects, not dicts
        existing = getattr(item, type, [])
        existing_objs = [cls.from_dict(x) if isinstance(x, dict) else x for x in existing]
        key_id = (
            cls.get_key_schema()[0]["AttributeName"]
            if hasattr(cls, "get_key_schema")
            else None
        )
        for elt in data.get(type, []):
            # Normalize status to ItemStatus.ACTIVE or ItemStatus.INACTIVE
            status = elt.get("status", "").lower()
            match status:
                case "active":
                    elt["status"] = ItemStatus.ACTIVE
                case "inactive":
                    elt["status"] = ItemStatus.INACTIVE
                case _:
                    elt["status"] = (
                        ItemStatus.INACTIVE
                    )  # Default to INACTIVE if not specified
            # Create the component object
            # Ensure each new component gets its own generated key once
            if key_id and not elt.get(key_id):
                elt[key_id] = cls.generate_object_id()
            cmp_list.append(cls.from_dict(elt))
        if type == "options":
            _assign_new_option_sort_order(existing_objs, cmp_list)
        # Attach to the item
        existing_objs.extend(cmp_list)
        setattr(item, type, existing_objs)

        ItemDAO.save(item)
        return await success_response(
            f"{cls.__name__} created successfully", item.to_dict(), 201
        )
    except Exception as e:
        return await error_response(f"Error creating {cls.__name__}: {str(e)}", 400)


# --- Update Item Endpoints ---
@item_management.route("/update/<item_id>", methods=["PUT"])
async def update_item_in_db(item_id):
    """
    Update an existing item.
    This endpoint will update an existing item.
    It will take the item_id as a path parameter
    and the updated data as a JSON body.
    It will return the updated item data.
    If the item does not exist, it will return a 404 error.
    If the update is successful, it will return a 200 status code.
    If there is an error, it will return a 400 status code with the error message
    """
    try:
        data = await request.get_json()
        if not data:
            return await error_response("No data provided", 400)
        item = ItemDAO.get({"item_id": item_id})
        if not item:
            return await error_response("Item not found", 404)
        for key, value in data.items():
            if key in ("is_taxable", "is_front_visible"):
                value = normalize_bool(value, True)
            setattr(item, key, value)
        ItemDAO.save(item)
        return await success_response("Item updated successfully", item.to_dict(), 201)
    except Exception as e:
        return await error_response(f"Error updating item: {str(e)}", 400)


@item_management.route("/update/category", methods=["PUT"])
async def update_item_categories():
    body = await request.get_json()
    if not body or "item_ids" not in body or "category_id" not in body:
        return await error_response("item_ids and category_id are required", 400)
    item_ids = body.get("item_ids", [])
    category_id = body.get("category_id")
    try:
        items = []
        for item_id in item_ids:
            item = ItemDAO.get({"item_id": item_id})
            if not item:
                return await error_response(f"Item with ID {item_id} not found", 404)
            item.category_id = category_id
            ItemDAO.save(item)
            items.append(item.to_dict())
        return await success_response(
            "Items updated successfully",
            {"item": items, "category_id": category_id},
            200,
        )
    except Exception as e:
        logger.error("error in update_item_categories: %s", e)
        logger.error("traceback: %s", traceback.format_exc())
        return await error_response(f"Error updating items: {str(e)}", 400)


@item_management.route("/update-item-option/<item_id>", methods=["PUT"])
async def update_item_option(item_id):
    """
    Update an existing item option.
    This endpoint will update an existing item option.
    It will take the item_id as a path parameter
    data should contain a list of option to be updated
    expected data format:
    {
        "options": [
            {
                "option_id": "12345", // optional - the ID of the option to be updated
                "name": "Updated Option Name",
                "price": "15.00",
                "status": "active"  # Optional, default is inactive
            },
            ...
        ]
    }
    Note :
     - the data should contain a list of options to be updated
     - each option should have the same structure as the one used in create_item_option
     - provide option_id for each option to update the existing item option
     - id the existing item option does not exist, it will be added as a new option
     - If the item option exists,it will update the existing item option.
    It will return the updated item.

    If the item does not exist, it will return a 404 error.
    If the update is successful, it will return a 200 status code.
    If there is an error, it will return a 400 status code with the error message
    """
    data = await request.get_json()
    if not data or "options" not in data:
        return await error_response("No options provided", 400)
    return await _update_item_cmp(item_id, "options", ItemOption, data)


@item_management.route("/update-item-size/<item_id>", methods=["PUT"])
async def update_item_size(item_id):
    """_
    Update an existing item size.
    This endpoint will update an existing item size.
    It will take the item_id as a path parameter
    data should contain a list of size to be updated
    expected data format:
    {
        "sizes": [
            {
                size_id: "12345", // optional - the ID of the size to be updated
                "name": "Updated Size Name",
                "size": "Updated Size",
                "price": "20.00",
                "status": "active"  # Optional, default is inactive
            },
            ...
        ]
    }
    Note :
     - the data should contain a list of sizes to be updated
     - each size should have the same structure as the one used in create_item_size
     - provide size_id for each size to update the existing item size
     - if the existing item size does not exist, it will be added as a new size
     - If the item size exists, it will update the existing item size.
    It will return the updated item.

    If the item does not exist, it will return a 404 error.
    If the update is successful, it will return a 200 status code.
    If there is an error, it will return a 400 status code with the error message
    """

    data = await request.get_json()
    if not data or "sizes" not in data:
        return await error_response("No options provided", 400)
    return await _update_item_cmp(item_id, "sizes", ItemSize, data)


@item_management.route("/update-item-image/<item_id>", methods=["PUT"])
async def update_item_image(item_id):
    """
    Update an existing item image.
    This endpoint will update an existing item image.
    It will take the item_id as a path parameter
    data should contain a list of image to be updated
    expected data format:
    {
        "images": [
            {
                "image_id": "12345", // optional - the ID of the image to be
                "url": "https://example.com/updated_image.jpg",
                "sort_order": "1", // sort order of the image, will be used to display images in a specific order
                "status": "active"  # Optional, default is inactive
            },
            ...
        ]
    }
    Note :
     - the data should contain a list of images to be updated
     - each image should have the same structure as the one used in create_item_image
     - provide image_id for each image to update the existing item image
     - if the existing item image does not exist, it will be added as a new image
     - If the item image exists, it will update the existing item image.
    It will return the updated item.

    If the item does not exist, it will return a 404 error.
    If the update is successful, it will return a 200 status code.
    If there is an error, it will return a 400 status code with the error message
    """
    data = await request.get_json()
    if not data or "images" not in data:
        return await error_response("No options provided", 400)
    return await _update_item_cmp(item_id, "images", ItemImage, data)


# --- Helper function to update item components (options, sizes, images) ---
# This function is used to update item options, sizes, and images.
async def _update_item_cmp(item_id, type, cls, data):
    try:
        item = ItemDAO.get({"item_id": item_id})
        if not item:
            return await error_response("Item not found", 404)

        key_id = cls.get_table_id_name() if hasattr(cls, "get_table_id_name") else None

        # Normalize existing items to objects
        existing_raw = getattr(item, type, []) or []
        existing_items = [
            cls.from_dict(x) if isinstance(x, dict) else x for x in existing_raw if x
        ]

        existing_by_id = {}
        if key_id:
            for obj in existing_items:
                obj_id = getattr(obj, key_id, None)
                if obj_id:
                    existing_by_id[obj_id] = obj

        updated_items = []

        next_option_sort_order = None
        if type == "options":
            existing_vals = [
                o.sort_order for o in existing_items if getattr(o, "sort_order", None) is not None
            ]
            next_option_sort_order = (max(existing_vals) + 1) if existing_vals else 0

        for elt in data.get(type, []) or []:
            if not isinstance(elt, dict):
                continue

            # Skip empty/undefined rows
            clean_elt = {
                k: v for k, v in elt.items() if v not in [None, "", "undefined", "null"]
            }

            if not clean_elt:
                continue

            # Normalize status
            status = str(clean_elt.get("status", "")).lower()
            if status == "active":
                clean_elt["status"] = ItemStatus.ACTIVE
            else:
                clean_elt["status"] = ItemStatus.INACTIVE

            # Ensure ID exists once
            if key_id and not clean_elt.get(key_id):
                clean_elt[key_id] = cls.generate_object_id()

            obj_id = clean_elt.get(key_id) if key_id else None

            if obj_id and obj_id in existing_by_id:
                obj = existing_by_id[obj_id]

                for key, value in clean_elt.items():
                    setattr(obj, key, value)

                updated_items.append(obj)
            else:
                new_obj = cls.from_dict(clean_elt)
                if type == "options" and getattr(new_obj, "sort_order", None) is None:
                    new_obj.sort_order = next_option_sort_order
                    next_option_sort_order += 1
                updated_items.append(new_obj)

        # Important: replace the list, do not extend/append old removed rows
        setattr(item, type, updated_items)

        ItemDAO.save(item)

        return await success_response(
            f"{cls.__name__} updated successfully", item.to_dict(), 200
        )

    except Exception as e:
        return await error_response(f"Error updating {cls.__name__}: {str(e)}", 400)


# Update associated item
# paramater is the item_id of the item to be updated
# data should contain a list of item_ids to be associated with the item
@item_management.route("/update-associated-item/<item_id>", methods=["PUT"])
async def update_associated_item(item_id):
    """
    Update associated item.
    This endpoint will update the associated item.
    It will take the item_id as a path parameter
    and the updated data as a JSON body.
    {
        "associated_item_ids": ["item_id_1", "item_id_2", ...]  # List of item IDs to associate
        "action": "add"  # or "remove" to dissociate items
    }
    It will return the updated item data.
    If the item does not exist, it will return a 404 error.
    If the update is successful, it will return a 200 status code.
    If there is an error, it will return a 400 status code with the error message
    """
    try:
        data = await request.get_json()
        if not data or "associated_item_ids" not in data:
            return await error_response("No associated_item_ids provided", 400)
        item = ItemDAO.get({"item_id": item_id})
        if not item:
            return await error_response("Item not found", 404)
        action = data.get("action", "add")
        match action:
            case "add":
                for assoc_id in data["associated_item_ids"]:
                    if assoc_id not in item.related_items:
                        item.related_items.append(assoc_id)
            case "remove":
                item.related_items = [
                    i
                    for i in item.related_items
                    if i not in data["associated_item_ids"]
                ]
        ItemDAO.save(item)
        return await success_response(
            "Associated items updated successfully", item.to_dict(), 200
        )
    except Exception as e:
        return await error_response(f"Error updating associated items: {str(e)}", 400)


# --- Delete Item Endpoints ---


@item_management.route("/delete/<item_id>", methods=["DELETE"])
async def delete_item(item_id):
    """
    Delete an item.
    This endpoint will delete an item.
    It will take the item_id as a path parameter.
    If the item does not exist, it will return a 404 error.
    If the deletion is successful, it will return a 200 status code.
    If there is an error, it will return a 400 status code with the error message
    """
    try:
        item = ItemDAO.get({"item_id": item_id})
        if not item:
            return await error_response("Item not found", 404)
        ItemDAO.delete(item)
        return await success_response(
            "Item deleted successfully", {"item_id": item_id}, 200
        )
    except Exception as e:
        return await error_response(f"Error deleting item: {str(e)}", 400)


# Deactivate item option or size
# This endpoint is used to deactivate an item option or size
# data should contain the item_id and the option or size to be deactivated
@item_management.route("/deactivate/<item_id>/option/<option_id>", methods=["PUT"])
async def deactivate_item_option(item_id, option_id):
    """
    Deactivate an item option.
    This endpoint will deactivate an item option.
    It will take the item_id and option_id as path parameters.
    If the item does not exist, it will return a 404 error.
    If the option does not exist, it will return a 404 error.
    If the deactivation is successful, it will return a 200 status code.
    If there is an error, it will return a 400 status code with the error message"""
    if not item_id or not option_id:
        return await error_response("Item ID and Option ID are required", 400)
    return await deactivate_item_cmp(item_id, option_id, ItemOption, "options")


@item_management.route("/deactivate/<item_id>/size/<size_id>", methods=["PUT"])
async def deactivate_item_size(item_id, size_id):
    """
    Deactivate an item size.
    This endpoint will deactivate an item size.
    It will take the item_id and size_id as path parameters.
    If the item does not exist, it will return a 404 error.
    If the size does not exist, it will return a 404 error.
    If the deactivation is successful, it will return a 200 status code.
    If there is an error, it will return a 400 status code with the error message"""
    if not item_id or not size_id:
        return await error_response("Item ID and Size ID are required", 400)
    return await deactivate_item_cmp(item_id, size_id, ItemSize, "sizes")


@item_management.route("/deactivate/<item_id>/image/<image_id>", methods=["PUT"])
async def deactivate_item_image(item_id, image_id):
    """
    Deactivate an item size.
    This endpoint will deactivate an item size.
    It will take the item_id and image_id as path parameters.
    If the item does not exist, it will return a 404 error.
    If the size does not exist, it will return a 404 error.
    If the deactivation is successful, it will return a 200 status code.
    If there is an error, it will return a 400 status code with the error message"""
    if not item_id or not image_id:
        return await error_response("Item ID and Image ID are required", 400)
    return await deactivate_item_cmp(item_id, image_id, ItemImage, "images")


# Deactivate item component (option, size, image)
# This endpoint is used to deactivate an item component (option, size, image)
# It will take the item_id, component_id, component class, and type as path parameters
# item_id: The ID of the item
# component_id: The ID of the component to be deactivated
# component class: The class of the component (ItemOption, ItemSize, ItemImage)
# type: The type of the component (options, sizes, images)
async def deactivate_item_cmp(item_id, cmp_id, cls, type):
    try:
        item = ItemDAO.get({"item_id": item_id})
        if not item:
            return await error_response("Item not found", 404)
        existing_cmp_items = getattr(item, type, [])
        key_id = cls.get_table_id_name()
        found = False
        for cmp in existing_cmp_items:
            if hasattr(cmp, key_id) and getattr(cmp, key_id) == cmp_id:
                if hasattr(cmp, "status"):
                    # Normalize status to ItemStatus.INACTIVE
                    cmp.status = ItemStatus.INACTIVE
                    found = True
                    break
        if not found:
            return await error_response(
                f"{cls.__name__} with id {cmp_id} not found", 404
            )
        setattr(item, type, existing_cmp_items)
        ItemDAO.save(item)
        return await success_response(
            f"{cls.__name__} deactivated successfully", item.to_dict(), 200
        )
    except Exception as e:
        return await error_response(f"Error deactivating {cls.__name__}: {str(e)}", 400)


# --- List Item Endpoints ---
def _parse_front_visible(args) -> bool | None:
    """Return True/False if ?front_visible is set, or None to skip the filter."""
    raw = args.get("front_visible")
    if raw is None:
        return None
    return normalize_bool(raw, True)


def _apply_front_visible_filter(items: list, front_visible: bool | None) -> list:
    """Filter items by is_front_visible when the query param is present."""
    if front_visible is None:
        return items
    return [item for item in items if item.is_front_visible == front_visible]


@item_management.route("/list", methods=["GET"])
async def list_items():
    import base64 as _b64
    import json as _json
    try:
        limit, cursor = parse_pagination_params(request.args)
        front_visible = _parse_front_visible(request.args)
        q = (request.args.get("q") or "").strip().lower()
        status_filter = (request.args.get("status") or "").strip()

        # Always sorted ascending by sort_order (name-alpha tiebreak when null/equal),
        # so this always scans + sorts rather than using the unordered DynamoDB-paginated
        # fast path — sort_order ordering must hold across pages, not just within one.
        all_items = ItemDAO.scan()
        if status_filter:
            all_items = [i for i in all_items if (getattr(i, "status", "") or "") == status_filter]
        all_items = _apply_front_visible_filter(all_items, front_visible)
        if q:
            all_items = [
                i for i in all_items
                if q in (getattr(i, "name", "") or "").lower()
                or q in (getattr(i, "sku", "") or "").lower()
            ]
        all_items = _sort_items(all_items)

        start = 0
        if cursor:
            try:
                start = int(_json.loads(_b64.b64decode(cursor).decode()).get("offset", 0))
            except Exception:
                start = 0
        page = all_items[start : start + limit]
        next_cursor = None
        if start + limit < len(all_items):
            next_cursor = _b64.b64encode(_json.dumps({"offset": start + limit}).encode()).decode()

        return await success_response(
            "Items retrieved successfully",
            [item.to_dict() for item in page],
            200,
            pagination=build_pagination(limit, cursor, next_cursor),
        )
    except Exception as e:
        logger.error("Error in list_items: %s", e)
        return await error_response(f"Error listing items: {str(e)}", 400)


# List items by category name or ID
# This endpoint is used to list items by category name or ID
# If category_name is an ID, it will return items in that category
# If category_name is a name, it will return items in that category
# If no category is provided, it will return all items
@item_management.route("/list/category/<category_id>", methods=["GET"])
async def list_items_by_category_id(category_id):
    import base64 as _b64
    import json as _json
    if not category_id:
        return await error_response("Category ID is required", 400)
    try:
        limit, cursor = parse_pagination_params(request.args)
        front_visible = _parse_front_visible(request.args)
        # Full (unpaginated) fetch by category, sorted, then offset-cursor paginated —
        # sort_order ordering must hold across pages, which a DynamoDB-paginated GSI
        # query can't guarantee since sort_order isn't the GSI's sort key.
        items = ItemDAO.find_by_attribute("category_id", category_id)
        if not items:
            category = CategoryDAO.find_by_attribute("name", category_id)
            if not category:
                return await error_response("Category not found", 404)
            resolved_category_id = category[0].category_id if isinstance(category, list) else category.category_id
            items = ItemDAO.find_by_attribute("category_id", resolved_category_id)

        items = _apply_front_visible_filter(items, front_visible)
        items = _sort_items(items)

        start = 0
        if cursor:
            try:
                start = int(_json.loads(_b64.b64decode(cursor).decode()).get("offset", 0))
            except Exception:
                start = 0
        page = items[start : start + limit]
        next_cursor = None
        if start + limit < len(items):
            next_cursor = _b64.b64encode(_json.dumps({"offset": start + limit}).encode()).decode()

        return await success_response(
            "Items retrieved successfully",
            [item.to_dict() for item in page],
            200,
            pagination=build_pagination(limit, cursor, next_cursor),
        )
    except Exception as e:
        return await error_response(f"Error listing items by category: {str(e)}", 400)


@item_management.route("/list/available", methods=["GET"])
async def list_available_items():
    try:
        limit, cursor = parse_pagination_params(request.args)
        front_visible = _parse_front_visible(request.args)
        items, next_cursor = ItemDAO.list_page(
            limit=limit, cursor=cursor,
            filter_attr="status", filter_value=ItemStatus.ACTIVE,
        )
        items = _apply_front_visible_filter(items, front_visible)
        return await success_response(
            "Available items retrieved successfully",
            [item.to_dict() for item in items],
            200,
            pagination=build_pagination(limit, cursor, next_cursor),
        )
    except Exception as e:
        return await error_response(f"Error listing available items: {str(e)}", 400)


@item_management.route("/list/<item_id>/associate/available", methods=["GET"])
async def list_available_associated_items(item_id):
    """
    List available associated items for a given item.
    This endpoint will return a list of available associated items for a given item.
    It will take the item_id as a path parameter.
    If the item does not exist, it will return a 404 error.
    If there are no associated items, it will return an empty list with a 200 status code.
    If there is an error, it will return a 400 status code with the error message
    """
    try:
        item = ItemDAO.get({"item_id": item_id})
        if not item:
            return await error_response("Item not found", 404)
        associated_items = [
            ItemDAO.get({"item_id": assoc_id}) for assoc_id in item.related_items
        ]
        if not associated_items:
            return await success_response("No associated items found", [], 200)
        available_associated_items = [
            item.to_dict()
            for item in associated_items
            if item.status == ItemStatus.ACTIVE
        ]
        return await success_response(
            "Available associated items retrieved successfully",
            available_associated_items,
            200,
        )
    except Exception as e:
        return await error_response(
            f"Error listing available associated items: {str(e)}", 400
        )


# @item_management.route('/list/item/discounted', methods=['GET'])
# async def list_discounted_items():
#     pass

# @item_management.route('/list/related/<item_id>', methods=['GET'])
# async def list_related_items(item_id):
#     pass


# --- Get Item Endpoints ---
@item_management.route("/id/<item_id>", methods=["GET"])
async def get_item(item_id):
    """
    Get an item by its ID.
    This endpoint will retrieve an item by its ID.
    It will take the item_id as a path parameter.
    It will return the item data if found.
    If the item does not exist, it will return a 404 error.
    If there is an error, it will return a 400 status code with the error message
    """
    logger.debug(f"Fetching item with ID: {item_id}")
    if not item_id:
        return await error_response("Item ID is required", 400)
    try:
        item = ItemDAO.get({"item_id": item_id})
        if not item:
            return await error_response("Item not found", 404)
        return await success_response(
            "Item retrieved successfully", item.to_dict(), 200
        )
    except Exception as e:
        return await error_response(f"Error retrieving item: {str(e)}", 400)


@item_management.route("/sku/<sku>", methods=["GET"])
async def get_item_by_sku(sku):
    """
    THis endpoint will retrieve an item by its SKU.
    It will take the SKU as a path parameter.
    It will return the item data if found.
    If the item does not exist, it will return a 404 error.
    If there is an error, it will return a 400 status code with the error message
    """
    if not sku:
        return await error_response("SKU is required", 400)
    try:
        results = ItemDAO.get_by_secondary_key("SKUIndex", "sku", sku)
        item = results[0] if results else None
        if not item:
            return await error_response("Item not found", 404)
        return await success_response(
            "Item retrieved successfully", item.to_dict(), 200
        )
    except Exception as e:
        return await error_response(f"Error retrieving item by SKU: {str(e)}", 400)


@item_management.route("/update/<item_id>/<status>", methods=["PUT"])
async def update_item_status(item_id, status):
    """
    Update the status of an item.
    This endpoint will update the status of an item.
    It will take the item_id as a path parameter
    and the status as a path parameter.
    The status can be 'active', 'inactive', 'archived', or 'deleted'.
    If the item does not exist, it will return a 404 error.
    If the update is successful, it will return a 200 status code.
    If there is an error, it will return a 400 status code with the error message
    Args:
        item_id (String): _The ID of the item to update_
        status (String): _The status to update the item to. It can be 'active', 'inactive', 'archived', or 'deleted'_

    Returns:
        Json: _A JSON response with the updated item data or an error message_
    """
    if not item_id or not status:
        return await error_response("Item ID and status are required", 400)
    try:
        item = ItemDAO.get({"item_id": item_id})
        if not item:
            return await error_response("Item not found", 404)
        if item.status in [
            ItemStatus.DELETED,
            ItemStatus.SUSPENDED,
            ItemStatus.ARCHIVED,
        ]:
            return await error_response("Cannot update status of a deleted item", 400)
        # Normalize status to ItemStatus
        match status.lower():
            case "active":
                item.status = ItemStatus.ACTIVE
            case "inactive":
                item.status = ItemStatus.INACTIVE
            case "archived":
                item.status = ItemStatus.ARCHIVED
            case "deleted":
                item.status = ItemStatus.DELETED
            case _:
                return await error_response("Invalid status", 400)
        ItemDAO.save(item)
        return await success_response(
            "Item status updated successfully", item.to_dict(), 200
        )
    except Exception as e:
        return await error_response(f"Error updating item status: {str(e)}", 400)


# --- Search Item Endpoints ---
# This endpoint is used to search for items by name or description
# It should return a list of items that match the search criteria
# The search can be done using a query parameter 'q'
@item_management.route("/search?q=<query>", methods=["GET"])
async def search_items(query):
    """
    Search for items by name or description.
    This endpoint will search for items by name or description.
    It will take a query parameter 'q' for the search term.
    It will return a list of items that match the search criteria.
    If there are no matching items, it will return an empty list with a 200 status code.
    If there is an error, it will return a 400 status code with the error message
    """
    if not query:
        return await error_response("Search query is required", 400)
    try:
        items = ItemDAO.search(query)
        if not items:
            return await success_response("No items found", [], 200)
        return await success_response(
            "Items retrieved successfully", [item.to_dict() for item in items], 200
        )
    except Exception as e:
        return await error_response(f"Error searching items: {str(e)}", 400)


# --- Customization Group Endpoints ---

@item_management.route("/<item_id>/customization-groups", methods=["POST"])
async def create_customization_group(item_id):
    data = await request.get_json()
    if not data:
        return await error_response("No data provided", 400)
    if not data.get("name"):
        return await error_response("name is required", 400)
    try:
        item = ItemDAO.get({"item_id": item_id})
        if not item:
            return await error_response("Item not found", 404)

        choices_data = data.get("choices", [])
        choices = []
        for c in choices_data:
            choice = CustomizationChoice(
                name=c.get("name"),
                price_modifier=c.get("price_modifier", "0.00"),
                sort_order=c.get("sort_order", 0),
                status="active",
            )
            choices.append(choice)

        group = CustomizationGroup(
            name=data.get("name"),
            type=data.get("type", "slot_fill"),
            is_required=data.get("is_required", True),
            min_quantity_per_choice=data.get("min_quantity_per_choice", 1),
            max_quantity_per_choice=data.get("max_quantity_per_choice"),
            sort_order=data.get("sort_order", 0),
            status="active",
            choices=choices,
        )

        existing_groups = getattr(item, "customization_groups", []) or []
        existing_groups = [
            CustomizationGroup.from_dict(g) if isinstance(g, dict) else g
            for g in existing_groups
        ]
        existing_groups.append(group)
        item.customization_groups = existing_groups
        ItemDAO.save(item)
        return await success_response("Customization group created successfully", group.to_dict(), 201)
    except Exception as e:
        return await error_response(f"Error creating customization group: {str(e)}", 400)


@item_management.route("/<item_id>/customization-groups", methods=["GET"])
async def list_customization_groups(item_id):
    try:
        item = ItemDAO.get({"item_id": item_id})
        if not item:
            return await error_response("Item not found", 404)
        groups = getattr(item, "customization_groups", []) or []
        groups_out = [g.to_dict() if hasattr(g, "to_dict") else g for g in groups]
        groups_out.sort(key=lambda g: g.get("sort_order") or 0)
        for g in groups_out:
            (g.get("choices") or []).sort(key=lambda c: c.get("sort_order") or 0)
        return await success_response("Customization groups retrieved", groups_out, 200)
    except Exception as e:
        return await error_response(f"Error retrieving customization groups: {str(e)}", 400)


@item_management.route("/<item_id>/customization-groups/<group_id>", methods=["PUT"])
async def update_customization_group(item_id, group_id):
    data = await request.get_json()
    if not data:
        return await error_response("No data provided", 400)
    try:
        item = ItemDAO.get({"item_id": item_id})
        if not item:
            return await error_response("Item not found", 404)

        groups = getattr(item, "customization_groups", []) or []
        groups = [CustomizationGroup.from_dict(g) if isinstance(g, dict) else g for g in groups]
        group = next((g for g in groups if g.customization_group_id == group_id), None)
        if not group:
            return await error_response("Customization group not found", 404)

        immutable = {"customization_group_id", "choices"}
        for key, value in data.items():
            if key in immutable:
                continue
            if key == "is_required":
                value = normalize_bool(value, True)
            setattr(group, key, value)

        item.customization_groups = groups
        ItemDAO.save(item)
        return await success_response("Customization group updated", group.to_dict(), 200)
    except Exception as e:
        return await error_response(f"Error updating customization group: {str(e)}", 400)


@item_management.route("/<item_id>/customization-groups/<group_id>", methods=["DELETE"])
async def deactivate_customization_group(item_id, group_id):
    try:
        item = ItemDAO.get({"item_id": item_id})
        if not item:
            return await error_response("Item not found", 404)

        groups = getattr(item, "customization_groups", []) or []
        groups = [CustomizationGroup.from_dict(g) if isinstance(g, dict) else g for g in groups]
        group = next((g for g in groups if g.customization_group_id == group_id), None)
        if not group:
            return await error_response("Customization group not found", 404)

        group.status = "inactive"
        item.customization_groups = groups
        ItemDAO.save(item)
        return await success_response("Customization group deactivated", {"customization_group_id": group_id}, 200)
    except Exception as e:
        return await error_response(f"Error deactivating customization group: {str(e)}", 400)


# --- Customization Choice Endpoints ---

@item_management.route("/<item_id>/customization-groups/<group_id>/choices", methods=["POST"])
async def create_customization_choices(item_id, group_id):
    data = await request.get_json()
    if not data:
        return await error_response("No data provided", 400)
    try:
        item = ItemDAO.get({"item_id": item_id})
        if not item:
            return await error_response("Item not found", 404)

        groups = getattr(item, "customization_groups", []) or []
        groups = [CustomizationGroup.from_dict(g) if isinstance(g, dict) else g for g in groups]
        group = next((g for g in groups if g.customization_group_id == group_id), None)
        if not group:
            return await error_response("Customization group not found", 404)

        entries = data if isinstance(data, list) else [data]
        created = []
        for entry in entries:
            if not entry.get("name"):
                return await error_response("name is required for each choice", 400)
            choice = CustomizationChoice(
                name=entry.get("name"),
                price_modifier=entry.get("price_modifier", "0.00"),
                sort_order=entry.get("sort_order", 0),
                status="active",
            )
            group.choices.append(choice)
            created.append(choice.to_dict())

        item.customization_groups = groups
        ItemDAO.save(item)
        return await success_response("Choice(s) created successfully", created if len(created) > 1 else created[0], 201)
    except Exception as e:
        return await error_response(f"Error creating choice: {str(e)}", 400)


@item_management.route("/<item_id>/customization-groups/<group_id>/choices/<choice_id>", methods=["PUT"])
async def update_customization_choice(item_id, group_id, choice_id):
    data = await request.get_json()
    if not data:
        return await error_response("No data provided", 400)
    try:
        item = ItemDAO.get({"item_id": item_id})
        if not item:
            return await error_response("Item not found", 404)

        groups = getattr(item, "customization_groups", []) or []
        groups = [CustomizationGroup.from_dict(g) if isinstance(g, dict) else g for g in groups]
        group = next((g for g in groups if g.customization_group_id == group_id), None)
        if not group:
            return await error_response("Customization group not found", 404)

        choices = [CustomizationChoice.from_dict(c) if isinstance(c, dict) else c for c in group.choices]
        choice = next((c for c in choices if c.choice_id == choice_id), None)
        if not choice:
            return await error_response("Choice not found", 404)

        for key, value in data.items():
            if key == "choice_id":
                continue
            setattr(choice, key, value)

        group.choices = choices
        item.customization_groups = groups
        ItemDAO.save(item)
        return await success_response("Choice updated", choice.to_dict(), 200)
    except Exception as e:
        return await error_response(f"Error updating choice: {str(e)}", 400)


@item_management.route("/<item_id>/customization-groups/<group_id>/choices/bulk-update", methods=["PUT"])
async def bulk_update_customization_choices(item_id, group_id):
    """Replace or patch multiple choices in a single write.

    Body: list of choice objects. Each entry must include `choice_id`.
    - If `choice_id` matches an existing choice, that choice is patched.
    - If `choice_id` is absent or "new", a new choice is created.
    Unknown choice_ids return a per-entry error without aborting others.
    One DynamoDB write regardless of how many choices are touched.
    """
    data = await request.get_json()
    if not data:
        return await error_response("No data provided", 400)
    entries = data if isinstance(data, list) else [data]
    try:
        item = ItemDAO.get({"item_id": item_id})
        if not item:
            return await error_response("Item not found", 404)

        groups = getattr(item, "customization_groups", []) or []
        groups = [CustomizationGroup.from_dict(g) if isinstance(g, dict) else g for g in groups]
        group = next((g for g in groups if g.customization_group_id == group_id), None)
        if not group:
            return await error_response("Customization group not found", 404)

        choices = [CustomizationChoice.from_dict(c) if isinstance(c, dict) else c for c in group.choices]
        choices_by_id = {c.choice_id: c for c in choices}

        updated = []
        created = []
        errors = []

        for entry in entries:
            cid = entry.get("choice_id")
            if not cid or cid == "new":
                if not entry.get("name"):
                    errors.append({"entry": entry, "error": "name is required for new choices"})
                    continue
                choice = CustomizationChoice(
                    name=entry.get("name"),
                    price_modifier=entry.get("price_modifier", "0.00"),
                    sort_order=entry.get("sort_order", 0),
                    status=entry.get("status", "active"),
                )
                choices.append(choice)
                created.append(choice.to_dict())
            elif cid in choices_by_id:
                choice = choices_by_id[cid]
                for key, value in entry.items():
                    if key == "choice_id":
                        continue
                    setattr(choice, key, value)
                updated.append(choice.to_dict())
            else:
                errors.append({"choice_id": cid, "error": "Choice not found"})

        group.choices = choices
        item.customization_groups = groups
        ItemDAO.save(item)
        return await success_response(
            "Bulk update complete",
            {"updated": updated, "created": created, "errors": errors},
            200,
        )
    except Exception as e:
        return await error_response(f"Error bulk-updating choices: {str(e)}", 400)


@item_management.route("/<item_id>/customization-groups/<group_id>/choices/<choice_id>", methods=["DELETE"])
async def deactivate_customization_choice(item_id, group_id, choice_id):
    try:
        item = ItemDAO.get({"item_id": item_id})
        if not item:
            return await error_response("Item not found", 404)

        groups = getattr(item, "customization_groups", []) or []
        groups = [CustomizationGroup.from_dict(g) if isinstance(g, dict) else g for g in groups]
        group = next((g for g in groups if g.customization_group_id == group_id), None)
        if not group:
            return await error_response("Customization group not found", 404)

        choices = [CustomizationChoice.from_dict(c) if isinstance(c, dict) else c for c in group.choices]
        choice = next((c for c in choices if c.choice_id == choice_id), None)
        if not choice:
            return await error_response("Choice not found", 404)

        choice.status = "inactive"
        group.choices = choices
        item.customization_groups = groups
        ItemDAO.save(item)
        return await success_response("Choice deactivated", {"choice_id": choice_id}, 200)
    except Exception as e:
        return await error_response(f"Error deactivating choice: {str(e)}", 400)


@item_management.route("/bulk-create", methods=["POST"])
async def bulk_create_items():
    try:
        data = await request.get_json()
        if not data:
            return await error_response("No data provided", 400)
        entries = data if isinstance(data, list) else [data]
        if not entries:
            return await error_response("No items provided", 400)
        created = []
        next_sort_order_by_category = {}
        for entry in entries:
            if not entry.get("item_id"):
                entry["item_id"] = Item.generate_object_id()
            entry["is_taxable"] = normalize_bool(entry.get("is_taxable", True), True)
            item = Item.from_dict(entry)
            if item.sort_order is None:
                if item.category_id not in next_sort_order_by_category:
                    next_sort_order_by_category[item.category_id] = _next_item_sort_order(item.category_id)
                item.sort_order = next_sort_order_by_category[item.category_id]
                next_sort_order_by_category[item.category_id] += 1
            _assign_option_append_sort_order(item.options)
            ItemDAO.create(item)
            created.append(item.to_dict())
        return await success_response(f"{len(created)} item(s) created successfully", {"created": created, "errors": []}, 201)
    except Exception as e:
        logger.error("Error in bulk_create_items: %s", e)
        return await error_response(f"Error bulk creating items: {str(e)}", 400)


@item_management.route("/bulk-update", methods=["PUT"])
async def bulk_update_items():
    try:
        data = await request.get_json()
        if not data:
            return await error_response("No data provided", 400)
        entries = data if isinstance(data, list) else [data]
        if not entries:
            return await error_response("No items provided", 400)
        updated = []
        errors = []
        for entry in entries:
            item_id = entry.get("item_id")
            if not item_id:
                errors.append({"entry": entry, "error": "item_id is required"})
                continue
            item = ItemDAO.get({"item_id": item_id})
            if not item:
                errors.append({"item_id": item_id, "error": "Item not found"})
                continue
            for key, value in entry.items():
                if key in ("is_taxable", "is_front_visible"):
                    value = normalize_bool(value, True)
                setattr(item, key, value)
            ItemDAO.save(item)
            updated.append(item.to_dict())
        result = {"updated": updated}
        if errors:
            result["errors"] = errors
        return await success_response(f"{len(updated)} item(s) updated successfully", result)
    except Exception as e:
        logger.error("Error in bulk_update_items: %s", e)
        return await error_response(f"Error bulk updating items: {str(e)}", 400)
