"""
Request and response schemas: small typed classes that say which fields a route accepts or returns.

    class CategoryIn(Schema):
        name = Str(required=True, max_length=120)
        description = Str(default="")
        status = Enum(CategoryStatus, default=CategoryStatus.ACTIVE)
        sort_order = Int(min=0, feature="sort_order", when_disabled="ignore")

    class CategoryPatch(CategoryIn):
        partial = True                      # every field optional, no defaults applied

    parsed = CategoryIn.parse(body)         # -> ParseResult(data, errors)
    CategoryOut.dump(category)              # only the declared fields leave the API

Request side: unknown fields are errors, type and range errors are collected (not first-failure), and
a field can be tied to a tenant feature (`feature=`): with the feature off it is dropped
(`when_disabled="ignore"`) or refused (`"refuse"`).
Response side: a model leaves the API only through `dump()`, so a field nobody declared (a hash,
an OTP, tenant_id) can't leak by being on the model.

Hand-written on purpose: no new dependency, in the repo's typed-class style.
"""
from dataclasses import dataclass, field as dataclass_field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from src.exceptions import FieldValueError
from src.core.model_helpers.validators import is_valid_email, is_valid_phone_number
from src.business_logic.tenant.features import Features


class FieldCode:
    REQUIRED = "REQUIRED"
    INVALID_TYPE = "INVALID_TYPE"
    INVALID_VALUE = "INVALID_VALUE"
    TOO_LONG = "TOO_LONG"
    TOO_SHORT = "TOO_SHORT"
    UNKNOWN_FIELD = "UNKNOWN_FIELD"
    FEATURE_DISABLED = "FEATURE_DISABLED"


@dataclass(frozen=True)
class FieldError:
    field: str
    code: str
    message: str

    def to_dict(self):
        return {"field": self.field, "code": self.code, "message": self.message}


@dataclass
class ParseResult:
    data: dict = dataclass_field(default_factory=dict)
    errors: list = dataclass_field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def feature_refused(self) -> bool:
        return any(e.code == FieldCode.FEATURE_DISABLED for e in self.errors)


# ----------------------------------------------------------------------------------------- fields

class Field:
    """Base for one field. `clean(value)` returns the cleaned value or raises FieldValueError."""

    def __init__(self, *, required=False, default=None, feature=None, when_disabled="ignore", nullable=False):
        assert when_disabled in ("ignore", "refuse"), when_disabled
        self.required = required
        self.nullable = nullable            # JSON null is accepted (and kept as None): a console echoing a record back
        self.default = default
        self.feature = feature              # tenant feature (src/utils/features.FEATURES) this field belongs to
        self.when_disabled = when_disabled

    def clean(self, value):
        return value

    def read(self, value):
        """`clean`, except that None passes through for a nullable field. Schemas and nested fields call this."""
        return None if value is None and self.nullable else self.clean(value)


class Str(Field):
    def __init__(self, *, min_length=None, max_length=None, allow_blank=True, strip=True, **kw):
        super().__init__(**kw)
        self.min_length, self.max_length, self.allow_blank, self.strip = min_length, max_length, allow_blank, strip

    def clean(self, value):
        if not isinstance(value, str):
            raise FieldValueError(FieldCode.INVALID_TYPE, "must be a string")
        value = value.strip() if self.strip else value
        if not value and not self.allow_blank:
            raise FieldValueError(FieldCode.INVALID_VALUE, "must not be blank")
        if self.min_length is not None and len(value) < self.min_length:
            raise FieldValueError(FieldCode.TOO_SHORT, f"must be at least {self.min_length} characters")
        if self.max_length is not None and len(value) > self.max_length:
            raise FieldValueError(FieldCode.TOO_LONG, f"must be at most {self.max_length} characters")
        return value


