"""
Search, filter, sort and offset-cursor paging for list endpoints.

One implementation of what every `/list` handler used to repeat: `?q=` over some fields, `?<field>=`
exact filters, `?sort=<field>&order=asc|desc`, and `?limit=&cursor=` paging. The page cursor is the
same opaque base64 offset the existing list endpoints return, so callers see no difference.

    query = ListQuery.parse(request.args, searchable=("name",), filters=("status",),
                            sortable=("name", "sort_order"), default_sort=("sort_order", "name"))
    if query.errors: ...                                  # unknown parameter, bad order, unsortable field
    page, next_cursor = query.apply(records)

Sorting is stable and puts records with no value for a field last, ascending or descending. Text
compares case-insensitively.
"""
import base64
import json
from dataclasses import dataclass, field

from src.core.api.schema import FieldCode, FieldError
from src.utils.utils import parse_pagination_params

PAGING_PARAMS = ("limit", "cursor")
SORT_PARAMS = ("sort", "order")


@dataclass
class ListQuery:
    limit: int
    cursor: str | None
    q: str = ""
    filters: dict = field(default_factory=dict)          # field -> required value
    sort: tuple = ()                                      # ((field, descending), ...) most significant first
    searchable: tuple = ()
    errors: list = field(default_factory=list)

    @classmethod
    def parse(cls, args, *, searchable=(), filters=(), sortable=(), default_sort=(), extra=()) -> "ListQuery":
        limit, cursor = parse_pagination_params(args)
        query = cls(limit, cursor, searchable=tuple(searchable))
        allowed = {"q", *PAGING_PARAMS, *SORT_PARAMS, *filters, *extra}   # `extra`: switches a handler reads itself (?include_merged)
        for name in args:
            if name not in allowed:
                query.errors.append(FieldError(name, FieldCode.UNKNOWN_FIELD, "is not a filter of this list"))
        query.q = (args.get("q") or "").strip().lower()
        for name in filters:
            value = (args.get(name) or "").strip()
            if value:
                query.filters[name] = value

        sort_field = (args.get("sort") or "").strip()
        order = (args.get("order") or "asc").strip().lower()
        if order not in ("asc", "desc"):
            query.errors.append(FieldError("order", FieldCode.INVALID_VALUE, "must be asc or desc"))
        if sort_field:
            if sort_field not in sortable:
                query.errors.append(FieldError("sort", FieldCode.INVALID_VALUE, f"must be one of: {', '.join(sortable)}"))
            else:
                # the requested field first, then the default order as tie-breaks
                query.sort = ((sort_field, order == "desc"),) + tuple((f, False) for f in default_sort if f != sort_field)
        else:
            query.sort = tuple((f, False) for f in default_sort)
        return query

    # ----- applying it -----------------------------------------------------------------------

    def apply(self, records) -> tuple:
        """(the requested page of `records`, the next cursor or None)."""
        selected = [r for r in records if self._matches(r)]
        for name, descending in reversed(self.sort):      # stable passes, least significant field first
            selected = self._sorted(selected, name, descending)
        start = self._offset()
        page = selected[start:start + self.limit]
        next_cursor = None
        if start + self.limit < len(selected):
            next_cursor = base64.b64encode(json.dumps({"offset": start + self.limit}).encode()).decode()
        return page, next_cursor

    def _matches(self, record) -> bool:
        for name, wanted in self.filters.items():
            if str(getattr(record, name, "") or "") != wanted:
                return False
        if self.q:
            return any(self.q in str(getattr(record, name, "") or "").lower() for name in self.searchable)
        return True

    @staticmethod
    def _sorted(records, name, descending):
        present = [r for r in records if getattr(r, name, None) is not None]
        missing = [r for r in records if getattr(r, name, None) is None]

        def key(record):
            value = getattr(record, name)
            return value.lower() if isinstance(value, str) else value

        return sorted(present, key=key, reverse=descending) + missing

    def _offset(self) -> int:
        if not self.cursor:
            return 0
        try:
            return max(0, int(json.loads(base64.b64decode(self.cursor).decode()).get("offset", 0)))
        except Exception:  # noqa: BLE001 - a malformed cursor starts from the first page, as the old handlers did
            return 0
