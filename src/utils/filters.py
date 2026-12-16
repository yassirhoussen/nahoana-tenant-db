import statistics
from datetime import datetime, timedelta, date

from src.utils.tenant_time import tenant_now, to_tenant_local

def _median(values):
    """The median, or 0 for an empty half (a single value has no lower or upper half)."""
    return statistics.median(values) if values else 0


def filter_and_stats(
    entries,
    date_attr="created_at",
    value_func=lambda x: 1,
    filter_type=None,
    filter_value=None,
    year=None,
    start=None,
    end=None
):
    """
    entries: list of objects
    date_attr: attribute name for datetime
    value_func: function to extract numeric value from entry (e.g., lambda o: o.total)
    filter_type: one of ['month', 'last_30_days', 'day', 'hour', 'weekday_last_week', 'trimester', 'semester', 'month_range', 'season', 'range']
    filter_value: value for the filter (e.g., month number, day, hour, etc.)
    year: year for season/trimester/semester filters
    start, end: for range filter (datetime.date)
    """
    now = tenant_now()          # the tenant's clock: its "today" and its days
    today = now.date()
    filtered = []

    for entry in entries:
        dt = getattr(entry, date_attr, None)
        if not dt:
            continue
        if isinstance(dt, str):
            dt = datetime.fromisoformat(dt)
        dt = to_tenant_local(dt)
        d = dt.date()
        # --- Filters ---
        if filter_type == "month":
            if d.month != filter_value or (year and d.year != year):
                continue
        elif filter_type == "last_30_days":
            if d < today - timedelta(days=30):
                continue
        elif filter_type == "day":
            if d != filter_value:
                continue
        elif filter_type == "hour":
            if dt.hour != filter_value:
                continue
        elif filter_type == "weekday_last_week":
            last_monday = today - timedelta(days=today.weekday() + 7)
            last_sunday = last_monday + timedelta(days=6)
            if not (last_monday <= d <= last_sunday and dt.weekday() == filter_value):
                continue
        elif filter_type == "trimester":
            # 1: Jan-Mar, 2: Apr-Jun, 3: Jul-Sep, 4: Oct-Dec
            if not year or d.year != year:
                continue
            if filter_value == 1 and d.month not in [1,2,3]:
                continue
            if filter_value == 2 and d.month not in [4,5,6]:
                continue
            if filter_value == 3 and d.month not in [7,8,9]:
                continue
            if filter_value == 4 and d.month not in [10,11,12]:
                continue
        elif filter_type == "semester":
            # 1: Jan-Jun, 2: Jul-Dec
            if not year or d.year != year:
                continue
            if filter_value == 1 and d.month not in range(1,7):
                continue
            if filter_value == 2 and d.month not in range(7,13):
                continue
        elif filter_type == "month_range":
            # filter_value: (start_month, end_month)
            if not year or d.year != year:
                continue
            if not (filter_value[0] <= d.month <= filter_value[1]):
                continue
        elif filter_type == "season":
            # filter_value: 'winter', 'spring', 'summer', 'fall'
            if not year or d.year != year:
                continue
            if filter_value == "winter" and d.month in [12,1,2]:
                pass
            elif filter_value == "spring" and d.month in [3,4,5]:
                pass
            elif filter_value == "summer" and d.month in [6,7,8]:
                pass
            elif filter_value == "fall" and d.month in [9,10,11]:
                pass
            else:
                continue
        elif filter_type == "range":
            # start, end are datetime.date
            if not (start and end):
                continue
            if not (start <= d <= end):
                continue
        # else: no filter, include all
        filtered.append(value_func(entry))

    # --- Statistics ---
    result = {}
    if filtered:
        filtered_sorted = sorted(filtered)
        result["total_count"] = len(filtered)
        result["average"] = statistics.mean(filtered)
        result["median"] = statistics.median(filtered)
        result["quartiles"] = {
            "Q1": _median(filtered_sorted[:len(filtered)//2]),
            "Q2": statistics.median(filtered),
            "Q3": _median(filtered_sorted[(len(filtered)+1)//2:])
        }
    else:
        result = {"total_count": 0, "average": 0, "median": 0, "quartiles": {"Q1": 0, "Q2": 0, "Q3": 0}}
    return result