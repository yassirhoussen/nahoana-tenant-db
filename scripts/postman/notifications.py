"""Postman collection for /api/notifications (docs/new/PAY_LINK_NOTIFICATION_HANDLERS.md)."""
from scripts.postman.builder import collection, common_folders, folder, req


def build():
    c = common_folders()
    form = {"first_name": "Ines", "last_name": "Postman", "email": "ines.{{$timestamp}}@example.test",
            "message": "A cake for twelve, please.", "subject": "Custom cake"}
    return collection(
        "nahoana-tenant-db: notifications (inquiries)",
        "The storefront posts an inquiry; staff read the inbox and move its status. Email sending is best effort and "
        "never changes the answer. See docs/HOWTO/HOWTO_POSTMAN.md.",
        {"inquiry_id": ""},
        c["health"],
        folder(
            "1. Submit (storefront key)",
            req("Submit an inquiry (201)", "POST", "/api/notifications/inquiry", key="ecom_key", expect=201, body=form,
                save={"inquiry_id": "data.inquiry_id"}),
            req("Missing fields (400)", "POST", "/api/notifications/inquiry", key="ecom_key", expect=400, body={"first_name": "x"}),
            req("Unknown field (400)", "POST", "/api/notifications/inquiry", key="ecom_key", expect=400, body={**form, "oops": 1}),
        ),
        folder(
            "2. Inbox (tenant admin key)",
            req("List", "GET", "/api/notifications/inquiries/list", expect=200),
            req("List (alias)", "GET", "/api/notifications/inquiries", expect=200),
            req("List: status filter", "GET", "/api/notifications/inquiries/list", expect=200, query={"status": "received"}),
            req("List: unknown filter (400)", "GET", "/api/notifications/inquiries/list", expect=400, query={"nope": 1}),
            req("Get", "GET", "/api/notifications/inquiries/id/{{inquiry_id}}", expect=200),
            req("Get (alias)", "GET", "/api/notifications/inquiries/{{inquiry_id}}", expect=200),
            req("Get: not found (404)", "GET", "/api/notifications/inquiries/id/inquiries_missing", expect=404),
        ),
        folder(
            "3. Status",
            req("Mark read (PATCH)", "PATCH", "/api/notifications/inquiries/{{inquiry_id}}/status", expect=200, body={"status": "read"}),
            req("Mark actioned (PUT)", "PUT", "/api/notifications/inquiries/{{inquiry_id}}/status", expect=200, body={"status": "actioned"}),
            req("Unknown status (400)", "PATCH", "/api/notifications/inquiries/{{inquiry_id}}/status", expect=400, body={"status": "weird"}),
        ),
        folder(
            "4. Not across tenants",
            req("The other tenant's key (404)", "GET", "/api/notifications/inquiries/id/{{inquiry_id}}", key="other_admin_key", expect=404),
        ),
    )