class Int(Field):
    """A whole number. `coerce=True` also accepts a string of digits ("3"), for callers that post form values."""

    def __init__(self, *, min=None, max=None, coerce=False, **kw):  # noqa: A002
        super().__init__(**kw)
        self.min, self.max, self.coerce = min, max, coerce

    def clean(self, value):
        if self.coerce and isinstance(value, str) and value.strip().lstrip("-").isdigit():
            value = int(value.strip())
        if isinstance(value, bool) or not isinstance(value, int):
            raise FieldValueError(FieldCode.INVALID_TYPE, "must be a whole number")
        if self.min is not None and value < self.min:
            raise FieldValueError(FieldCode.INVALID_VALUE, f"must be at least {self.min}")
        if self.max is not None and value > self.max:
            raise FieldValueError(FieldCode.INVALID_VALUE, f"must be at most {self.max}")
        return value


class Bool(Field):
    """A real JSON boolean: the string "false" is not accepted (it would be truthy)."""

    def clean(self, value):
        if not isinstance(value, bool):
            raise FieldValueError(FieldCode.INVALID_TYPE, "must be true or false")
        return value


class Email(Str):
    """A text that must look like an email address (`src/core/model_helpers/validators.py`)."""

    def clean(self, value):
        value = super().clean(value)
        if not is_valid_email(value):
            raise FieldValueError(FieldCode.INVALID_VALUE, "must be a valid email address")
        return value


class Phone(Str):
    """A text that must look like a phone number: an optional +, then 2 to 15 digits, no spaces or dashes."""

    def clean(self, value):
        value = super().clean(value)
        if not is_valid_phone_number(value):
            raise FieldValueError(FieldCode.INVALID_VALUE, "must be a valid phone number: optional +, then 2-15 digits, no spaces")
        return value


class Money(Field):
    """A decimal amount, sent as a number or a string; returned as Decimal."""

    def __init__(self, *, min=None, max=None, **kw):  # noqa: A002
        super().__init__(**kw)
        self.min, self.max = min, max

    def clean(self, value):
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            raise FieldValueError(FieldCode.INVALID_TYPE, "must be an amount")
        try:
            amount = Decimal(str(value).strip())
        except InvalidOperation:
            raise FieldValueError(FieldCode.INVALID_TYPE, "must be an amount") from None
        if not amount.is_finite():
            raise FieldValueError(FieldCode.INVALID_VALUE, "must be a finite amount")
        if self.min is not None and amount < Decimal(str(self.min)):
            raise FieldValueError(FieldCode.INVALID_VALUE, f"must be at least {self.min}")
        if self.max is not None and amount > Decimal(str(self.max)):
            raise FieldValueError(FieldCode.INVALID_VALUE, f"must be at most {self.max}")
        return amount


class Enum(Field):
    """One of a fixed set of strings: pass the values, or a constants class such as CategoryStatus."""

    def __init__(self, allowed, ignore_case=False, **kw):
        """`ignore_case`: "active" is accepted for "Active" and stored as the canonical value."""
        super().__init__(**kw)
        if isinstance(allowed, type):
            allowed = [v for k, v in vars(allowed).items() if not k.startswith("_") and isinstance(v, str)]
        self.allowed = tuple(allowed)
        self.ignore_case = ignore_case

    def clean(self, value):
        if not isinstance(value, str):
            raise FieldValueError(FieldCode.INVALID_TYPE, "must be a string")
        if self.ignore_case:
            canonical = {v.lower(): v for v in self.allowed}.get(value.strip().lower())
            if canonical is not None:
                return canonical
        elif value in self.allowed:
            return value
        raise FieldValueError(FieldCode.INVALID_VALUE, f"must be one of: {', '.join(self.allowed)}")


