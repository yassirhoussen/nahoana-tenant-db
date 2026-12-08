from quart import Blueprint, request
from src.handlers.item_management import list_items_by_category_id
from src.utils.response import success_response, error_response
from src.utils.utils import parse_pagination_params, build_pagination
from src.models.category import Category
from src.dao.category_dao import CategoryDAO
from src.models.constants import CategoryStatus
import logging
logger = logging.getLogger(__name__)

# Define the blueprint for category management
# This will handle all category-related endpoints
# The blueprint will be registered in the main app file
# with the prefix '/api/categories'
category_management = Blueprint('category_management', __name__)


def _category_sort_key(category):
    sort_order = getattr(category, "sort_order", None)
    return (sort_order is None, sort_order or 0, (getattr(category, "name", "") or "").lower())


def _sort_categories(categories):
    return sorted(categories, key=_category_sort_key)


def _next_category_sort_order():
    """Append-to-end default: max(sort_order) + 1 across all categories, 0 if none set."""
    existing = [c.sort_order for c in CategoryDAO.scan() if getattr(c, "sort_order", None) is not None]
    return (max(existing) + 1) if existing else 0

# @category_management.before_request
# @require_auth
# @role_required(['user', 'admin'])
# async def before_request():
#     pass  # The decorators will enforce auth/role; no body needed

# Create a new category
# This endpoint will create a new category
# It will take the category data as a JSON body 
# It will return the created category data
# If the creation is successful, it will return a 201 status code
# If there is an error, it will return a 400 status code with the error message
@category_management.route('/create', methods=['POST'])
async def create_category():
    try:
        data = await request.get_json()
        if not data:
            return await error_response("No data provided", status_code=400)
        
        category = Category.from_dict(data)
        if category.sort_order is None:
            category.sort_order = _next_category_sort_order()
        CategoryDAO.save(category)
        return await success_response("Category created successfully", category.to_dict())
    except Exception as e:
        return await error_response(f"Error creating category: {str(e)}", status_code=400)

# Update an existing category
# This endpoint will update an existing category
# It will take the category_id as a path parameter
# and the updated data as a JSON body
# It will return the updated category data
# If the category does not exist, it will return a 404 error
# If the update is successful, it will return a 200 status code
# If there is an error, it will return a 400 status code with the error message
@category_management.route('/update/<category_id>', methods=['PUT'])
async def update_category(category_id):
    try:
        data = await request.get_json()
        if not data:
            return await error_response("No data provided", status_code=400)
        
        category = CategoryDAO.get({"category_id": category_id})
        if not category:
            return await error_response("Category not found", status_code=404)
        for key, value in data.items():
            setattr(category, key, value)
        CategoryDAO.save(category)
        return await success_response("Category updated successfully", category.to_dict())
    except Exception as e:
        return await error_response(f"Error updating category: {str(e)}", status_code=400)

    
# Delete a category
# This endpoint will delete a category
# It will take the category_id as a path parameter
# It will return a success message if the deletion is successful
# If the category does not exist, it will return a 404 error
# If the deletion is successful, it will return a 200 status code
# If there is an error, it will return a 400 status code with the error message
@category_management.route('/delete/<category_id>', methods=['DELETE'])
async def delete_category(category_id):
    try:
        category = CategoryDAO.get({"category_id": category_id})
        if not category:
            return await error_response("Category not found", status_code=404)
        category.status = CategoryStatus.DELETED  # Soft delete
        CategoryDAO.delete(category)
        return await success_response("Category deleted successfully", category.to_dict())
    except Exception as e:
        return await error_response(f"Error deleting category: {str(e)}", status_code=400)

# Get a category by its ID
# This endpoint will retrieve a category by its ID
# It will take the category_id as a path parameter
# It will return the category data if found
@category_management.route('/id/<category_id>', methods=['GET'])
async def get_category(category_id):
    try:
        category = CategoryDAO.get({"category_id": category_id})
        if not category:
            return await error_response("Category not found", status_code=404)
        return await success_response("Category retrieved", category.to_dict())
    except Exception as e:
        return await error_response(f"Error retrieving category: {str(e)}", status_code=400)

