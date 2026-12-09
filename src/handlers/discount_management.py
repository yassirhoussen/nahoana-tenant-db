from decimal import Decimal
from quart import Blueprint, request
from src.utils.response import success_response, error_response
from src.models.discount import Discount
from src.models.constants import DiscountScope
from src.dao.discount_dao import DiscountDAO
from src.utils.utils import parse_iso_datetime, parse_pagination_params, build_pagination
import logging
logger = logging.getLogger(__name__)

# Define the blueprint for item management
# This will handle all item-related endpoints
# The blueprint will be registered in the main app file
# with the prefix '/api/discounts"'
discount_management = Blueprint('discount_management', __name__)

data_types = {
    'min_quantity': int,
    'discount_value': Decimal,
    'start_datetime': parse_iso_datetime,
    'end_datetime': parse_iso_datetime
}

@discount_management.route('/create', methods=['POST'])
async def create_discount():
    """
    this endpoint creates a new discount.
    It expects a JSON payload with the following fields:
    - name: name of the discount
    - description: description of the discount
    - discount_type: type of the discount (e.g., percentage, fixed amount)
    - value: value of the discount (e.g., 10% or $5)
    - scope: scope of the discount (e.g., item, category, order)
    - start_date: start date of the discount 
    - end_date: end date of the discount
    - active: whether the discount is active (default: True)
    - based on the scope, it may also require:
      - item_id: ID of the item for item-specific discounts
      - associated_item_ids: list of IDs for associated items
      - category_id: ID of the category for category-specific discounts
    - code: optional discount code
    
    returns a JSON response with the created discount details or an error message.
    """
    try:
        data = await request.get_json()
        if not data:
            return await error_response("Invalid JSON payload", 400)
        # Validate required fields
        required_fields = ['name', 'description', 'start_datetime', 'end_datetime', 'scope']
        match data.get('scope'):
            case DiscountScope.ITEM:
                required_fields.extend(['item_id'])
            case DiscountScope.ASSOCIATED_ITEMS:
                required_fields.extend(['associated_item_ids'])
            case DiscountScope.CATEGORY:
                required_fields.extend(['category_id'])
        if not all(field in data for field in required_fields):
            logger.debug("Missing required fields:", required_fields)
            return await error_response(f"Missing required fields: {', '.join(required_fields)}", 400)
        else:
            for field in required_fields:
                if not data.get(field):
                    print (f"Field '{field}' cannot be empty")
                    return await error_response(f"Field '{field}' cannot be empty", 400)
         # Generate discount_id if not present
        if not data.get('discount_id'):
            data['discount_id'] = Discount.generate_object_id()
        # Hydrate the discount object directly from dict
        discount = Discount.from_dict(data)
        logger.debug("Creating discount with data:", discount.to_dict())
        # Save the discount to the database
        DiscountDAO.save(discount)
        return await success_response("discount successfully created", discount.to_dict(), 201)
    except Exception as e:
        logger.error("Error in create_discount: %s", e)
        return await error_response(f"Error creating discount: {str(e)}", 500) 
    
@discount_management.route('/id/<discount_id>', methods=['GET'])
async def get_discount(discount_id):
    """
    This endpoint retrieves a discount by its ID.
    It returns the discount details in JSON format.
    If the discount is not found, it returns a 404 error.
    If there is an error, it returns a JSON object with an error message:
    {
        "error": "Error message"
    }
    Args:
        discount_id (String): The ID of the discount to retrieve.
    """
    try:
        logger.debug("Fetching discount with ID:", discount_id)
        discount = DiscountDAO.get({"discount_id": discount_id})
        print ("Retrieved discount:", discount)
        if not discount:
            return await error_response("Discount not found", 404)
        return await success_response("record found successfully", discount.to_dict())
    except Exception as e:
        logger.error("Error in get_discount: %s", e)
        return await error_response(f"Error retrieving discount: {str(e)}", 500)
   
@discount_management.route('/update/<discount_id>', methods=['PUT']) 
async def update_discount(discount_id):
    """
    This endpoint allows you to update a discount.
    It expects a JSON body with the updated discount details.
    If the discount is not found, it returns a 404 error.
    If the update is successful, it returns a success response.
    If there is an error, it returns a JSON object with an error message:
    {
        "error": "Error message"
    }
    Args:
        discount_id (String): The ID of the discount to update.
    """
    try:
        data = await request.get_json()
        if not data:
            return await error_response("No data provided", 400)
        discount = DiscountDAO.get({"discount_id": discount_id})
        if not discount:
            return await error_response("Discount not found", 404)
        # Update discount attributes based on provided data
        for field, field_type in data_types.items():
            if field in data:
                try:
                    data[field] = field_type(data[field])
                except Exception as e:
                    logger.error(f"Error converting field '{field}' to {field_type}: {e}")
                    return await error_response(f"Invalid value for field '{field}'", 400)
        logger.debug("Updating discount with data:", data)
        # Use the new partial_update method to update the discount
        discount = Discount.partial_update(discount, data)
        DiscountDAO.save(discount)
        return await success_response("discount saved successfully", discount.to_dict(), 200)
    except Exception as e:
        print ("Error in update_discount:", e)
        return await error_response(f"Error updating discount: {str(e)}", 500)
    
