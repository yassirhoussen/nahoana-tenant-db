"""
Schemas derived from a model (src/core/model_helpers/model_schema.py) and BaseHandler's use of them. Offline, no AWS.

  python3 tests/test_model_schema.py
"""
import os
import sys
from decimal import Decimal

sys.path.insert(0, ".")
os.environ.update(ENVIRONMENT="production", AWS_REGION="ca-central-1", AWS_DEFAULT_REGION="ca-central-1",
                  AWS_ACCESS_KEY_ID="testing", AWS_SECRET_ACCESS_KEY="testing", TABLE_PREFIX="nh_test_")

from src.dao.catalog.category_dao import CategoryDAO  # noqa: E402
from src.exceptions import HandlerDeclarationError  # noqa: E402
from src.core.base_handler import BaseHandler  # noqa: E402
from src.models.catalog.category import Category  # noqa: E402
from src.core.model_helpers import model_schema  # noqa: E402
from src.core.api.schema import Bool, Enum, Int, Money, Raw, Schema, Str  # noqa: E402


class Widget:
    """A stand-in model: every type, a required parameter, a secret, a property."""
    def __init__(self, widget_id: str = None, code: str = None, qty: int = 1, price: Decimal = None, active: bool = False,
                 options=None, api_token: str = None, created_at=None, updated_at=None, tenant_id=None):
        pass

    @property
    def label(self):
        return "w"

    @property
    def _private(self):
        return 1


class Strict:
    def __init__(self, strict_id: str, name: str, note: str = None):
        pass


def kinds(schema):
    return {n: type(f) for n, f in schema.fields().items()}


def check_derivation():
    d = model_schema.derive(Widget, "widget_id")
    assert kinds(d["create"]) == {"code": Str, "qty": Int, "price": Money, "active": Bool, "options": Raw, "api_token": Str}, kinds(d["create"])
    assert not any(f.required for f in d["create"].fields().values()), "every parameter has a default: nothing is required"
    assert d["update"].partial and not d["create"].partial
    assert set(d["update"].field_names()) == set(d["create"].field_names()) | {"widget_id"}, "a patch also accepts the echoed key"
    assert d["response"].field_names() == ("widget_id", "code", "qty", "price", "active", "options", "created_at", "updated_at", "label"), d["response"].field_names()
    assert "tenant_id" not in d["response"].field_names() and "api_token" not in d["response"].field_names(), "tenant_id and secret-looking names stay in"
    assert "_private" not in d["response"].field_names()
    strict = model_schema.derive(Strict, "strict_id")
    assert [n for n, f in strict["create"].fields().items() if f.required] == ["name"], "a parameter with no default is required"
    # server-owned and readonly fields are not accepted
    d = model_schema.derive(Widget, "widget_id", readonly=("qty",))
    assert "qty" not in d["create"].field_names() and "created_at" not in d["create"].field_names() and "widget_id" not in d["create"].field_names()
    parsed = d["create"].parse({"code": "x", "created_at": "2020-01-01"})
    assert not parsed.ok and parsed.errors[0].code == "UNKNOWN_FIELD"
    # hidden / show
    d = model_schema.derive(Widget, "widget_id", hidden=("qty",), show=("api_token",))
    assert "qty" not in d["response"].field_names() and "api_token" in d["response"].field_names()
    print("PASS derivation (types from annotations, required from no-default, server-owned/readonly refused, key echoed on patch, tenant_id and secrets hidden)")


def check_rules():
    rules = {"code": Str(required=True, max_length=3), "qty": Int(min=1)}
    d = model_schema.derive(Widget, "widget_id", field_rules=rules, bulk_update_rules={"qty": Int(min=0)})
    assert d["create"].fields()["code"] is rules["code"] and d["update"].fields()["code"] is rules["code"], "rules replace the derived field everywhere"
    assert d["create"].parse({"qty": 2}).errors[0].code == "REQUIRED"
    assert d["update"].parse({"qty": 2}).ok, "a patch never requires"
    assert d["update"].parse({"qty": 0}).errors[0].code == "INVALID_VALUE" and d["bulk_update"].parse({"qty": 0}).ok, "bulk_update_rules apply to bulk only"
    for bad in ({"field_rules": {"nope": Str()}}, {"field_rules": {"widget_id": Str()}}, {"field_rules": {"created_at": Str()}},
                {"bulk_update_rules": {"nope": Str()}}):
        try:
            model_schema.derive(Widget, "widget_id", **bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad}")
    print("PASS field_rules / bulk_update_rules replace single fields; unknown, key and server-owned names are refused")


def check_handler_uses_it():
    class Bare(BaseHandler):
        blueprint_name = "category_management"
        model, dao = Category, CategoryDAO
    assert Bare.create_schema.field_names() == ("name", "description", "status", "sort_order", "customization_group_ids"), Bare.create_schema.field_names()
    assert Bare.update_schema.partial and "category_id" in Bare.update_schema.field_names()
    assert set(Bare.response_schema.field_names()) == {"category_id", "name", "description", "status", "sort_order", "customization_group_ids", "created_at", "updated_at", "is_active"}
    assert Bare.bulk_update_schema is None, "no bulk rules: bulk-update uses the update schema"

    class Ruled(Bare):
        field_rules = {"status": Enum(["active", "inactive"])}
        bulk_update_rules = {"sort_order": Int(min=0)}
    assert isinstance(Ruled.create_schema.fields()["status"], Enum) and Ruled.bulk_update_schema is not None

    class Mine(Schema):
        name = Str(required=True)

    class Own(Bare):
        create_schema = Mine                          # a handler's own schema always wins
    assert Own.create_schema is Mine and Own.update_schema.field_names() == Bare.update_schema.field_names()

    try:
        class Broken(BaseHandler):
            blueprint_name = "category_management"
            model, dao = Category, CategoryDAO
            field_rules = {"nope": Str()}
    except HandlerDeclarationError as e:
        assert "nope" in str(e)
    else:
        raise AssertionError("a rule for a field the model doesn't have was accepted")
    print("PASS BaseHandler derives whatever it isn't given (own schemas win; bad rules stop the class)")


if __name__ == "__main__":
    check_derivation()
    check_rules()
    check_handler_uses_it()
    print("\nAll model schema checks passed.")
