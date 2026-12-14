"""Postman collection for /api/markets (docs/new/MARKET_BASE_HANDLER.md)."""
from scripts.postman.builder import DATE_VARS, collection, common_folders, folder, req


def location(civic, street, town, postal, lat, lon):
    # latitude/longitude given: used as-is (geocode_source "payload"), no geocoding call. Leave them out to have the address geocoded.
    return {"civic_number": civic, "street_name": street, "town": town, "province": "NB", "postal_code": postal,
            "country": "Canada", "latitude": lat, "longitude": lon}


BOYCE = {
    "name": "Boyce Farmers Market (alpha example)", "status": "Active", "market_type": "seasonal",
    "start_date": "{{today}}", "end_date": "{{in_6_months}}", "operation_days": [5], "hours": "7:30am - 1:00pm",
    "cutoff_day": 4, "cutoff_hour": 18,
    "location": location("665", "George St", "Fredericton", "E3B 1K4", 45.9636, -66.6431),
    "extra_dates": [{"date": "{{in_10_days}}", "label": "Extra Wednesday market", "hours": "9am - 2pm"}],
    "excluded_dates": [],
    "notes": ["Pickup at the Sweet Vanilla stand, west entrance"],
    "messages": [{"title": "Bring your order number", "body": "Show it at the stand.", "type": "info",
                  "start_date": "{{today}}", "end_date": "{{in_6_months}}", "is_active": True}],
}
MONCTON = {
    "name": "Moncton Downtown Pop-up (alpha example)", "status": "Active", "market_type": "pop-up",
    "start_date": "{{today}}", "end_date": "{{in_6_months}}", "operation_days": [2, 5], "hours": "10am - 4pm",
    "location": location("1", "Test St", "Moncton", "E1C 0A1", 46.0878, -64.7782),
}
CLOSED = {
    "name": "Winter market (alpha example)", "status": "Inactive", "market_type": "seasonal",
    "start_date": "{{today}}", "end_date": "{{in_6_months}}", "operation_days": [6],
    "location": location("20", "Main St", "Saint John", "E2L 1A1", 45.2733, -66.0633),
}