@discount_management.route('/list', methods=['GET'])
async def get_all_discounts():
    import base64 as _b64
    import json as _json
    try:
        limit, cursor = parse_pagination_params(request.args)
        q = (request.args.get("q") or "").strip().lower()
        status_filter = (request.args.get("status") or "").strip()
        type_filter   = (request.args.get("type") or "").strip()

        if not q and not status_filter and not type_filter:
            discounts, next_cursor = DiscountDAO.list_page(limit=limit, cursor=cursor)
            return await success_response(
                "All discounts retrieved successfully",
                [discount.to_dict() for discount in discounts],
                200,
                pagination=build_pagination(limit, cursor, next_cursor),
            )

        all_discounts = DiscountDAO.scan()
        if status_filter:
            all_discounts = [d for d in all_discounts if (getattr(d, "status", "") or "") == status_filter]
        if type_filter:
            all_discounts = [d for d in all_discounts if (getattr(d, "type", "") or "") == type_filter]
        if q:
            all_discounts = [
                d for d in all_discounts
                if q in (getattr(d, "code", "") or "").lower()
                or q in (getattr(d, "name", "") or "").lower()
            ]

        start = 0
        if cursor:
            try:
                start = int(_json.loads(_b64.b64decode(cursor).decode()).get("offset", 0))
            except Exception:
                start = 0
        page = all_discounts[start : start + limit]
        next_cursor = None
        if start + limit < len(all_discounts):
            next_cursor = _b64.b64encode(_json.dumps({"offset": start + limit}).encode()).decode()

        return await success_response(
            "All discounts retrieved successfully",
            [d.to_dict() for d in page],
            200,
            pagination=build_pagination(limit, cursor, next_cursor),
        )
    except Exception as e:
        logger.error("Error in get_all_discounts: %s", e)
        return await error_response(f"Error retrieving discounts: {str(e)}", 500)
    
@discount_management.route('/delete/<discount_id>', methods=['DELETE'])
async def delete_discount(discount_id):
    """
    This endpoint deletes a discount by its ID.
    If the discount is not found, it returns a 404 error.
    If the deletion is successful, it returns a success response.
    If there is an error, it returns a JSON object with an error message:
    {
        "error": "Error message"
    }
    Args:
        discount_id (String): The ID of the discount to delete.
    """
    try:
        discount = DiscountDAO.get({"discount_id": discount_id})
        if not discount:
            return await error_response("Discount not found", 404)
        DiscountDAO.delete(discount.discount_id)
        return await success_response({"message": "Discount deleted successfully"})
    except Exception as e:
        logger.error("Error in delete_discount: %s", e)
        return await error_response(f"Error deleting discount: {str(e)}", 500)
    
@discount_management.route('/activate/<discount_id>', methods=['POST'])
async def activate_discount(discount_id):
    """
    This endpoint activates a discount by its ID.
    If the discount is not found, it returns a 404 error.
    If the activation is successful, it returns a success response.
    If there is an error, it returns a JSON object with an error message:
    {
        "error": "Error message"
    }
    Args:
        discount_id (String): The ID of the discount to activate.
    """
    try:
        discount = DiscountDAO.get({"discount_id": discount_id})
        if not discount:
            return await error_response("Discount not found", 404)
        discount.status = "ACTIVE"
        DiscountDAO.save(discount)
        return await success_response("activation successful", discount.to_dict())
    except Exception as e:
        print ("Error in activate_discount:", e)
        return await error_response(f"Error activating discount: {str(e)}", 500)

@discount_management.route('/deactivate/<discount_id>', methods=['POST'])
async def deactivate_discount(discount_id):
    """
    This endpoint deactivates a discount by its ID.
    If the discount is not found, it returns a 404 error.
    If the deactivation is successful, it returns a success response.
    If there is an error, it returns a JSON object with an error message:
    {
        "error": "Error message"
    }
    Args:
        discount_id (String): The ID of the discount to deactivate.
    """
    try:
        discount = DiscountDAO.get({"discount_id": discount_id})
        if not discount:
            return await error_response("Discount not found", 404)
        discount.status = "INACTIVE"
        DiscountDAO.save(discount)
        return await success_response("discount deactivated", discount.to_dict())
    except Exception as e:
        print ("Error in deactivate_discount:", e)
        return await error_response(f"Error deactivating discount: {str(e)}", 500)