class DateTime(Field):
    """
    A local date-time as an ISO 8601 string ("2026-12-01T09:00", seconds optional; a date alone is refused);
    returned as a naive `datetime`. A value with a time-zone offset ("Z", "+02:00") is refused: the platform
    compares these with the server's local clock, so an offset would make that comparison fail.
    """

    def clean(self, value):
        if isinstance(value, datetime):
            parsed = value
        elif isinstance(value, str) and value.strip():
            text = value.strip()
            try:
                parsed = datetime.fromisoformat(text if len(text) != 16 else text + ":00")
            except ValueError:
                raise FieldValueError(FieldCode.INVALID_VALUE, "must be an ISO 8601 date-time, e.g. 2026-12-01T09:00") from None
            if len(text) <= 10:
                raise FieldValueError(FieldCode.INVALID_VALUE, "must include a time, e.g. 2026-12-01T09:00")
        else:
            raise FieldValueError(FieldCode.INVALID_TYPE, "must be an ISO 8601 date-time string")
        if parsed.tzinfo is not None:
            raise FieldValueError(FieldCode.INVALID_VALUE, "must not carry a time-zone offset")
        return parsed


class StrList(Field):
    """A list of non-blank strings (IDs, tags). `max_items` caps its length; duplicates are dropped, order kept."""

    def __init__(self, *, max_items=None, max_length=None, **kw):
        super().__init__(**kw)
        self.max_items, self.max_length = max_items, max_length

    def clean(self, value):
        if not isinstance(value, list):
            raise FieldValueError(FieldCode.INVALID_TYPE, "must be a list of strings")
        if self.max_items is not None and len(value) > self.max_items:
            raise FieldValueError(FieldCode.TOO_LONG, f"must have at most {self.max_items} entries")
        items = []
        for entry in value:
            if not isinstance(entry, str) or not entry.strip():
                raise FieldValueError(FieldCode.INVALID_TYPE, "every entry must be a non-blank string")
            entry = entry.strip()
            if self.max_length is not None and len(entry) > self.max_length:
                raise FieldValueError(FieldCode.TOO_LONG, f"each entry must be at most {self.max_length} characters")
            if entry not in items:
                items.append(entry)
        return items


class Date(Field):
    """A calendar date as an ISO string ("2026-05-30"); returned as that string, so it stores and compares as text."""

    def clean(self, value):
        if not isinstance(value, str) or not value.strip():
            raise FieldValueError(FieldCode.INVALID_TYPE, "must be an ISO date string, e.g. 2026-05-30")
        try:
            return date.fromisoformat(value.strip()).isoformat()
        except ValueError:
            raise FieldValueError(FieldCode.INVALID_VALUE, "must be an ISO date, e.g. 2026-05-30") from None


class Coordinate(Field):
    """A latitude or longitude: a number or numeric string within [-limit, limit], or empty (None); returned as Decimal."""

    def __init__(self, limit=180, **kw):
        super().__init__(**kw)
        self.limit = limit

    def clean(self, value):
        if value is None or value == "":
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            raise FieldValueError(FieldCode.INVALID_TYPE, "must be a number")
        try:
            number = Decimal(str(value).strip())
        except InvalidOperation:
            raise FieldValueError(FieldCode.INVALID_TYPE, "must be a number") from None
        if not number.is_finite() or abs(number) > self.limit:
            raise FieldValueError(FieldCode.INVALID_VALUE, f"must be between -{self.limit} and {self.limit}")
        return number


class ListOf(Field):
    """A list whose every entry is cleaned by `item` (any Field, e.g. Int, Date, Obj). Errors name the entry: "[2]: ...". """

    def __init__(self, item, *, max_items=None, **kw):
        super().__init__(**kw)
        self.item, self.max_items = item, max_items

    def clean(self, value):
        if not isinstance(value, list):
            raise FieldValueError(FieldCode.INVALID_TYPE, "must be a list")
        if self.max_items is not None and len(value) > self.max_items:
            raise FieldValueError(FieldCode.TOO_LONG, f"must have at most {self.max_items} entries")
        cleaned, problems = [], []
        for index, entry in enumerate(value):
            try:
                cleaned.append(self.item.read(entry))
            except FieldValueError as e:
                problems.append(f"[{index}]: {e}")
        if problems:
            raise FieldValueError(FieldCode.INVALID_VALUE, "; ".join(problems))
        return cleaned


