"""
BaseLogic: what every business-logic class shares. The rules of a domain live in a subclass under
`src/business_logic/<group>/`; a handler calls them (`ItemLogic.load_item(item_id)`) and never touches a DAO for anything
beyond a plain read. Handlers shape requests and responses; this layer decides.

What a subclass gets:

    class ItemLogic(BaseLogic):
        dao = ItemDAO                  # the record this class owns (None for logic with no record of its own)
        label = "Item"

        @classmethod
        def rename(cls, item_id, name):
            item = cls.load(item_id)                # the record, or NotFound("Item not found")
            cls.ensure_feature("sort_order")        # 403 FEATURE_DISABLED when the tenant has it off
            ...

- `settings()`: the current tenant's settings (`TenantSettings`); raises when no tenant is set.
- `feature_enabled(name)` / `ensure_feature(name, message)`: the tenant's feature flags (docs/TENANT_FEATURE_FLAGS_REFERENCE.md).
- `load(record_id)` / `find(record_id)`: read the owned record by its key, refusing with a 404 or returning None.

Every method is a classmethod: logic is stateless (the tenant comes from the request context, never from an instance), so
there is nothing to construct and a class is called directly, `OrderLogic.calculate_order_summary(order)`.
"""
from src.exceptions import Forbidden, NotFound
from src.models.constants import ErrorCode
from src.utils.tenant_context import get_current_tenant


class BaseLogic:
    dao = None                  # the DAO of the record this class owns, or None
    label = None                # how a refusal names it: "Item not found"

    # ----- the tenant ---------------------------------------------------------------------------

    @classmethod
    def settings(cls):
        """The current request's tenant settings. Raises TenantContextError with no tenant."""
        return get_current_tenant().settings

    @classmethod
    def feature_enabled(cls, name) -> bool:
        return bool(getattr(cls.settings().features, name))

    @classmethod
    def ensure_feature(cls, name, message=None) -> None:
        """For a rule inside business logic (not a whole route): 403 FEATURE_DISABLED when the tenant has `name` off."""
        if not cls.feature_enabled(name):
            raise Forbidden(message or f"The {name.replace('_', ' ')} feature is not enabled for this workspace",
                            error_code=ErrorCode.FEATURE_DISABLED)

    # ----- the record this class owns -------------------------------------------------------------

    @classmethod
    def _key(cls, record_id) -> dict:
        return {cls.dao.model_cls.key_schema[0]["AttributeName"]: record_id}

    @classmethod
    def find(cls, record_id):
        """The owned record by its key, or None."""
        return cls.dao.get(cls._key(record_id))

    @classmethod
    def load(cls, record_id, message=None):
        """The owned record by its key, or `NotFound("<label> not found")`."""
        record = cls.find(record_id)
        if record is None:
            raise NotFound(message or f"{cls.label or 'Record'} not found")
        return record
