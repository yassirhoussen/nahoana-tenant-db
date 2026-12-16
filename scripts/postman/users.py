"""Postman collection for staff user administration (/api/users; sign-in is in the auth collection)."""
from scripts.postman.builder import collection, common_folders, folder, req


def build():
    c = common_folders()
    user = {"username": "pm{{$timestamp}}", "email": "pm{{$timestamp}}@postman.example.test", "role": "VIEWER", "mfa": "none"}
    return collection(
        "nahoana-tenant-db: staff users",
        "Create, list, change and remove the tenant's staff users with the admin key. A new user gets a set-password link by email "
        "(no password in the request). Signing in is in the 'staff authentication' collection. See docs/HOWTO/HOWTO_STAFF_AUTHENTICATION.md.",
        {"user_id": ""},
        c["health"],
        folder(
            "1. Create",
            req("Create a user (saves user_id)", "POST", "/api/users/create", expect=201, body=user, save={"user_id": "data.user_id"}),
            req("Create: payload missing (400)", "POST", "/api/users/create", expect=400, body={}),
            req("Create: bad role (400)", "POST", "/api/users/create", expect=[400, 422], body={**user, "username": "pmbad{{$timestamp}}", "email": "pmbad{{$timestamp}}@postman.example.test", "role": "WIZARD"}),
        ),
        folder(
            "2. Read",
            req("Get by id", "GET", "/api/users/id/{{user_id}}", expect=200),
            req("List", "GET", "/api/users/list", expect=200, query={"limit": 5}),
            req("List: filter by role", "GET", "/api/users/list", expect=200, query={"role": "VIEWER"}),
            req("Get: not found (404)", "GET", "/api/users/id/users_missing", expect=404),
        ),
        folder(
            "3. Change",
            req("Update the name", "PUT", "/api/users/update/{{user_id}}", expect=200, body={"firstname": "Postman", "lastname": "User"}),
            req("Change the role", "PUT", "/api/users/{{user_id}}/role", expect=200, body={"role": "MANAGER"}),
            req("Change the MFA setting", "PUT", "/api/users/{{user_id}}/mfa", expect=200, body={"mfa": "none"}),
            req("Disable", "PUT", "/api/users/{{user_id}}/status", expect=200, body={"status": "inactive"}),
            req("Unlock (after failed sign-ins)", "POST", "/api/users/{{user_id}}/unlock", expect=200),
            req("End all the user's sessions", "POST", "/api/users/{{user_id}}/revoke-sessions", expect=200),
        ),
        folder(
            "4. Remove",
            req("Delete (soft)", "DELETE", "/api/users/{{user_id}}", expect=200),
            req("Delete: not found (404)", "DELETE", "/api/users/users_missing", expect=404),
        ),
        folder(
            "5. Not across tenants",
            req("The other tenant's key (404)", "GET", "/api/users/id/{{user_id}}", key="other_admin_key", expect=404),
        ),
    )