class Obj(Field):
    """
    A nested object with its own typed fields: `Obj(town=Str(required=True), province=Str())`. An unknown key, a
    missing required field or a bad value is an error naming the key ("town: must be a string"); every problem is
    reported at once. Returns a dict of the cleaned values (an absent optional key stays absent).
    """

    def __init__(self, **fields):
        required = fields.pop("required", False)
        super().__init__(required=required)
        self.fields = fields

    def clean(self, value):
        if not isinstance(value, dict):
            raise FieldValueError(FieldCode.INVALID_TYPE, "must be an object")
        problems, cleaned = [], {}
        for key in value:
            if key not in self.fields:
                problems.append(f"{key}: is not a field here")
        for name, spec in self.fields.items():
            if name in value:
                try:
                    cleaned[name] = spec.read(value[name])
                except FieldValueError as e:
                    problems.append(f"{name}: {e}")
            elif spec.required:
                problems.append(f"{name}: is required")
            elif spec.default is not None:
                cleaned[name] = spec.default
        if problems:
            raise FieldValueError(FieldCode.INVALID_VALUE, "; ".join(problems))
        return cleaned


class Raw(Field):
    """Any JSON value, passed through unchecked (nested structures a handler validates itself)."""


# ---------------------------------------------------------------------------------------- schema

class Schema:
    partial = False   # True: every field optional and no defaults applied (a patch)
    ignore_unknown = False   # True: a field that is not declared is dropped, not an error (only where an old route always did: user create)

    @classmethod
    def fields(cls) -> dict:
        """Declared fields by name, base classes first, in declaration order."""
        found = {}
        for klass in reversed(cls.__mro__):
            for name, value in vars(klass).items():
                if isinstance(value, Field):
                    found[name] = value
        return found

    @classmethod
    def field_names(cls) -> tuple:
        return tuple(cls.fields())

    @classmethod
    def parse(cls, body, partial: bool = None) -> ParseResult:
        partial = cls.partial if partial is None else partial
        result = ParseResult()
        if not isinstance(body, dict):
            result.errors.append(FieldError("", FieldCode.INVALID_TYPE, "the body must be a JSON object"))
            return result
        declared = cls.fields()
        for name in body:
            if name not in declared and not cls.ignore_unknown:
                result.errors.append(FieldError(name, FieldCode.UNKNOWN_FIELD, "is not a field of this resource"))
        for name, spec in declared.items():
            if name in body:
                if spec.feature and not cls._feature_on(spec.feature):
                    if spec.when_disabled == "refuse":
                        result.errors.append(FieldError(name, FieldCode.FEATURE_DISABLED,
                                                        f"the {spec.feature.replace('_', ' ')} feature is not enabled"))
                    continue                       # ignored: dropped without an error
                try:
                    result.data[name] = spec.read(body[name])
                except FieldValueError as e:
                    result.errors.append(FieldError(name, e.code, str(e)))
            elif not partial:
                if spec.required:
                    result.errors.append(FieldError(name, FieldCode.REQUIRED, "is required"))
                elif spec.default is not None:
                    result.data[name] = spec.default
        return result

    @classmethod
    def dump(cls, model) -> dict:
        """The record as this schema shows it: declared fields only."""
        stored = model.to_dict()
        shown = {name: stored[name] if name in stored else getattr(model, name, None) for name in cls.fields()}
        presenter = getattr(cls, "presenter", None)       # a handler may add what lives outside the record (set after the class is built)
        return presenter(model, shown) if presenter else shown

    @staticmethod
    def _feature_on(name: str) -> bool:
        # needs the request's tenant
        return Features.feature_enabled(name)
