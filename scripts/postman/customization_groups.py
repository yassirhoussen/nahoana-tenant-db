"""Postman collection for /api/customization-groups, the shared library (docs/new/CUSTOMIZATION_GROUP_LIBRARY_REQUEST.md)."""
from scripts.postman.builder import collection, common_folders, folder, req


def build():
    c = common_folders()
    group = {"name": "Postman Flavors {{$timestamp}}", "type": "slot_fill", "is_required": True,
             "choices": [{"name": "Madagascar Vanilla"}, {"name": "Strawberry", "price_modifier": "0.50"}]}
    return collection(
        "nahoana-tenant-db: customization group library (BaseHandler)",
        "A group is created once and linked to many items (or to one option of an item, or to a whole category). Needs the tenant's "
        "`customization` feature on; linking one group to a second item or category also needs `shared_customization_groups` on "
        "(otherwise 403 FEATURE_DISABLED), and putting the item in a second category needs `multi_category`. See docs/HOWTO/HOWTO_POSTMAN.md.",
        {"group_id": "", "copy_id": "", "item_id": "", "option_id": "", "etag": "", "category_id": ""},
        c["health"],
        folder(
            "1. Create",
            req("Create a group (saves group_id)", "POST", "/api/customization-groups/create", expect=201, etag=True, body=group,
                save={"group_id": "data.customization_group_id"}),
            req("Create: name missing (400)", "POST", "/api/customization-groups/create", expect=400, body={"type": "slot_fill"}),
            req("Create: max below min (422)", "POST", "/api/customization-groups/create", expect=[400, 422],
                body={"name": "Bad", "min_quantity_per_choice": 3, "max_quantity_per_choice": 1}),
            req("Create: unknown field (400)", "POST", "/api/customization-groups/create", expect=400, body={**group, "oops": 1}),
        ),
        folder(
            "2. Read",
            req("Get by id", "GET", "/api/customization-groups/id/{{group_id}}", expect=200, etag=True),
            req("List", "GET", "/api/customization-groups/list", expect=200, query={"limit": 5}),
            req("List: search", "GET", "/api/customization-groups/list", expect=200, query={"q": "Postman"}),
            req("Get: not found (404)", "GET", "/api/customization-groups/id/custgroups_missing", expect=404),
        ),
        folder(
            "3. Update",
            req("Rename and add a choice (choices merge by choice_id)", "PUT", "/api/customization-groups/update/{{group_id}}", expect=200,
                body={"description": "Updated by Postman", "choices": [{"name": "Pistachio"}]}, headers={"If-Match": "{{etag}}"}),
            req("Update: unknown field (400)", "PUT", "/api/customization-groups/update/{{group_id}}", expect=400, body={"oops": 1}),
            req("Update: not found (404)", "PUT", "/api/customization-groups/update/custgroups_missing", expect=404, body={"name": "x"}),
        ),
        folder(
            "4. Link to an item and an option",
            req("Create an item (saves item_id)", "POST", "/api/items/create", expect=201,
                body={"name": "Postman Box", "price": "20.00", "sku": "PML-{{$timestamp}}", "status": "active",
                      "options": [{"name": "Box of 6", "price": "20.00", "status": "active", "capacity": 6}]},
                save={"item_id": "data.item_id", "option_id": "data.options.0.option_id"}),
            req("Link the group to the item (offered with every option)", "PUT", "/api/items/{{item_id}}/customization-groups", expect=200,
                body={"group_ids": ["{{group_id}}"], "action": "add"}),
            req("Link the group to one option only", "PUT", "/api/items/{{item_id}}/options/{{option_id}}/customization-groups", expect=200,
                body={"group_ids": ["{{group_id}}"], "action": "set"}),
            req("The item lists the group (library: true)", "GET", "/api/items/id/{{item_id}}", expect=200),
            req("Link an unknown group (404/400/422)", "PUT", "/api/items/{{item_id}}/customization-groups", expect=[400, 404, 422],
                body={"group_ids": ["custgroups_missing"]}),
            req("Unlink the group from the item", "PUT", "/api/items/{{item_id}}/customization-groups", expect=200,
                body={"group_ids": ["{{group_id}}"], "action": "remove"}),
        ),
        folder(
            "4b. Offered by a category",
            req("Create a category (saves category_id)", "POST", "/api/categories/create", expect=201, body={"name": "Postman Group Cat {{$timestamp}}"},
                save={"category_id": "data.category_id"}),
            req("Put the item in it", "PUT", "/api/items/update/category", expect=200,
                body={"item_ids": ["{{item_id}}"], "category_ids": ["{{category_id}}"], "action": "add"}),
            req("Offer the group on the whole category", "PUT", "/api/categories/{{category_id}}/customization-groups", expect=200,
                body={"group_ids": ["{{group_id}}"], "action": "add"}),
            req("The item now shows it (from_category: true)", "GET", "/api/items/id/{{item_id}}", expect=200),
            req("Opt the item out", "PUT", "/api/items/{{item_id}}/excluded-customization-groups", expect=200,
                body={"group_ids": ["{{group_id}}"], "action": "add"}),
            req("Opt back in", "PUT", "/api/items/{{item_id}}/excluded-customization-groups", expect=200,
                body={"group_ids": ["{{group_id}}"], "action": "remove"}),
            req("Category link: unknown group (404)", "PUT", "/api/categories/{{category_id}}/customization-groups", expect=404,
                body={"group_ids": ["custgroups_missing"]}),
        ),
        folder(
            "5. Usage and copy",
            req("Which items use the group", "GET", "/api/customization-groups/usage/{{group_id}}", expect=200),
            req("Duplicate (a private copy; saves copy_id)", "POST", "/api/customization-groups/duplicate/{{group_id}}", expect=201,
                save={"copy_id": "data.customization_group_id"}),
            req("Duplicate: not found (404)", "POST", "/api/customization-groups/duplicate/custgroups_missing", expect=404),
        ),
        folder(
            "6. Delete (soft: status inactive)",
            req("Delete the copy", "DELETE", "/api/customization-groups/delete/{{copy_id}}", expect=200),
            req("Delete the group", "DELETE", "/api/customization-groups/delete/{{group_id}}", expect=200),
            req("Still readable", "GET", "/api/customization-groups/id/{{group_id}}", expect=200),
        ),
        folder(
            "7. Not across tenants",
            req("The other tenant's key (404)", "GET", "/api/customization-groups/id/{{group_id}}", key="other_admin_key", expect=404),
            req("Storefront key (403)", "GET", "/api/customization-groups/list", key="ecom_key", expect=403),
        ),
    )
