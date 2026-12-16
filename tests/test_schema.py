"""
Schemas (src/core/api/schema.py) and list queries (src/core/api/list_query.py).

Offline, no database. Run directly:

    python3 tests/test_schema.py

Covers: every field type's accept / reject cases, required fields and defaults, unknown fields,
errors collected rather than first-failure, partial (patch) parsing, feature-tied fields (dropped or
refused), dump() showing only declared fields, and ListQuery's search, filter, sort (case-insensitive,
missing values last, descending, tie-breaks), paging cursors and unknown parameters.
"""
import base64
import json
import os
import sys
from decimal import Decimal
from types import SimpleNamespace

sys.path.insert(0, ".")
os.environ.update(ENVIRONMENT="production", AWS_REGION="ca-central-1", AWS_DEFAULT_REGION="ca-central-1", TABLE_PREFIX="nh_test_")

from src.exceptions import FieldValueError  # noqa: E402
from src.core.api import schema as schema_module  # noqa: E402
from src.core.api.list_query import ListQuery  # noqa: E402
from datetime import datetime  # noqa: E402

from src.core.api.schema import (Bool, Coordinate, Date, DateTime, Enum, FieldCode, Int, ListOf, Money, Obj, Raw, Schema, Str,  # noqa: E402
                              StrList)


def rejects(field, value, code):
    try:
        field.clean(value)
    except FieldValueError as e:
        assert e.code == code, (value, e.code, code)
        return
    raise AssertionError(f"{field.__class__.__name__} accepted {value!r}")


def check_field_types():
    s = Str(min_length=2, max_length=5, allow_blank=False)
    assert s.clean("  abc ") == "abc"
    rejects(s, 5, FieldCode.INVALID_TYPE)
    rejects(s, "   ", FieldCode.INVALID_VALUE)
    rejects(s, "a", FieldCode.TOO_SHORT)
    rejects(s, "abcdef", FieldCode.TOO_LONG)
    assert Str(strip=False).clean(" a ") == " a " and Str().clean("") == ""

    i = Int(min=0, max=10)
    assert i.clean(0) == 0 and i.clean(10) == 10
    for bad in (True, "3", 3.5, None):
        rejects(i, bad, FieldCode.INVALID_TYPE)
    rejects(i, -1, FieldCode.INVALID_VALUE)
    rejects(i, 11, FieldCode.INVALID_VALUE)

    b = Bool()
    assert b.clean(True) is True and b.clean(False) is False
    for bad in ("false", 0, 1, None):
        rejects(b, bad, FieldCode.INVALID_TYPE)        # the string "false" is truthy: never accepted

    m = Money(min=0, max="1000")
    assert m.clean("12.50") == Decimal("12.50") and m.clean(3) == Decimal("3") and m.clean(2.5) == Decimal("2.5")
    for bad in (True, None, [], "abc"):
        rejects(m, bad, FieldCode.INVALID_TYPE)
    rejects(m, "NaN", FieldCode.INVALID_VALUE)
    rejects(m, "Infinity", FieldCode.INVALID_VALUE)
    rejects(m, "-0.01", FieldCode.INVALID_VALUE)
    rejects(m, "1000.01", FieldCode.INVALID_VALUE)

    class Status:
        ACTIVE = "active"
        DELETED = "deleted"
        ALL = ["active", "deleted"]                    # not a string: not a value

    e = Enum(Status)
    assert e.allowed == ("active", "deleted") and e.clean("active") == "active"
    rejects(e, "other", FieldCode.INVALID_VALUE)
    rejects(e, 1, FieldCode.INVALID_TYPE)
    assert Enum(["x", "y"]).clean("y") == "y"
    assert Raw().clean({"any": [1, 2]}) == {"any": [1, 2]}
    print("PASS field types accept and reject what they should")


class In(Schema):
    name = Str(required=True, max_length=10)
    description = Str(default="")
    status = Enum(["active", "inactive"], default="active")
    sort_order = Int(min=0, feature="sort_order", when_disabled="ignore")


class Strict(Schema):
    code = Str(required=True)
    limit = Int(feature="customization", when_disabled="refuse")


class Patch(In):
    partial = True


def errors_of(result):
    return {(e.field, e.code) for e in result.errors}


def check_parse():
    schema_module.Schema._feature_on = staticmethod(lambda name: True)
    r = In.parse({"name": "Cakes", "sort_order": 3})
    assert r.ok and r.data == {"name": "Cakes", "description": "", "status": "active", "sort_order": 3}, r
    r = In.parse({})
    assert errors_of(r) == {("name", FieldCode.REQUIRED)}, "required fields are reported; defaults are not errors"
    r = In.parse({"name": "x" * 11, "status": "gone", "sort_order": -1, "extra": 1, "tenant_id": "b"})
    assert errors_of(r) == {("name", FieldCode.TOO_LONG), ("status", FieldCode.INVALID_VALUE),
                            ("sort_order", FieldCode.INVALID_VALUE), ("extra", FieldCode.UNKNOWN_FIELD),
                            ("tenant_id", FieldCode.UNKNOWN_FIELD)}, "every problem is collected, not just the first"
    for body in ([], "text", None, 5):
        r = In.parse(body)
        assert errors_of(r) == {("", FieldCode.INVALID_TYPE)}, body
    assert r.errors[0].to_dict() == {"field": "", "code": "INVALID_TYPE", "message": "the body must be a JSON object"}
    assert In.field_names() == ("name", "description", "status", "sort_order"), "declaration order"
    assert Patch.field_names() == In.field_names(), "a subclass inherits the fields"
    print("PASS parse: defaults, required, collected errors, unknown fields, non-object bodies")