# Get a category by its name
# This endpoint will retrieve a category by its name
# It will take the category_name as a path parameter
# It will return the category data if found
# If the category does not exist, it will return a 404 error
# If there is an error, it will return a 400 status code with the error message
@category_management.route('/name/<category_name>', methods=['GET'])
async def get_category_by_name(category_name):
    try:
        categories = CategoryDAO.find_by_attribute("name", category_name)
        if not categories:
            return await error_response("Category not found", status_code=404)
        category = categories[0]  # Assuming name is unique, take the first match
        if not category:
            return await error_response("Category not found", status_code=404)
        return await success_response("Category retrieved", category.to_dict())
    except Exception as e:
        return await error_response(f"Error retrieving category: {str(e)}", status_code=400)
    
    
@category_management.route('/update/<category_id>/status/<status>', methods=['PUT'])
async def change_category_status(category_id, status):
    """
    Change the status of a category.
    This endpoint will change the status of a category to active or inactive.
    It will take the category_id as a path parameter and the new status as a path parameter.
    It will return the updated category data.
    If the category does not exist, it will return a 404 error.
    If the update is successful, it will return a 200 status code.
    If there is an error, it will return a 400 status code with the error message.
    Args:
        category_id (String): _The ID of the item to update_
        status (String): _The status to update the item to. It can be 'active', 'inactive', 'archived', or 'deleted'_
    """
    try:
        category = CategoryDAO.get({"category_id": category_id})
        if not category:
            return await error_response("Category not found", status_code=404)
        if category.status in [CategoryStatus.DELETED, CategoryStatus.ARCHIVED, CategoryStatus.DELETED]:
            return await error_response("Cannot change status of deleted or archived category", status_code=400)
        if status not in [CategoryStatus.ACTIVE, CategoryStatus.INACTIVE, CategoryStatus.DELETED]:
            return await error_response("Invalid status", status_code=400)
        # Normalize status to ItemStatus
        match status.lower():
            case "active":
                category.status = CategoryStatus.ACTIVE
            case "inactive":
                category.status = CategoryStatus.INACTIVE
            case "archived":
                category.status = CategoryStatus.ARCHIVED
            case "deleted":
                category.status = CategoryStatus.DELETED
            case _:
                return await error_response("Invalid status", 400)
        CategoryDAO.save(category)
        return await success_response("Category status updated successfully", category.to_dict())
    except Exception as e:
        logger.error("Error in change_category_status: %s", e)
        return await error_response(f"Error updating category status: {str(e)}", status_code=400)
    
# --- Category Management Endpoints ---


# Get items by category ID
# This endpoint will retrieve items that belong to a specific category
# It will take the category_id as a path parameter
# It will return a list of items in that category
@category_management.route('/list/category/<category_id>', methods=['GET'])
async def get_items_by_category(category_id):
    try:
        return await list_items_by_category_id(category_id)
    except Exception as e:
        return await error_response(f"Error retrieving items by category: {str(e)}", status_code=400)
    
# List all categories
# This endpoint will retrieve all categories
# It will return a list of all categories
# If there are no categories, it will return an empty list
# If there is an error, it will return a 400 status code with the error message
@category_management.route('/list', methods=['GET'])
async def list_categories():
    import base64 as _b64
    import json as _json
    try:
        limit, cursor = parse_pagination_params(request.args)
        q = (request.args.get("q") or "").strip().lower()
        status_filter = (request.args.get("status") or "").strip()

        # Always sorted ascending by sort_order (name-alpha tiebreak when null/equal),
        # so this always scans + sorts rather than using the unordered DynamoDB-paginated
        # fast path — sort_order ordering must hold across pages, not just within one.
        all_cats = CategoryDAO.scan()
        if status_filter:
            all_cats = [c for c in all_cats if (getattr(c, "status", "") or "") == status_filter]
        if q:
            all_cats = [
                c for c in all_cats
                if q in (getattr(c, "name", "") or "").lower()
                or q in (getattr(c, "description", "") or "").lower()
            ]
        all_cats = _sort_categories(all_cats)

        start = 0
        if cursor:
            try:
                start = int(_json.loads(_b64.b64decode(cursor).decode()).get("offset", 0))
            except Exception:
                start = 0
        page = all_cats[start : start + limit]
        next_cursor = None
        if start + limit < len(all_cats):
            next_cursor = _b64.b64encode(_json.dumps({"offset": start + limit}).encode()).decode()

        return await success_response(
            "Categories retrieved",
            [c.to_dict() for c in page],
            pagination=build_pagination(limit, cursor, next_cursor),
        )
    except Exception as e:
        return await error_response(f"Error listing categories: {str(e)}", status_code=400)


