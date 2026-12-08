from quart import Blueprint, request
from collections import defaultdict
from datetime import datetime, date, time, timedelta
from decimal import Decimal

from src.utils.response import success_response, error_response
from src.utils.utils import parse_pagination_params, build_pagination
from src.utils.address_calc import geocode_address

from src.models.market import Market
from src.models.constants import MarketStatus

from src.dao.market_dao import MarketDAO
import logging
logger = logging.getLogger(__name__)

market_management = Blueprint("market_management", __name__)


################
# UTILITY METHOD
################
_ADDRESS_DIFF_FIELDS = ("civic_number", "street_name", "town", "postal_code", "province", "country")


def _address_changed(old_location, new_location):
    """Returns True if any address field that affects geocoding has changed."""
    if not old_location or not new_location:
        return True
    for field in _ADDRESS_DIFF_FIELDS:
        if str(old_location.get(field, "")).strip().lower() != str(new_location.get(field, "")).strip().lower():
            return True
    return False


async def _geocode_location(location: dict) -> dict:
    """
    Attempts to geocode the location dict in-place.
    Sets geocode_source to 'nominatim' on success, leaves coords empty on failure.
    Always returns the location dict.
    """
    if location.get("latitude") and location.get("longitude"):
        location.setdefault("geocode_source", "payload")
        return location
    try:
        lat, lon = await geocode_address(location)
        location["latitude"] = lat
        location["longitude"] = lon
        location["geocode_source"] = "nominatim"
    except Exception as geo_err:
        logger.error(f"Market geocoding failed (non-blocking): {geo_err}")
        location["geocode_source"] = ""
    return location


def parse_date(value):
    if not value:
        return None
    if isinstance(value, date):
        return value
    return datetime.fromisoformat(value).date()


def normalize_market_payload(data):
    return {
        "market_id": data.get("market_id"),
        "name": data.get("name"),
        "status": data.get("status", MarketStatus.ACTIVE),
        "start_date": data.get("start_date"),
        "end_date": data.get("end_date"),
        "operation_days": data.get("operation_days", []),
        "hours": data.get("hours"),
        "cutoff_day": data.get("cutoff_day"),
        "cutoff_hour": data.get("cutoff_hour"),
        "location": data.get("location", {}),
        "extra_dates": data.get("extra_dates", []),
        "excluded_dates": data.get("excluded_dates", []),
        "market_type": data.get("market_type"),
        "notes": data.get("notes", []),
        "messages": data.get("messages", []),
    }


def is_past_cutoff(target_date, cutoff_day, cutoff_hour):
    """
    cutoff_day uses Python weekday:
    Monday=0, Tuesday=1, Wednesday=2, Thursday=3, Friday=4, Saturday=5, Sunday=6
    """
    if cutoff_day is None or cutoff_hour is None:
        return False

    now = datetime.now()

    days_back = (target_date.weekday() - int(cutoff_day)) % 7
    cutoff_date = target_date - timedelta(days=days_back)

    cutoff_dt = datetime.combine(cutoff_date, time(hour=int(cutoff_hour), minute=0))

    return now > cutoff_dt


def generate_available_dates(market):
    start = parse_date(market.start_date)
    end = parse_date(market.end_date)

    if not start or not end:
        return []

    operation_days = set(int(day) for day in (market.operation_days or []))

    excluded = set()
    for entry in market.excluded_dates or []:
        if isinstance(entry, dict):
            excluded.add(entry.get("date"))
        else:
            excluded.add(entry)

    available = []

    current = start
    while current <= end:
        iso_date = current.isoformat()

        if (
            current.weekday() in operation_days
            and iso_date not in excluded
            and not is_past_cutoff(current, market.cutoff_day, market.cutoff_hour)
        ):
            available.append(
                {
                    "date": iso_date,
                    "label": market.name,
                    "hours": market.hours,
                    "type": "regular",
                }
            )

        current += timedelta(days=1)

    for extra in market.extra_dates or []:
        if isinstance(extra, dict):
            extra_date = extra.get("date")
            if not extra_date:
                continue

            target = parse_date(extra_date)

            if (
                start <= target <= end
                and extra_date not in excluded
                and not is_past_cutoff(target, market.cutoff_day, market.cutoff_hour)
            ):
                available.append(
                    {
                        "date": extra_date,
                        "label": extra.get("label", market.name),
                        "hours": extra.get("hours", market.hours),
                        "type": "extra",
                    }
                )

    available = sorted(
        {item["date"]: item for item in available}.values(), key=lambda x: x["date"]
    )
    return available


def get_active_market_messages(market):
    today = datetime.now().date()
    active = []

    for msg in market.messages or []:
        if not msg.get("is_active", True):
            continue

        start = parse_date(msg.get("start_date"))
        end = parse_date(msg.get("end_date"))

        if start and today < start:
            continue

        if end and today > end:
            continue

        active.append(msg.to_dict())

    return active