@discount_management.route('/lookup', methods=['GET'])
async def lookup_discount_by_code():
    """
    GET /api/discounts/lookup?code=<str>
    Looks up a discount by its human-readable code using the CodeIndex GSI.
    Returns 404 if no discount with that code exists.
    Returns 410 if the discount exists but is inactive or outside its valid date range.
    """
    try:
        code = request.args.get("code", "").strip()
        if not code:
            return await error_response("code query parameter is required", 400)

        matches = DiscountDAO.get_by_secondary_key("CodeIndex", "code", code)
        if not matches:
            return await error_response("Discount code not found", 404)

        discount = matches[0]
        if not discount.is_active:
            return await error_response(
                "Discount code is inactive or has expired", 410
            )

        return await success_response("Discount found", discount.to_dict(), 200)
    except Exception as e:
        logger.error("Error in lookup_discount_by_code: %s", e)
        return await error_response(f"Error looking up discount: {str(e)}", 500)


@discount_management.route('/bulk-create', methods=['POST'])
async def bulk_create_discounts():
    try:
        data = await request.get_json()
        if not data:
            return await error_response("No data provided", 400)
        entries = data if isinstance(data, list) else [data]
        if not entries:
            return await error_response("No discounts provided", 400)
        required_fields = ['name', 'description', 'start_datetime', 'end_datetime', 'scope']
        created = []
        errors = []
        for entry in entries:
            scope_fields = list(required_fields)
            match entry.get('scope'):
                case DiscountScope.ITEM:
                    scope_fields.append('item_id')
                case DiscountScope.ASSOCIATED_ITEMS:
                    scope_fields.append('associated_item_ids')
                case DiscountScope.CATEGORY:
                    scope_fields.append('category_id')
            missing = [f for f in scope_fields if not entry.get(f)]
            if missing:
                errors.append({"entry": entry, "error": f"Missing required fields: {', '.join(missing)}"})
                continue
            if not entry.get('discount_id'):
                entry['discount_id'] = Discount.generate_object_id()
            discount = Discount.from_dict(entry)
            DiscountDAO.save(discount)
            created.append(discount.to_dict())
        return await success_response(f"{len(created)} discount(s) created successfully", {"created": created, "errors": errors}, 201)
    except Exception as e:
        logger.error("Error in bulk_create_discounts: %s", e)
        return await error_response(f"Error bulk creating discounts: {str(e)}", 500)


@discount_management.route('/bulk-update', methods=['PUT'])
async def bulk_update_discounts():
    try:
        data = await request.get_json()
        if not data:
            return await error_response("No data provided", 400)
        entries = data if isinstance(data, list) else [data]
        if not entries:
            return await error_response("No discounts provided", 400)
        updated = []
        errors = []
        for entry in entries:
            discount_id = entry.get("discount_id")
            if not discount_id:
                errors.append({"entry": entry, "error": "discount_id is required"})
                continue
            discount = DiscountDAO.get({"discount_id": discount_id})
            if not discount:
                errors.append({"discount_id": discount_id, "error": "Discount not found"})
                continue
            for field, field_type in data_types.items():
                if field in entry:
                    try:
                        entry[field] = field_type(entry[field])
                    except Exception as conv_err:
                        errors.append({"discount_id": discount_id, "error": f"Invalid value for '{field}': {conv_err}"})
                        break
            else:
                discount = Discount.partial_update(discount, entry)
                DiscountDAO.save(discount)
                updated.append(discount.to_dict())
        result = {"updated": updated}
        if errors:
            result["errors"] = errors
        return await success_response(f"{len(updated)} discount(s) updated successfully", result)
    except Exception as e:
        logger.error("Error in bulk_update_discounts: %s", e)
        return await error_response(f"Error bulk updating discounts: {str(e)}", 500)


@discount_management.route('/search', methods=['GET'])
async def search_discounts():
    """
    This endpoint searches for discounts based on query parameters.
    It supports filtering by name, code, status, and scope.
    Returns a JSON array of matching discounts.
    If there is an error, it returns a JSON object with an error message:
    {
        "error": "Error message"
    }
    example query:
    /api/discounts/search?name=summer&status=ACTIVE&scope=ITEM
    Returns:
    [
        {
            "discount_id": "12345",
            "name": "Summer Sale",
            "code": "SUMMER2023",
            "status": "ACTIVE",
            "scope": "ITEM",
            "start_datetime": "2023-06-01T00:00:00",
            "end_datetime": "2023-08-31T23:59:59",
            "min_quantity": 1,
            "price": "10.00",
            "percent": "0.10",
            "item_id": "item123",
            "associated_item_ids": [],
            "category_id": "",
            "description": "10% off all items",
            "is_active": true
        },
        ...
    ]
    """
    try:
        query_params = request.args
        filters = {key: value for key, value in query_params.items() if value}
        discounts = DiscountDAO.search(filters)
        return await success_response("match founds", [discount.to_dict() for discount in discounts])
    except Exception as e:
        logger.error("Error in search_discounts: %s", e)
        return await error_response(f"Error searching discounts: {str(e)}", 500)