def check_partial():
    r = Patch.parse({"description": "new"})
    assert r.ok and r.data == {"description": "new"}, "a patch: nothing required, no defaults added"
    assert errors_of(Patch.parse({"status": "bad"})) == {("status", FieldCode.INVALID_VALUE)}, "still validated"
    assert In.parse({"description": "new"}, partial=True).data == {"description": "new"}, "partial can be asked per call"
    assert not In.parse({"description": "new"}, partial=False).ok
    print("PASS partial parsing for patches")


def check_features():
    flags = {"sort_order": False, "customization": False}
    schema_module.Schema._feature_on = staticmethod(lambda name: flags[name])
    r = In.parse({"name": "A", "sort_order": 5})
    assert r.ok and "sort_order" not in r.data, "feature off + ignore: dropped, no error"
    r = Strict.parse({"code": "x", "limit": 5})
    assert errors_of(r) == {("limit", FieldCode.FEATURE_DISABLED)} and r.feature_refused, "feature off + refuse: an error"
    assert Strict.parse({"code": "x"}).ok, "not sending a gated field is fine"
    flags["sort_order"] = flags["customization"] = True
    assert In.parse({"name": "A", "sort_order": 5}).data["sort_order"] == 5
    assert Strict.parse({"code": "x", "limit": 5}).ok
    schema_module.Schema._feature_on = staticmethod(lambda name: True)
    print("PASS feature-tied fields are dropped or refused when the tenant has the feature off")


def check_dump():
    class Out(Schema):
        name = Str()
        status = Str()
        missing = Raw()

    class Model:
        secret = "hash"

        def to_dict(self):
            return {"name": "Cakes", "status": "active", "tenant_id": "a", "secret": "hash"}

    assert Out.dump(Model()) == {"name": "Cakes", "status": "active", "missing": None}
    print("PASS dump shows declared fields only (tenant_id and secrets stay inside)")


def rec(**kw):
    return SimpleNamespace(**kw)


def check_list_query():
    cakes = [rec(name="Cake", status="active", sort_order=2), rec(name="apple pie", status="inactive", sort_order=None),
             rec(name="Bread", status="active", sort_order=1), rec(name="berry tart", status="active", sort_order=None),
             rec(name="Cookie", status="inactive", sort_order=1)]
    q = ListQuery.parse({}, searchable=("name",), filters=("status",), sortable=("name", "sort_order"), default_sort=("sort_order", "name"))
    assert not q.errors
    page, nxt = q.apply(cakes)
    assert [r.name for r in page] == ["Bread", "Cookie", "Cake", "apple pie", "berry tart"], "sort_order, then name; None last, text case-insensitive"
    assert nxt is None

    q = ListQuery.parse({"q": "BER"}, searchable=("name",))
    assert [r.name for r in q.apply(cakes)[0]] == ["berry tart"], "search is case-insensitive"
    q = ListQuery.parse({"status": "active"}, filters=("status",))
    assert len(q.apply(cakes)[0]) == 3, "exact filter"
    q = ListQuery.parse({"sort": "name", "order": "desc"}, sortable=("name",), default_sort=("sort_order",))
    assert [r.name for r in q.apply(cakes)[0]] == ["Cookie", "Cake", "Bread", "berry tart", "apple pie"]
    q = ListQuery.parse({"sort": "sort_order", "order": "desc"}, sortable=("sort_order", "name"), default_sort=("name",))
    assert [r.name for r in q.apply(cakes)[0]] == ["Cake", "Bread", "Cookie", "apple pie", "berry tart"], "desc: highest first, missing still last, tie-break by name"

    q = ListQuery.parse({"limit": "2"}, default_sort=("name",))
    first, cursor = q.apply(cakes)
    assert [r.name for r in first] == ["apple pie", "berry tart"] and cursor
    assert json.loads(base64.b64decode(cursor)) == {"offset": 2}, "the same opaque offset cursor the old list endpoints return"
    second, cursor2 = ListQuery.parse({"limit": "2", "cursor": cursor}, default_sort=("name",)).apply(cakes)
    assert [r.name for r in second] == ["Bread", "Cake"] and cursor2
    third, last = ListQuery.parse({"limit": "2", "cursor": cursor2}, default_sort=("name",)).apply(cakes)
    assert [r.name for r in third] == ["Cookie"] and last is None
    assert [r.name for r in ListQuery.parse({"limit": "2", "cursor": "%%%"}, default_sort=("name",)).apply(cakes)[0]] == ["apple pie", "berry tart"], "a bad cursor starts over"

    bad = ListQuery.parse({"colour": "red", "sort": "price", "order": "sideways"}, filters=("status",), sortable=("name",))
    assert {(e.field, e.code) for e in bad.errors} == {("colour", FieldCode.UNKNOWN_FIELD), ("sort", FieldCode.INVALID_VALUE),
                                                      ("order", FieldCode.INVALID_VALUE)}
    print("PASS list queries: search, filter, sort (case, missing last, desc, tie-break), paging cursors, bad parameters")