#################
# API METHOD
#################
@market_management.route("/list", methods=["GET"])
async def market_list():
    import base64 as _b64
    import json as _json
    try:
        limit, cursor = parse_pagination_params(request.args)
        q = (request.args.get("q") or "").strip().lower()
        status_filter = (request.args.get("status") or "").strip()

        if not q and not status_filter:
            markets, next_cursor = MarketDAO.list_page(limit=limit, cursor=cursor)
            return await success_response(
                "Markets retrieved successfully",
                [market.to_dict() for market in markets],
                200,
                pagination=build_pagination(limit, cursor, next_cursor),
            )

        all_markets = MarketDAO.scan()
        if status_filter:
            all_markets = [m for m in all_markets if (getattr(m, "status", "") or "") == status_filter]
        if q:
            all_markets = [m for m in all_markets if q in (getattr(m, "name", "") or "").lower()]

        start = 0
        if cursor:
            try:
                start = int(_json.loads(_b64.b64decode(cursor).decode()).get("offset", 0))
            except Exception:
                start = 0
        page = all_markets[start : start + limit]
        next_cursor = None
        if start + limit < len(all_markets):
            next_cursor = _b64.b64encode(_json.dumps({"offset": start + limit}).encode()).decode()

        return await success_response(
            "Markets retrieved successfully",
            [m.to_dict() for m in page],
            200,
            pagination=build_pagination(limit, cursor, next_cursor),
        )
    except Exception as e:
        return await error_response(f"Error retrieving markets: {str(e)}", 500)


@market_management.route("/active", methods=["GET"])
async def active_market():
    try:
        markets = MarketDAO.get_all()
        active_markets = []
        for market in markets or []:
            if str(market.status).lower() != str(MarketStatus.ACTIVE).lower():
                continue
            market_data = market.to_dict()
            market_data["available_dates"] = generate_available_dates(market)
            market_data["messages"] = get_active_market_messages(market)
            active_markets.append(market_data)

        return await success_response(
            "Active markets retrieved successfully", active_markets, 200
        )
    except Exception as e:
        return await error_response(f"Error retrieving active markets: {str(e)}", 500)


@market_management.route("/id/<market_id>", methods=["GET"])
async def market_by_id(market_id):
    try:
        market = MarketDAO.get({"market_id": market_id})

        if not market:
            return await error_response("Market not found", 404)

        return await success_response(
            "Market retrieved successfully", market.to_dict(), 200
        )
    except Exception as e:
        return await error_response(f"Error retrieving market: {str(e)}", 500)


@market_management.route("/create", methods=["POST"])
async def create():
    try:
        data = await request.get_json()
        if not data:
            return await error_response("Invalid JSON payload", 400)
        records = data if isinstance(data, list) else [data]
        created = []
        required_fields = [
            "name",
            "start_date",
            "end_date",
            "operation_days",
            "location",
        ]
        for record in records:
            missing = [
                field
                for field in required_fields
                if field not in record or record.get(field) in [None, ""]
            ]
            if missing:
                return await error_response(
                    f"Missing required fields: {', '.join(missing)}", 400
                )
            market_data = normalize_market_payload(record)
            if market_data.get("location"):
                market_data["location"] = await _geocode_location(market_data["location"])
            market = Market(**market_data)
            MarketDAO.save(market)
            created.append(market.to_dict())
        return await success_response(
            "Market record(s) created successfully",
            created if isinstance(data, list) else created[0],
            201,
        )
    except Exception as e:
        return await error_response(f"Error creating market: {str(e)}", 500)
    except Exception as e:
        return await error_response(f"Error creating market: {str(e)}", 500)


@market_management.route("/update/<market_id>", methods=["PUT"])
async def update(market_id):
    try:
        data = await request.get_json()

        if not data:
            return await error_response("Invalid JSON payload", 400)

        market = MarketDAO.get({"market_id": market_id})

        if not market:
            return await error_response("Market not found", 404)

        allowed_fields = [
            "name",
            "status",
            "start_date",
            "end_date",
            "operation_days",
            "hours",
            "cutoff_day",
            "cutoff_hour",
            "location",
            "extra_dates",
            "excluded_dates",
            "market_type",
            "notes",
        ]

        for field in allowed_fields:
            if field in data:
                if field == "location":
                    new_location = data.get("location") or {}
                    if _address_changed(market.location, new_location):
                        new_location = await _geocode_location(new_location)
                    else:
                        # Preserve existing coords — address unchanged
                        new_location.setdefault("latitude", (market.location or {}).get("latitude", ""))
                        new_location.setdefault("longitude", (market.location or {}).get("longitude", ""))
                        new_location.setdefault("geocode_source", (market.location or {}).get("geocode_source", ""))
                    market.location = new_location
                else:
                    setattr(market, field, data.get(field))

        market.updated_at = datetime.now()

        MarketDAO.save(market)

        return await success_response(
            "Market updated successfully", market.to_dict(), 200
        )

    except Exception as e:
        return await error_response(f"Error updating market: {str(e)}", 500)


@market_management.route("/available-dates/<market_id>", methods=["GET"])
async def get_available_date(market_id):
    try:
        market = MarketDAO.get({"market_id": market_id})

        if not market:
            return await error_response("Market not found", 404)

        if str(market.status).lower() != str(MarketStatus.ACTIVE).lower():
            return await success_response("Market is not active", [], 200)

        dates = generate_available_dates(market)

        return await success_response(
            "Available market dates retrieved successfully",
            {
                "market_id": market.market_id,
                "name": market.name,
                "location": market.location,
                "dates": dates,
            },
            200,
        )

    except Exception as e:
        return await error_response(f"Error generating available dates: {str(e)}", 500)
