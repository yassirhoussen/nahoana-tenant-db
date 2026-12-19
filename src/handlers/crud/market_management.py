"""
Markets: the third handler on BaseHandler (docs/new/MARKET_BASE_HANDLER.md).

list, get, create and update (and the schemas) come from BaseHandler and the Market model; the date and geocoding rules
live in src/business_logic/catalog/market_logic.py. What is specific to markets: typed nested fields (location, extra dates,
messages), geocoding on create and when an address changes, `/active` and `/available-dates/<id>`.
Mounted at /api/markets (and /api/v1/markets) from src/config/route_manifest.json.

URLs and roles are those of the handler this replaces. What changes for a caller:
  - a body field the API doesn't know, a bad date, a weekday outside 0-6 or a malformed location / extra date /
    message is refused (400 VALIDATION_FAILED, per-field `errors[]`), where it used to be stored unchecked or fail with 500;
  - `status` is `Active` or `Inactive` (any letter case is accepted and stored in that form); `market_type` one of
    seasonal, permanent, pop-up;
  - `end_date` is not before `start_date`; `cutoff_day` and `cutoff_hour` go together;
  - update also accepts `messages` (it silently ignored them); other unknown fields are refused, not ignored;
  - `POST /create` still accepts one object or an array (an array is all-or-nothing and answers a list);
  - records no longer carry `tenant_id`; list takes `?sort=` / `?order=` and refuses unknown query parameters (`400`).
There is no delete route (markets are switched off with `status = "Inactive"`), as before.
"""
from src.dao.catalog.market_dao import MarketDAO
from src.exceptions import NotFound, ValidationFailed
from src.core.base_handler import BaseHandler, endpoint
from src.models.constants import MarketStatus, MarketType, UserRole
from src.models.catalog.market import Market
from src.core.api.lookup import Lookup
from src.core.api.request_schema import parse_body
from src.core.api.response import created, error_response, ok
from src.core.api.schema import Schema, Bool, Coordinate, Date, Enum, FieldError, Int, ListOf, Obj, Str
from src.business_logic.catalog.market_hours import MarketHours
from src.business_logic.catalog.market_logic import MarketLogic
from src.business_logic.tenant.features import Features

STATUS = Enum(MarketStatus, ignore_case=True)
MESSAGE_TYPES = ("info", "warning", "alert")

LOCATION = Obj(
    required=True,
    address_id=Str(max_length=64, nullable=True),
    civic_number=Str(max_length=30, nullable=True),
    street_name=Str(max_length=120, nullable=True),
    town=Str(max_length=120, nullable=True),
    province=Str(max_length=120, nullable=True),
    postal_code=Str(max_length=20, nullable=True),
    country=Str(max_length=120, nullable=True),
    latitude=Coordinate(90, nullable=True),
    longitude=Coordinate(180, nullable=True),
    geocode_source=Str(max_length=20, nullable=True),
)
EXTRA_DATE = Obj(date=Date(required=True), label=Str(max_length=120, nullable=True), hours=Str(max_length=100, nullable=True))
MESSAGE = Obj(
    message_id=Str(max_length=64, nullable=True),
    title=Str(max_length=200, nullable=True),
    body=Str(max_length=2000, nullable=True),
    type=Enum(MESSAGE_TYPES, nullable=True),
    start_date=Date(nullable=True),
    end_date=Date(nullable=True),
    target_dates=ListOf(Date(), max_items=366, nullable=True),
    is_active=Bool(nullable=True),
    created_at=Str(max_length=40, nullable=True),
    updated_at=Str(max_length=40, nullable=True),
)


DAY_HOURS = Obj(day=Int(min=0, max=6, required=True), closed=Bool(), open=Str(max_length=5, nullable=True), close=Str(max_length=5, nullable=True))


class HoursBody(Schema):
    weekly_hours = ListOf(DAY_HOURS, max_items=7, required=True)


