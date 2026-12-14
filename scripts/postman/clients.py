"""Postman collection for /api/clients (docs/new/CLIENT_INVOICE_PAYMENT_HANDLERS.md)."""
from scripts.postman.builder import DATE_VARS, collection, common_folders, folder, req

ADDRESS = {"civic_number": "152", "street_name": "Arlington Cres", "town": "Saint John", "province": "NB", "postal_code": "E2K 0G2", "country": "Canada"}
SEED = [
    {"first_name": "Alice", "last_name": "Alpha", "email": "alice.alpha@example.test", "phone_number": "5065550101", "client_type": "individual", "billing_address": ADDRESS},
    {"first_name": "Bruno", "last_name": "Bravo", "email": "bruno.bravo@example.test", "phone_number": "5065550102", "client_type": "business", "billing_address": ADDRESS},
]


def build():
    c = common_folders()
    return collection(
        "nahoana-tenant-db: clients (BaseHandler)",
        "Run top to bottom against the alpha tenant (docs/HOWTO/HOWTO_POSTMAN.md). Folder 1 creates example clients "
        "(a client is not unique on email or phone: re-running adds more, which is what the merge folder is for) and "
        "saves client_id / dup_id / other_id for the later folders. Folder 5 merges the duplicate into the first client.",
        {"client_id": "", "dup_id": "", "other_id": "", "etag": "", "cursor": "", "access_token": "", "run": "", "today": "",
         "start_dt": "", "end_dt": "", "past_start_dt": "", "past_end_dt": "", "in_6_months": "", "in_10_days": ""},
        c["health"],
        folder(
            "1. Seed alpha: example clients",
            req("Create Alice (201; saves client_id + ETag)", "POST", "/api/clients/create", expect=201, etag=True,
                save={"client_id": "data.client_id"}, body={**SEED[0], "email": "alice.{{$timestamp}}@example.test"},
                desc="Required: first_name, last_name, email, phone_number, billing_address (civic_number, street_name, town, province, postal_code). A creation note is added for you."),
            req("Create a duplicate of Alice (same phone; saves dup_id)", "POST", "/api/clients/create", expect=201, save={"dup_id": "data.client_id"},
                body={**SEED[0], "first_name": "Alice", "last_name": "A.", "email": "alice.dup.{{$timestamp}}@example.test"},
                desc="Duplicates are allowed: they show up as duplicate_hint and are reconciled by the merge in folder 5."),
            req("Create Bruno (201; saves other_id)", "POST", "/api/clients/create", expect=201, save={"other_id": "data.client_id"},
                body={**SEED[1], "email": "bruno.{{$timestamp}}@example.test", "phone_number": "5065550199"}),
            req("Create: missing fields (400 VALIDATION_FAILED)", "POST", "/api/clients/create", expect=400, body={"first_name": "x"}),
            req("Create: bad email (400)", "POST", "/api/clients/create", expect=400, body={**SEED[0], "email": "not-an-email"}),
            req("Create: unknown field (400)", "POST", "/api/clients/create", expect=400, body={**SEED[0], "oops": 1}),
            req("Create with a first note (201)", "POST", "/api/clients/create", expect=201, body={**SEED[0], "email": "n{{$timestamp}}@example.test", "notes": "Met at the market"},
                desc="notes is accepted on create only (a string or a list); afterwards use add-note."),
        ),
        folder(
            "2. Read (GET /<field>/<value> and its aliases)",
            req("Get by id (ETag, credit_balance, duplicate_hint)", "GET", "/api/clients/id/{{client_id}}", expect=200, etag=True),
            req("Find by phone (several: duplicates)", "GET", "/api/clients/phone_number/5065550101", expect=200),
            req("Find by status", "GET", "/api/clients/status/active", expect=200),
            req("Find by status: invalid (400)", "GET", "/api/clients/status/banana", expect=400),
            req("List", "GET", "/api/clients/list", expect=200),
            req("List: search, filter, sort, page", "GET", "/api/clients/list", expect=200,
                query={"q": "alpha", "status": "active", "client_type": "individual", "sort": "last_name", "order": "desc", "limit": 1},
                save={"cursor": "pagination.next_cursor"}),
            req("List: next page (uses the saved cursor)", "GET", "/api/clients/list", expect=200, query={"limit": 1, "cursor": "{{cursor}}"}),
            req("List: unknown filter (400)", "GET", "/api/clients/list", expect=400, query={"nope": 1}),
            req("Get: not found (404)", "GET", "/api/clients/id/clients_missing", expect=404),
            req("Legacy get/by (deprecated)", "GET", "/api/clients/get/by/id/{{client_id}}", expect=200,
                desc="Answers Deprecation and Link headers. Use /id/<id>, /email/<v>, /phone_number/<v>."),
            req("Legacy get/by: bad action (400)", "GET", "/api/clients/get/by/shoe/1", expect=400),
        ),
        folder(
            "3. Update (PUT / POST twins, If-Match) and notes",
            req("Update (PUT)", "PUT", "/api/clients/update/{{client_id}}", expect=200, etag=True, body={"first_name": "Alicia", "client_type": "individual"}),
            req("Update (POST twin)", "POST", "/api/clients/update/{{client_id}}", expect=200, etag=True, body={"last_name": "Alpha"}),
            req("Update with If-Match = current ETag (200)", "PUT", "/api/clients/update/{{client_id}}", headers={"If-Match": "{{etag}}"}, expect=200, etag=True, body={"first_name": "Alice"}),
            req("Update with a stale If-Match (412)", "PUT", "/api/clients/update/{{client_id}}", headers={"If-Match": "2000-01-01T00:00:00"}, expect=412, body={"first_name": "never"}),
            req("Update: notes are not writable (400)", "PUT", "/api/clients/update/{{client_id}}", expect=400, body={"notes": "overwrite"}),
            req("Update: status invalid (400)", "PUT", "/api/clients/update/{{client_id}}", expect=400, body={"status": "merged"}),
            req("Update: not found (404)", "PUT", "/api/clients/update/clients_missing", expect=404, body={"first_name": "x"}),
            req("Add a note (PUT)", "PUT", "/api/clients/{{client_id}}/add-note", expect=200, body={"note": "Prefers email contact"}),
            req("Add a note (POST twin, legacy body shape)", "POST", "/api/clients/{{client_id}}/add-note", expect=200, body={"notes": {"note": "Allergic to nuts"}}),
            req("Add a note: empty (400)", "PUT", "/api/clients/{{client_id}}/add-note", expect=400, body={}),
            req("Add a note: unknown client (404)", "PUT", "/api/clients/clients_missing/add-note", expect=404, body={"note": "x"}),
        ),
        folder(
            "4. Store credit (feature store_credit)",
            req("Issue credit (201, or 403 when the tenant has the feature off)", "POST", "/api/clients/{{client_id}}/credit", expect=[201, 403],
                body={"amount": "25.00", "reason": "Goodwill credit", "valid_until": "{{in_6_months}}T23:59:59"}),
            req("Credit: amount must be positive (400, or 403 when off)", "POST", "/api/clients/{{client_id}}/credit", expect=[400, 403], body={"amount": 0, "reason": "x"}),
        ),
        folder(
            "5. Merge duplicates",
            req("Merge preview", "GET", "/api/clients/{{client_id}}/merge-preview", expect=200, query={"secondary_id": "{{dup_id}}"},
                desc="Counts of orders / invoices that would move and safe_to_merge (the two share an email or phone)."),
            req("Merge preview: no secondary (400)", "GET", "/api/clients/{{client_id}}/merge-preview", expect=400),
            req("Merge: confirm missing (400)", "POST", "/api/clients/{{client_id}}/merge", expect=400, body={"secondary_ids": ["{{dup_id}}"]}),
            req("Merge: not the same person (400, nothing written)", "POST", "/api/clients/{{client_id}}/merge", expect=400, body={"secondary_ids": ["{{other_id}}"], "confirm": True}),
            req("Merge: primary_id must be the URL's client (400)", "POST", "/api/clients/{{client_id}}/merge", expect=400, body={"primary_id": "{{other_id}}", "secondary_ids": ["{{dup_id}}"], "confirm": True}),
            req("Merge the duplicate into Alice (200)", "POST", "/api/clients/{{client_id}}/merge", expect=200, body={"secondary_ids": ["{{dup_id}}"], "confirm": True}),
            req("The duplicate is hidden from the list now", "GET", "/api/clients/list", expect=200, query={"q": "A."}),
            req("...and is there with include_merged", "GET", "/api/clients/list", expect=200, query={"include_merged": "true"}),
            req("...or by status=merged", "GET", "/api/clients/list", expect=200, query={"status": "merged"}),
            req("The merged record names its primary (merged_into)", "GET", "/api/clients/id/{{dup_id}}", expect=200),
        ),
        folder(
            "6. Storefront key: refused",
            req("List with the storefront key (403)", "GET", "/api/clients/list", key="ecom_key", expect=403),
            req("Create with the storefront key (403)", "POST", "/api/clients/create", key="ecom_key", expect=403, body={"first_name": "x"}),
        ),
        folder(
            "7. Staff session",
            c["login"],
            req("List with a staff session (VIEWER and up)", "GET", "/api/clients/list", key="console_key", bearer=True, expect=200),
        ),
        folder(
            "8. Tenant isolation (the OTHER tenant's key)",
            req("Get alpha's client (404)", "GET", "/api/clients/id/{{client_id}}", key="other_admin_key", expect=404),
            req("Alpha's phone is not found in the other tenant (200, empty)", "GET", "/api/clients/phone_number/5065550101", key="other_admin_key", expect=200),
            req("Update alpha's client (404)", "PUT", "/api/clients/update/{{client_id}}", key="other_admin_key", expect=404, body={"first_name": "x"}),
        ),
        prerequest=DATE_VARS,
    )