def build():
    c = common_folders()
    return collection(
        "nahoana-tenant-db: markets (BaseHandler)",
        "Run top to bottom against the alpha tenant (docs/HOWTO/HOWTO_POSTMAN.md). Folder 1 loads example markets "
        "(NOT idempotent: markets have no unique key, so running it twice makes duplicates; delete or ignore them) "
        "and saves market_id / ETag. Dates are computed from today by the collection's pre-request script. Markets have "
        "no delete route: switch one off with status Inactive.",
        {"market_id": "", "closed_market_id": "", "etag": "", "cursor": "", "access_token": "", "today": "", "in_6_months": "",
         "in_10_days": "", "start_dt": "", "end_dt": "", "past_start_dt": "", "past_end_dt": ""},
        c["health"],
        folder(
            "1. Seed alpha: example markets",
            req("Create several at once (array: all or nothing; saves market_id)", "POST", "/api/markets/create", expect=201,
                body=[BOYCE, MONCTON, CLOSED], save={"market_id": "data.0.market_id", "closed_market_id": "data.2.market_id"},
                desc="An array is validated entirely before anything is saved; one bad entry refuses the request and names it ([1].name)."),
            req("Create one (saves nothing: for the examples)", "POST", "/api/markets/create", expect=201,
                body={"name": "Postman market {{$timestamp}}", "start_date": "{{today}}", "end_date": "{{in_6_months}}", "operation_days": [5],
                      "location": location("5", "Elm St", "Dieppe", "E1A 1A1", 46.0984, -64.7131)},
                desc="Required: name, start_date, end_date, operation_days, location. status defaults to Active, market_type to seasonal. "
                     "Without latitude/longitude the address is geocoded on save (a geocoding failure never blocks the save)."),
            req("Create: missing everything (400, every problem listed)", "POST", "/api/markets/create", expect=400, body={"hours": "9-5"}),
            req("Create: end before start (400)", "POST", "/api/markets/create", expect=400,
                body={"name": "x", "start_date": "{{in_6_months}}", "end_date": "{{today}}", "operation_days": [5],
                      "location": location("1", "A St", "B", "E1E 1E1", 45.0, -66.0)}),
            req("Create: cutoff_day without cutoff_hour (400)", "POST", "/api/markets/create", expect=400,
                body={"name": "x", "start_date": "{{today}}", "end_date": "{{in_6_months}}", "operation_days": [5], "cutoff_day": 4,
                      "location": location("1", "A St", "B", "E1E 1E1", 45.0, -66.0)}),
            req("Create: weekday 9 / bad market_type (400)", "POST", "/api/markets/create", expect=400,
                body={"name": "x", "start_date": "{{today}}", "end_date": "{{in_6_months}}", "operation_days": [9], "market_type": "bazaar",
                      "location": location("1", "A St", "B", "E1E 1E1", 45.0, -66.0)}),
            req("Create: unknown field (400)", "POST", "/api/markets/create", expect=400, body={"name": "x", "oops": 1}),
        ),
        folder(
            "2. Read",
            req("Get by id (ETag in headers)", "GET", "/api/markets/id/{{market_id}}", expect=200, etag=True),
            req("Find by status", "GET", "/api/markets/status/Active", expect=200),
            req("Find by status: bad value (400)", "GET", "/api/markets/status/Banana", expect=400),
            req("List", "GET", "/api/markets/list", expect=200),
            req("List: search, filter, sort, page", "GET", "/api/markets/list", expect=200,
                query={"q": "market", "status": "Active", "market_type": "seasonal", "sort": "name", "order": "asc", "limit": 1},
                save={"cursor": "pagination.next_cursor"}),
            req("List: next page (saved cursor)", "GET", "/api/markets/list", expect=200, query={"limit": 1, "cursor": "{{cursor}}"}),
            req("Active markets with computed dates and live messages", "GET", "/api/markets/active", expect=200,
                desc="Not paginated. Each market carries available_dates (cutoff applied) and only today's active messages."),
            req("Available pickup dates of one market", "GET", "/api/markets/available-dates/{{market_id}}", expect=200),
            req("Available dates of an inactive market (200, empty)", "GET", "/api/markets/available-dates/{{closed_market_id}}", expect=200),
            req("Get: not found (404)", "GET", "/api/markets/id/markets_missing", expect=404),
        ),
        folder(
            "3. Update (PUT / POST twins, If-Match)",
            req("Update (PUT)", "PUT", "/api/markets/update/{{market_id}}", expect=200, etag=True, body={"hours": "7am - 1pm", "end_date": "{{in_6_months}}"}),
            req("Update (POST twin)", "POST", "/api/markets/update/{{market_id}}", expect=200, etag=True, body={"notes": ["Updated via POST"]}),
            req("Update messages (accepted now)", "PUT", "/api/markets/update/{{market_id}}", expect=200, etag=True,
                body={"messages": [{"title": "Closed Aug 1", "body": "No market that day.", "type": "warning", "start_date": "{{today}}",
                                    "end_date": "{{in_6_months}}", "is_active": True}]}),
            req("Update the address (geocoded only when an address field changed)", "PUT", "/api/markets/update/{{market_id}}", expect=200, etag=True,
                body={"location": location("665", "George St", "Fredericton", "E3B 1K4", 45.9636, -66.6431)}),
            req("Update with If-Match = current ETag (200)", "PUT", "/api/markets/update/{{market_id}}", headers={"If-Match": "{{etag}}"},
                expect=200, etag=True, body={"hours": "7:30am - 1:00pm"}),
            req("Update with a stale If-Match (412)", "PUT", "/api/markets/update/{{market_id}}", headers={"If-Match": "2000-01-01T00:00:00"},
                expect=412, body={"hours": "never saved"}),
            req("Update: end before start (400, nothing saved)", "PUT", "/api/markets/update/{{market_id}}", expect=400, body={"end_date": "2000-01-01"}),
            req("Switch off (status Inactive; any letter case)", "PUT", "/api/markets/update/{{closed_market_id}}", expect=200, body={"status": "inactive"}),
            req("Update: not found (404)", "PUT", "/api/markets/update/markets_missing", expect=404, body={"hours": "x"}),
            req("Delete: there is no delete route (404/405)", "DELETE", "/api/markets/delete/{{market_id}}", expect=[404, 405]),
        ),
        folder(
            "4. Storefront key (ecom): list only",
            req("List markets (200)", "GET", "/api/markets/list", key="ecom_key", expect=200),
            req("Active markets with the storefront key (403)", "GET", "/api/markets/active", key="ecom_key", expect=403),
            req("Create with the storefront key (403)", "POST", "/api/markets/create", key="ecom_key", expect=403, body={"name": "x"}),
        ),
        folder("5. Staff session", c["login"],
               req("List with a staff session", "GET", "/api/markets/list", key="console_key", bearer=True, expect=200)),
        folder(
            "6. Tenant isolation (the OTHER tenant's key)",
            req("Get alpha's market (404)", "GET", "/api/markets/id/{{market_id}}", key="other_admin_key", expect=404),
            req("Update alpha's market (404)", "PUT", "/api/markets/update/{{market_id}}", key="other_admin_key", expect=404, body={"hours": "x"}),
            req("Available dates of alpha's market (404)", "GET", "/api/markets/available-dates/{{market_id}}", key="other_admin_key", expect=404),
        ),
        prerequest=DATE_VARS,
    )