def check_discount_and_market_fields():
    """DateTime, StrList, Date, Coordinate, ListOf, Obj, nullable and Enum(ignore_case)."""
    dt = DateTime()
    assert dt.clean("2026-06-01T09:30") == datetime(2026, 6, 1, 9, 30) and dt.clean("2026-06-01T09:30:15").second == 15
    assert dt.clean(datetime(2026, 1, 1)) == datetime(2026, 1, 1)
    for bad, code in (("2026-06-01", FieldCode.INVALID_VALUE), ("soon", FieldCode.INVALID_VALUE), ("2026-06-01T09:30Z", FieldCode.INVALID_VALUE),
                      ("2026-06-01T09:30+02:00", FieldCode.INVALID_VALUE), ("", FieldCode.INVALID_TYPE), (5, FieldCode.INVALID_TYPE)):
        rejects(dt, bad, code)
    sl = StrList(max_items=3, max_length=4)
    assert sl.clean([" a ", "b", "a"]) == ["a", "b"] and sl.clean([]) == []
    rejects(sl, "a", FieldCode.INVALID_TYPE)
    rejects(sl, ["a", ""], FieldCode.INVALID_TYPE)
    rejects(sl, ["a", 1], FieldCode.INVALID_TYPE)
    rejects(sl, ["toolong"], FieldCode.TOO_LONG)
    rejects(sl, ["a", "b", "c", "d"], FieldCode.TOO_LONG)

    d = Date()
    assert d.clean(" 2026-05-30 ") == "2026-05-30"
    for bad in ("May 30", "2026-13-01", "", 3):
        rejects(d, bad, FieldCode.INVALID_VALUE if isinstance(bad, str) and bad else FieldCode.INVALID_TYPE)
    c = Coordinate(90)
    assert c.clean("46.5") == Decimal("46.5") and c.clean(-90) == Decimal(-90) and c.clean("") is None and c.clean(None) is None
    rejects(c, 91, FieldCode.INVALID_VALUE)
    rejects(c, "north", FieldCode.INVALID_TYPE)
    rejects(c, True, FieldCode.INVALID_TYPE)

    lst = ListOf(Int(min=0, max=6), max_items=3)
    assert lst.clean([1, 2]) == [1, 2]
    rejects(lst, [1, 9], FieldCode.INVALID_VALUE)
    rejects(lst, "1", FieldCode.INVALID_TYPE)
    rejects(lst, [1, 2, 3, 4], FieldCode.TOO_LONG)
    try:
        lst.clean([1, 9, "x"])
    except FieldValueError as e:
        assert "[1]:" in str(e) and "[2]:" in str(e), "every bad entry is named"

    obj = Obj(town=Str(required=True), n=Int(default=7), note=Str(nullable=True))
    assert obj.clean({"town": "A"}) == {"town": "A", "n": 7} and obj.clean({"town": "A", "note": None})["note"] is None
    for bad in ({}, {"town": "A", "x": 1}, {"town": 5}, "A"):
        rejects(obj, bad, FieldCode.INVALID_VALUE if isinstance(bad, dict) else FieldCode.INVALID_TYPE)
    try:
        obj.clean({"x": 1, "town": 5})
    except FieldValueError as e:
        assert "x:" in str(e) and "town:" in str(e), "every problem is reported at once"
    assert Str(nullable=True).read(None) is None
    rejects_read = False
    try:
        Str().read(None)
    except FieldValueError:
        rejects_read = True
    assert rejects_read, "None is refused unless the field is nullable"

    class Body(Schema):
        place = Obj(required=True, town=Str(required=True))
        days = ListOf(Int(min=0, max=6), required=True)
        status = Enum(("Active", "Inactive"), ignore_case=True)
    ok = Body.parse({"place": {"town": "X"}, "days": [1], "status": "active"})
    assert ok.ok and ok.data == {"place": {"town": "X"}, "days": [1], "status": "Active"}, ok
    bad = Body.parse({"place": {"town": 1}, "days": [9], "status": "paused"})
    assert {e.field for e in bad.errors} == {"place", "days", "status"}, bad.errors
    print("PASS DateTime, StrList, Date, Coordinate, ListOf, Obj, nullable and Enum(ignore_case)")


if __name__ == "__main__":
    check_field_types()
    check_parse()
    check_partial()
    check_features()
    check_dump()
    check_list_query()
    check_discount_and_market_fields()
    print("\nAll schema checks passed.")
