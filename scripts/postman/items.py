"""Postman collection for /api/items (docs/new/ITEM_HANDLER.md)."""
from scripts.postman.builder import collection, common_folders, folder, req


def build():
    c = common_folders()
    item = {"name": "Postman Macaron Box", "price": "24.00", "quantity": 10, "sku": "PM-{{$timestamp}}", "status": "active",
            "is_front_visible": True, "is_taxable": True}
    return collection(
        "nahoana-tenant-db: items (BaseHandler)",
        "Create an item, read it every way, update it, add an option, soft-delete it. See docs/HOWTO/HOWTO_POSTMAN.md.",
        {"item_id": "", "sku": "", "etag": "", "category_id": ""},
        c["health"],
        folder(
            "1. Create",
            req("Create a category (saves category_id)", "POST", "/api/categories/create", expect=201, body={"name": "Postman Boxes {{$timestamp}}"},
                save={"category_id": "data.category_id"}),
            req("Create an item (saves item_id, sku)", "POST", "/api/items/create", expect=201, etag=True,
                body={**item, "category_id": "{{category_id}}"}, save={"item_id": "data.item_id", "sku": "data.sku"}),
            req("Create: name missing (400)", "POST", "/api/items/create", expect=400, body={"price": "1.00"}),
            req("Create: unknown field (400)", "POST", "/api/items/create", expect=400, body={**item, "oops": 1}),
            req("Create: item_id is not accepted (400)", "POST", "/api/items/create", expect=400, body={**item, "item_id": "mine"}),
        ),
        folder(
            "2. Read",
            req("Get by id", "GET", "/api/items/id/{{item_id}}", expect=200, etag=True),
            req("Find by sku (unique)", "GET", "/api/items/sku/{{sku}}", expect=200),
            req("Find by category", "GET", "/api/items/category_id/{{category_id}}", expect=200),
            req("Items of a category (alias)", "GET", "/api/items/list/category/{{category_id}}", expect=200),
            req("Items of a category, storefront key", "GET", "/api/items/list/category/{{category_id}}", key="ecom_key", expect=200),
            req("List", "GET", "/api/items/list", expect=200, query={"limit": 5}),
            req("List: search", "GET", "/api/items/list", expect=200, query={"q": "Postman"}),
            req("List: storefront-visible only", "GET", "/api/items/list", expect=200, query={"front_visible": "true"}),
            req("List: unknown filter (400)", "GET", "/api/items/list", expect=400, query={"nope": 1}),
            req("Search", "GET", "/api/items/search", expect=200, query={"q": "Postman"}),
            req("Get: not found (404)", "GET", "/api/items/id/items_missing", expect=404),
        ),
        folder(
            "3. Update",
            req("Update the price (PUT)", "PUT", "/api/items/update/{{item_id}}", expect=200, body={"price": "26.00"}, headers={"If-Match": "{{etag}}"}),
            req("Update (POST twin)", "POST", "/api/items/update/{{item_id}}", expect=200, body={"description": "Twelve flavours"}),
            req("Update: unknown field (400)", "PUT", "/api/items/update/{{item_id}}", expect=400, body={"oops": 1}),
            req("Update: not found (404)", "PUT", "/api/items/update/items_missing", expect=404, body={"price": "1.00"}),
        ),
        folder(
            "4. Delete (soft)",
            req("Delete", "DELETE", "/api/items/delete/{{item_id}}", expect=200),
            req("Still readable, status deleted", "GET", "/api/items/id/{{item_id}}", expect=200),
        ),
        folder(
            "5. Not across tenants",
            req("The other tenant's key (404)", "GET", "/api/items/id/{{item_id}}", key="other_admin_key", expect=404),
        ),
    )
