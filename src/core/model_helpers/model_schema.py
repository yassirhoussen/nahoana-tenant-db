"""
Request/response schemas derived from a model, so a BaseHandler needs to declare only where a resource differs
from the standard (src/handlers/base_handler.py).

What is derived, from the model's `__init__` signature (names, annotations, defaults) and its public properties:

  input    every `__init__` parameter except the key, `tenant_id`, `created_at` and `updated_at` (the server owns
           those) and the handler's `readonly` names. The type comes from the annotation: str -> Str,
           int -> Int, bool -> Bool, Decimal -> Money, anything else or none -> Raw (unchecked). A parameter
           with no default is required on create. A body field not listed is refused, as for any Schema.
  patch    the same fields, all optional, plus the key (the console echoes it; the URL's id wins).
  output   every `__init__` parameter and public property, except `tenant_id`, the handler's `hidden` names and
           names that look like secrets (password, secret, token, hash) unless the handler lists them in `show`.
           Records are rendered by the model's own `to_dict()`; the schema only says which fields leave.

A handler overrides single fields with `field_rules = {"name": Str(required=True, max_length=120)}` (replaces the
derived field of that name on create, update and bulk), or a whole schema by declaring `create_schema` /
`update_schema` / `response_schema` itself. Unusual input types belong in a rule, not in guesses made here.
"""
import inspect
from decimal import Decimal

from src.models.base_model import BaseModel
from src.core.api.schema import Bool, Field, Int, Money, Raw, Schema, Str

SERVER_OWNED = ("tenant_id", "created_at", "updated_at")
SECRET_WORDS = ("password", "secret", "token", "hash")

_TYPES = {str: Str, int: Int, bool: Bool, Decimal: Money, "str": Str, "int": Int, "bool": Bool, "Decimal": Money}


def init_parameters(model) -> dict:
    """{name: Parameter} of the model's constructor, without `self`."""
    params = dict(inspect.signature(model.__init__).parameters)
    params.pop("self", None)
    return {n: p for n, p in params.items() if p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)}


def public_properties(model) -> tuple:
    """Names of the public @property attributes the model defines (not BaseModel's own)."""
    found = []
    for klass in model.__mro__:
        if klass in (BaseModel, object):
            continue
        found += [n for n, v in vars(klass).items() if isinstance(v, property) and not n.startswith("_")]
    return tuple(dict.fromkeys(found))


def field_for(parameter) -> Field:
    kind = _TYPES.get(parameter.annotation, Raw)
    required = parameter.default is parameter.empty
    return kind(required=required)


def input_fields(model, id_field, readonly=(), field_rules=None) -> dict:
    """{name: Field} a create accepts: derived, then the handler's rules over them."""
    skip = {id_field, *SERVER_OWNED, *readonly}
    fields = {n: field_for(p) for n, p in init_parameters(model).items() if n not in skip}
    for name, rule in (field_rules or {}).items():
        if name in skip:
            raise ValueError(f"field_rules names {name!r}, which the server owns or the handler marks readonly")
        if name not in fields:
            raise ValueError(f"field_rules names {name!r}, which is not an input field of {model.__name__}")
        fields[name] = rule
    return fields


def output_names(model, hidden=(), show=()) -> tuple:
    names = [*init_parameters(model), *public_properties(model)]
    secret = lambda n: any(w in n.lower() for w in SECRET_WORDS)  # noqa: E731
    kept = [n for n in names if n != "tenant_id" and n not in hidden and (n in show or not secret(n))]
    return tuple(dict.fromkeys([*kept, *(n for n in show if n not in kept)]))


def build_schema(name, fields: dict, partial=False) -> type:
    return type(name, (Schema,), {**fields, "partial": partial, "derived": True})   # `derived`: a subclass handler re-derives it


def derive(model, id_field, *, readonly=(), hidden=(), show=(), field_rules=None, bulk_update_rules=None) -> dict:
    """{"create": In, "update": Patch, "bulk_update": Patch with `bulk_update_rules`, "response": Out} schema classes."""
    label = model.__name__
    inputs = input_fields(model, id_field, readonly, field_rules)
    patch = {**inputs, id_field: Str()}
    bulk = {**patch}
    for name, rule in (bulk_update_rules or {}).items():
        if name not in bulk:
            raise ValueError(f"bulk_update_rules names {name!r}, which is not an input field of {label}")
        bulk[name] = rule
    return {
        "create": build_schema(f"{label}In", inputs),
        "update": build_schema(f"{label}Patch", patch, partial=True),
        "bulk_update": build_schema(f"{label}BulkPatch", bulk, partial=True),
        "response": build_schema(f"{label}Out", {n: Raw() for n in output_names(model, hidden, show)}),
    }