class MarketHandler(BaseHandler):
    blueprint_name = "market_management"
    model = Market
    dao = MarketDAO
    field_rules = {
        "name": Str(required=True, allow_blank=False, max_length=120),
        "status": STATUS,
        "market_type": Enum(MarketType),
        "start_date": Date(required=True),
        "end_date": Date(required=True),
        "operation_days": ListOf(Int(min=0, max=6), max_items=7, required=True),   # Python weekdays: Monday=0 ... Sunday=6
        "hours": Str(max_length=100, nullable=True),
        "cutoff_day": Int(min=0, max=6, coerce=True, nullable=True),
        "cutoff_hour": Int(min=0, max=23, coerce=True, nullable=True),
        "location": LOCATION,
        "extra_dates": ListOf(EXTRA_DATE, max_items=366),
        "excluded_dates": ListOf(Date(), max_items=366),
        "notes": ListOf(Str(max_length=1000), max_items=100),
        "messages": ListOf(MESSAGE, max_items=100),
    }
    searchable = ("name",)
    filters = ("status", "market_type")
    sortable = ("name", "start_date", "end_date", "status")
    default_sort = ("name",)
    exposes = ("list", "get", "create", "update")
    readonly = ("weekly_hours",)                # only through PUT /<id>/hours
    lookups = {"status": Lookup(values=STATUS.allowed)}
    ecom_verbs = ("list",)                  # the storefront key lists markets, as before
    label = "Market"
    resource = "markets"

    # ----- rules across fields -----------------------------------------------------------------------

    def build(self, data):
        market = super().build(data)
        self.check(market)
        return market

    def apply(self, record, data):
        super().apply(record, data)
        self.check(record)

    def check(self, market):
        if market.start_date and market.end_date and market.end_date < market.start_date:
            raise ValidationFailed("end_date must not be before start_date")
        if (market.cutoff_day is None) != (market.cutoff_hour is None):
            raise ValidationFailed("cutoff_day and cutoff_hour go together: send both or neither")

    # ----- opening hours per weekday ------------------------------------------------------------------

    @endpoint("/<market_id>/hours", methods=["GET"], ecom=True, role=UserRole.VIEWER, operation="markets.hours")
    @Features.require_feature("market_hours")
    async def hours(self, market_id):
        """The market's opening hours per weekday and whether it is open right now (tenant time zone)."""
        return await ok(MarketHours.view(self._market(market_id)), "Market hours retrieved")

    @endpoint("/<market_id>/hours", methods=["PUT", "POST"], role=UserRole.MANAGER, operation="markets.set_hours")
    @Features.require_feature("market_hours")
    async def set_hours(self, market_id):
        """Replace the market's weekly hours (`{weekly_hours: [{day, closed | open, close}]}`, `[]` clears them). Audited."""
        data = await parse_body(HoursBody)
        market = self._market(market_id)
        before = self.audit_snapshot(market)
        market.weekly_hours = MarketHours.parse(data["weekly_hours"])
        self.save_audited(market, "update", before)
        return await ok(MarketHours.view(market), "Market hours updated")

    def _market(self, market_id):
        market = self.dao.get({self.id_field: market_id})
        if not market:
            raise NotFound("Market not found")
        return market

    # ----- geocoding (async, so ahead of the sync build / apply hooks) --------------------------------

    async def create_record(self, data):
        if data.get("location") is not None:
            data = {**data, "location": await MarketLogic.resolve_location(data["location"])}
        return await super().create_record(data)

    async def update_record(self, record_id, data, expected=None):
        if data.get("location") is not None:
            current = self.dao.get({self.id_field: record_id})
            if current:
                old = current.location.to_dict() if current.location else {}
                data = {**data, "location": await MarketLogic.resolve_location(data["location"], old)}
        return await super().update_record(record_id, data, expected)

    async def _create_view(self):
        """One object, or an array (all-or-nothing: every entry is checked and built before any is saved)."""
        body = await self.read_body()
        if not isinstance(body, list):
            return await super()._create_view()
        if not body:
            return await error_response("No data provided", 400)
        if (problem := await self._too_many(body)) is not None:
            return problem
        problems, valid = [], []
        for index, entry in enumerate(body):
            parsed = self.create_schema.parse(entry)
            problems += [FieldError(f"[{index}].{e.field}".rstrip("."), e.code, e.message) for e in parsed.errors]
            valid.append(parsed.data)
        if problems:
            return await self._invalid(problems)
        records = []
        for data in valid:
            data["location"] = await MarketLogic.resolve_location(data["location"])
            records.append(self.build(data))
        for record in records:
            self.dao.save(record)
            self._tag(record)
        return await created(self._dump_all(records), "Market record(s) created successfully")

    # ----- reads that compute ------------------------------------------------------------------------

    @endpoint("/active", methods=["GET"], operation="markets.active")
    async def active(self):
        """Active markets with their pickup dates and live messages (not paginated)."""
        found = []
        for market in self.records():
            if str(market.status).lower() != str(MarketStatus.ACTIVE).lower():
                continue
            shown = self.response_schema.dump(market)
            shown["available_dates"] = MarketLogic.generate_available_dates(market)
            shown["messages"] = MarketLogic.active_messages(market)
            found.append(shown)
        return await ok(found, "Active markets retrieved successfully")

    @endpoint("/available-dates/<market_id>", methods=["GET"], operation="markets.available_dates")
    async def available_dates(self, market_id):
        market = self.dao.get({"market_id": market_id})
        if not market:
            return await self._not_found()
        if str(market.status).lower() != str(MarketStatus.ACTIVE).lower():
            return await ok([], "Market is not active")
        return await ok({
            "market_id": market.market_id,
            "name": market.name,
            "location": market.location.to_dict() if market.location else {},
            "dates": MarketLogic.generate_available_dates(market),
        }, "Available market dates retrieved successfully")


market_management = MarketHandler()
