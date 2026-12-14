"""
Find records by one field: `GET /<field>/<value>` on a BaseHandler.

A handler declares which fields can be looked up, and how:

    lookups = {"name": Lookup(index="NameIndex", unique=True), "tags": Lookup()}

`index` is the GSI that finds the field without scanning (a scalar attribute only; a DynamoDB index can't
look inside a list). `unique=True` means at most one record is expected, so the route answers one record
(404 when none); otherwise it answers a page of records. `aliases` adds URLs for the field beyond the standard
`/<field>/<value>` (a legacy path); `values` lists the only values it can take (an enum), so a typo is a 400.

How a value matches (`matches`):
  - a scalar field (str, number, bool): equal, compared as text;
  - a list/set field: the value is one element ("red"), or several separated by commas ("red,blue");
    the record matches when it holds every value given. `exact=true` asks for the same set instead of
    "at least these" (so "red,blue" doesn't match ["red","blue","green"]).
  - a missing field (None) never matches.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Lookup:
    index: str | None = None     # GSI name for a scalar field; None = no index (cached list, else a scan)
    unique: bool = False         # one record expected: answer a single record, not a page
    aliases: tuple = ()          # extra URLs for this field, each with a `<value>`, e.g. ("/list/status/<value>",)
    values: tuple | None = None  # the only values the field can have: any other is a 400, not an empty page


def _is_collection(value) -> bool:
    return isinstance(value, (list, tuple, set, frozenset))


def wanted_values(raw: str) -> set:
    """"red, blue" -> {"red", "blue"} (for a list field)."""
    return {part.strip() for part in str(raw).split(",") if part.strip()}


def matches(actual, wanted: str, exact: bool = False) -> bool:
    if actual is None:
        return False
    if _is_collection(actual):
        have = {str(item) for item in actual}
        want = wanted_values(wanted)
        if not want:
            return False
        return have == want if exact else want <= have
    if isinstance(actual, bool):
        return str(actual).lower() == str(wanted).strip().lower()
    return str(actual) == str(wanted)


def find_all(records, field: str, wanted: str, exact: bool = False) -> list:
    return [r for r in records if matches(getattr(r, field, None), wanted, exact)]