# List categories by status
# This endpoint will retrieve categories by their status
# It will take the status as a path parameter
# It will return a list of categories with that status
# If there are no categories with that status, it will return an empty list
# If there is an error, it will return a 400 status code with the error message
# Valid statuses are: active, inactive, archived, deleted
@category_management.route('/list/status/<status>', methods=['GET'])
async def list_categories_by_status(status):
    try:
        if status not in [CategoryStatus.ACTIVE, CategoryStatus.INACTIVE, CategoryStatus.SUSPENDED, CategoryStatus.ARCHIVED, CategoryStatus.DELETED]:
            return await error_response("Invalid status", status_code=400)
        # Normalize status to CategoryStatus
        match status.lower():
            case "active":
                status = CategoryStatus.ACTIVE
            case "inactive":
                status = CategoryStatus.INACTIVE
            case "suspended":
                status = CategoryStatus.SUSPENDED
            case "archived":
                status = CategoryStatus.ARCHIVED
            case "deleted":
                status = CategoryStatus.DELETED
            case _:
                return await error_response("Invalid status", 400)
        # Retrieve categories by status
        limit, cursor = parse_pagination_params(request.args)
        categories, next_cursor = CategoryDAO.list_page(
            limit=limit, cursor=cursor, filter_attr="status", filter_value=status
        )
        return await success_response(
            "Categories retrieved",
            [category.to_dict() for category in categories],
            pagination=build_pagination(limit, cursor, next_cursor),
        )
    except Exception as e:
        logger.error("Error in list_categories_by_status: %s", e)
        return await error_response(f"Error listing active categories: {str(e)}", status_code=400)


@category_management.route('/bulk-create', methods=['POST'])
async def bulk_create_categories():
    try:
        data = await request.get_json()
        if not data:
            return await error_response("No data provided", status_code=400)
        items = data if isinstance(data, list) else [data]
        if not items:
            return await error_response("No categories provided", status_code=400)
        created = []
        next_sort_order = _next_category_sort_order()
        for entry in items:
            category = Category.from_dict(entry)
            if category.sort_order is None:
                category.sort_order = next_sort_order
                next_sort_order += 1
            CategoryDAO.save(category)
            created.append(category.to_dict())
        return await success_response(f"{len(created)} category/categories created successfully", {"created": created, "errors": []}, 201)
    except Exception as e:
        return await error_response(f"Error bulk creating categories: {str(e)}", status_code=400)


@category_management.route('/bulk-update', methods=['PUT'])
async def bulk_update_categories():
    try:
        data = await request.get_json()
        if not data:
            return await error_response("No data provided", status_code=400)
        items = data if isinstance(data, list) else [data]
        if not items:
            return await error_response("No categories provided", status_code=400)
        updated = []
        errors = []
        for entry in items:
            category_id = entry.get("category_id")
            if not category_id:
                errors.append({"entry": entry, "error": "category_id is required"})
                continue
            category = CategoryDAO.get({"category_id": category_id})
            if not category:
                errors.append({"category_id": category_id, "error": "Category not found"})
                continue
            for key, value in entry.items():
                if key != "category_id":
                    setattr(category, key, value)
            CategoryDAO.save(category)
            updated.append(category.to_dict())
        result = {"updated": updated}
        if errors:
            result["errors"] = errors
        return await success_response(f"{len(updated)} category/categories updated successfully", result)
    except Exception as e:
        return await error_response(f"Error bulk updating categories: {str(e)}", status_code=400)


# --- End of Category Management Endpoints ---