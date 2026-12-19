"""
A tenant's business settings (docs/MULTI_TENANCY_ROADMAP.md, Phase 2).

Stored as `Tenant.settings` on the tenant's row in the platform `Tenants`
table, and modelled as explicit classes, one per section, the same way
`Order` embeds `OrderItem` (src/models/order.py):

    TenantSettings
    ├── store: StoreSettings
    │   └── address: StoreAddress
    ├── tax: TaxSettings
    ├── delivery: DeliverySettings
    ├── email: EmailSettings
    ├── urls: UrlSettings
    ├── branding: BrandingSettings
    ├── locale: LocaleSettings
    ├── features: FeatureSettings              (enforced by the backend, 2.9)
    ├── partial_payment: PartialPaymentSettings
    ├── links: LinkSettings
    ├── board: BoardSettings                   (admin console only)
    ├── prep_sheet: PrepSheetSettings          (admin console only)
    ├── markets: MarketSettings                (admin console only)
    ├── payments: PaymentSettings              (non-secret gateway settings)
    ├── api_access: ApiAccessSettings          (storefront key routes, 2.12)
    │   └── ecom_allow / ecom_deny: [EcomRoute]
    ├── cache: CacheSettings                   (read-cache TTLs, 2.13)
    ├── limits: LimitSettings                  (requests per minute, emails per day; Phase 6)
    └── order_number_prefix

The admin console's request for most of these sections:
docs/ADMIN_CONSOLE_TENANT_SETTINGS_REQUEST.md.

Read them for the current request with `current_settings()`
(src/config/tenant_settings.py), e.g. `current_settings().tax.rate`.

Each class:
- declares its fields and their defaults in `__init__`;
- has hand-written `to_dict()` / `from_dict()`;
- lists the validation rule of each field in `RULES` (field -> (converter,
  required)), used by `validate()` on a raw dict before it's stored.

Required fields (owner decision 2.1: store name and contact email, store
address with coordinates, tax rate) are read through a property that raises
`TenantSettingsError` when the value isn't set, so a half-configured tenant
fails on the operation that needs the value instead of using a wrong one.
They're stored on a `_`-prefixed attribute.

Values are validated before they're written (`TenantSettings.validate()`,
called by scripts/tenant_settings.py), so `from_dict()` trusts stored data
and only converts types.
"""
from decimal import Decimal

from src.config.config import config
from src.exceptions import TenantSettingsError  # noqa: F401 (re-exported for callers of the model)
from src.core.model_helpers import settings_validators as check
from src.core.model_helpers.model_fields import typed_list


class StoreAddress:
    """The store's location: origin for delivery distances, footer of every email."""

    RULES = {
        "street_name": (check.text, True),
        "city": (check.text, True),
        "state": (check.optional(check.text), False),
        "postal_code": (check.text, True),
        "country": (check.text, True),
        "latitude": (check.decimal(-90, 90), True),
        "longitude": (check.decimal(-180, 180), True),
    }

    def __init__(self, street_name=None, city=None, state=None, postal_code=None,
                 country=None, latitude=None, longitude=None):
        self._street_name = street_name  # required
        self._city = city                # required
        self.state = state
        self._postal_code = postal_code  # required
        self._country = country          # required
        self._latitude = latitude        # required, Decimal
        self._longitude = longitude      # required, Decimal

    @property
    def street_name(self):
        """Required."""
        return check.required(self._street_name, "store.address.street_name")

    @property
    def city(self):
        """Required."""
        return check.required(self._city, "store.address.city")

    @property
    def postal_code(self):
        """Required."""
        return check.required(self._postal_code, "store.address.postal_code")

    @property
    def country(self):
        """Required."""
        return check.required(self._country, "store.address.country")

    @property
    def latitude(self):
        """Required."""
        return check.required(self._latitude, "store.address.latitude")

    @property
    def longitude(self):
        """Required."""
        return check.required(self._longitude, "store.address.longitude")


    def one_line(self):
        """'1 Main St, Moncton, NB, E1C 1A1, Canada' for email footers."""
        parts = (self.street_name, self.city, self.state, self.postal_code, self.country)
        return ", ".join(p for p in parts if p)

    def to_dict(self):
        return check.drop_none({
            "street_name": self._street_name,
            "city": self._city,
            "state": self.state,
            "postal_code": self._postal_code,
            "country": self._country,
            "latitude": self._latitude,
            "longitude": self._longitude,
        })

    @classmethod
    def from_dict(cls, data):
        data = data or {}
        return cls(**{field: check.convert_field(cls.RULES, data, field) for field in cls.RULES})

    @classmethod
    def validate(cls, data, prefix="store.address.", require_complete=True):
        return check.validate_fields(cls, data, prefix, require_complete)


class StoreSettings:
    """Who the tenant is: shown in every email; `email` is also the Reply-To."""

    RULES = {
        "name": (check.text, True),
        "email": (check.email, True),
        "phone": (check.optional(check.text), False),
        "website": (check.optional(check.url), False),
    }
    SECTIONS = {"address": StoreAddress}

    def __init__(self, name=None, email=None, phone=None, website=None, address=None):
        self._name = name      # required
        self._email = email    # required: contact address, Reply-To on every email
        self.phone = phone
        self.website = website
        self.address = address or StoreAddress()

    @property
    def name(self):
        """Required."""
        return check.required(self._name, "store.name")

    @property
    def email(self):
        """Required."""
        return check.required(self._email, "store.email")


    def to_dict(self):
        d = check.drop_none({
            "name": self._name,
            "email": self._email,
            "phone": self.phone,
            "website": self.website,
        })
        d["address"] = self.address.to_dict()
        return d

    @classmethod
    def from_dict(cls, data):
        data = data or {}
        return cls(
            name=check.convert_field(cls.RULES, data, "name"),
            email=check.convert_field(cls.RULES, data, "email"),
            phone=check.convert_field(cls.RULES, data, "phone"),
            website=check.convert_field(cls.RULES, data, "website"),
            address=StoreAddress.from_dict(data.get("address")),
        )

    @classmethod
    def validate(cls, data, prefix="store.", require_complete=True):
        return check.validate_fields(cls, data, prefix, require_complete)


class TaxComponent:
    """One named tax and its rate: GST 0.05, QST 0.09975."""

    def __init__(self, name, rate):
        self.name = name
        self.rate = Decimal(str(rate))

    def to_dict(self):
        return {"name": self.name, "rate": self.rate}

    @classmethod
    def from_dict(cls, data):
        return cls(name=data.get("name"), rate=data.get("rate"))


class TaxRegion:
    """The taxes charged on deliveries to one province or state of the store's own country."""

    def __init__(self, region, components=None):
        self.region = region
        self.components = typed_list(TaxComponent, components)

    def to_dict(self):
        return {"region": self.region, "components": [c.to_dict() for c in self.components]}

    @classmethod
    def from_dict(cls, data):
        return cls(region=data.get("region"), components=data.get("components"))


class TaxSettings:
    """
    Tax on taxable lines; whether delivery and tip lines are taxable.

    Phase 5 model (owner answers 5.Q1, 5.Q4):
    - The store's own region is taxed with `components` (several named taxes, e.g. GST + QST),
      or with the single tax `name`/`rate` when `components` is empty.
    - `regions` lists the other provinces or states of the store's country that the tenant ships
      to, each with its own components. Once any is listed, a delivery to an unlisted region is
      refused. A tenant with no `regions` taxes every in-country delivery at the home rate.
    - A delivery to another country carries no tax. A tenant ships abroad only with
      `ships_internationally`, and that needs `international_no_tax_confirmed`: the tenant's
      written confirmation that it charges no tax on exports.
    """

    RULES = {
        "rate": (check.decimal(0, "0.99"), True),
        "name": (check.text, False),
        "components": (check.list_of(check.tax_component), False),
        "regions": (check.tax_regions, False),
        "delivery_taxable": (check.boolean, False),
        "tip_taxable": (check.boolean, False),
        "ships_internationally": (check.boolean, False),
        "international_no_tax_confirmed": (check.boolean, False),
    }

    def __init__(self, rate=None, delivery_taxable=False, tip_taxable=False, name="Tax", components=None,
                 regions=None, ships_internationally=False, international_no_tax_confirmed=False):
        self._rate = rate                          # required unless components are set, Decimal (0.15 = 15%)
        self.name = name
        self.components = typed_list(TaxComponent, components)
        self.regions = typed_list(TaxRegion, regions)
        self.delivery_taxable = delivery_taxable
        self.tip_taxable = tip_taxable
        self.ships_internationally = ships_internationally
        self.international_no_tax_confirmed = international_no_tax_confirmed

    @property
    def rate(self):
        """Total rate of the store's own region: the sum of `components`, else the required `rate`."""
        if self.components:
            return sum((c.rate for c in self.components), Decimal("0"))
        return check.required(self._rate, "tax.rate")

    def home_components(self):
        """The taxes of the store's own region, as TaxComponent objects."""
        return list(self.components) or [TaxComponent(self.name, self.rate)]

    def region_components(self, region_code):
        """The listed components for a region code (see src/business_logic/tax_regions.py), or None."""
        from src.business_logic.tax_regions import region_code as normalise
        for entry in self.regions:
            if normalise(entry.region) == region_code:
                return list(entry.components)
        return None

    def to_dict(self):
        return check.drop_none({
            "rate": self._rate,
            "name": self.name,
            "components": [c.to_dict() for c in self.components],
            "regions": [r.to_dict() for r in self.regions],
            "delivery_taxable": self.delivery_taxable,
            "tip_taxable": self.tip_taxable,
            "ships_internationally": self.ships_internationally,
            "international_no_tax_confirmed": self.international_no_tax_confirmed,
        })

    @classmethod
    def from_dict(cls, data):
        data = data or {}
        return cls(
            rate=check.convert_field(cls.RULES, data, "rate"),
            name=check.convert_field(cls.RULES, data, "name") or "Tax",
            components=data.get("components") or [],
            regions=data.get("regions") or [],
            delivery_taxable=check.convert_field(cls.RULES, data, "delivery_taxable") or False,
            tip_taxable=check.convert_field(cls.RULES, data, "tip_taxable") or False,
            ships_internationally=check.convert_field(cls.RULES, data, "ships_internationally") or False,
            international_no_tax_confirmed=check.convert_field(cls.RULES, data, "international_no_tax_confirmed") or False,
        )

    @classmethod
    def validate(cls, data, prefix="tax.", require_complete=True):
        errors = check.validate_fields(cls, data, prefix, require_complete)
        if isinstance(data, dict):
            if data.get("components"):  # the rate is derived from the components
                errors = [e for e in errors if e != f"{prefix}rate: required"]
            if check.truthy(data.get("ships_internationally")) and not check.truthy(data.get("international_no_tax_confirmed")):
                errors.append(f"{prefix}international_no_tax_confirmed: required (true) when ships_internationally is set: "
                              "the tenant must confirm that international orders carry no tax")
        return errors


class DeliverySettings:
    """Distance-based delivery pricing, from the store's address."""

    RULES = {
        "base_price": (check.decimal(0), False),
        "per_km_price": (check.decimal(0), False),
        "max_distance_km": (check.decimal(0), False),
        "free_delivery_threshold": (check.decimal(0), False),
        "default_price": (check.decimal(0), False),  # flat charge when geocoding fails
    }

    def __init__(self, base_price=Decimal("6.00"), per_km_price=Decimal("0.55"),
                 max_distance_km=Decimal("50"), free_delivery_threshold=Decimal("250.00"),
                 default_price=Decimal("15.00")):
        self.base_price = base_price
        self.per_km_price = per_km_price
        self.max_distance_km = max_distance_km
        self.free_delivery_threshold = free_delivery_threshold
        self.default_price = default_price

    def to_dict(self):
        return {
            "base_price": self.base_price,
            "per_km_price": self.per_km_price,
            "max_distance_km": self.max_distance_km,
            "free_delivery_threshold": self.free_delivery_threshold,
            "default_price": self.default_price,
        }

    @classmethod
    def from_dict(cls, data):
        data = data or {}
        values = {field: check.convert_field(cls.RULES, data, field) for field in cls.RULES}
        return cls(**{k: v for k, v in values.items() if v is not None})

    @classmethod
    def validate(cls, data, prefix="delivery.", require_complete=True):
        return check.validate_fields(cls, data, prefix, require_complete)


class EmailSettings:
    """
    Sender, internal recipients and on/off switches for emails.

    `sender` unset: emails go from the shared platform sender
    (SES_SHARED_SENDER). Set: it's used only once `sender_verified` is true,
    which only scripts/tenant_settings.py verify-sender sets, after checking
    SES (owner decision 2.2, 2.D3).
    """

    RULES = {
        "sender": (check.optional(check.email), False),
        "sender_verified": (check.boolean, False),
        "orders_group": (check.optional(check.email), False),  # internal order notifications; falls back to store.email
        "prep_group": (check.optional(check.email), False),    # kitchen prep emails; the feature is skipped when unset
        "send_order_confirmation": (check.boolean, False),
        "send_order_update": (check.boolean, False),
        "custom_product_subject": (check.text, False),
    }

    def __init__(self, sender=None, sender_verified=False, orders_group=None, prep_group=None,
                 send_order_confirmation=True, send_order_update=False,
                 custom_product_subject="Custom Order Inquiry"):
        self.sender = sender
        self.sender_verified = sender_verified
        self.orders_group = orders_group
        self.prep_group = prep_group
        self.send_order_confirmation = send_order_confirmation
        self.send_order_update = send_order_update
        self.custom_product_subject = custom_product_subject

    def to_dict(self):
        return check.drop_none({
            "sender": self.sender,
            "sender_verified": self.sender_verified,
            "orders_group": self.orders_group,
            "prep_group": self.prep_group,
            "send_order_confirmation": self.send_order_confirmation,
            "send_order_update": self.send_order_update,
            "custom_product_subject": self.custom_product_subject,
        })

    @classmethod
    def from_dict(cls, data):
        data = data or {}
        values = {field: check.convert_field(cls.RULES, data, field) for field in cls.RULES}
        return cls(**{k: v for k, v in values.items() if v is not None})

    @classmethod
    def validate(cls, data, prefix="email.", require_complete=True):
        return check.validate_fields(cls, data, prefix, require_complete)


class UrlSettings:
    """`shop`: the tenant's own storefront; unset means the shared one (SHOP_CANONICAL_ORIGIN)."""

    RULES = {"shop": (check.optional(check.url), False)}

    def __init__(self, shop=None):
        self.shop = shop

    def to_dict(self):
        return check.drop_none({"shop": self.shop})

    @classmethod
    def from_dict(cls, data):
        return cls(shop=check.convert_field(cls.RULES, data or {}, "shop"))

    @classmethod
    def validate(cls, data, prefix="urls.", require_complete=True):
        return check.validate_fields(cls, data, prefix, require_complete)


class BrandingSettings:
    """
    Look of every email and of the admin console (owner decision 2.3: one
    branding set on shared templates). Colour defaults are Sweet Vanilla's
    palette (owner decision 2.8); the templates themselves hold no brand value.
    """

    RULES = {
        "logo_url": (check.optional(check.url), False),
        "login_hero_url": (check.optional(check.url), False),  # console login page image
        "tagline": (check.optional(check.text), False),        # email and console footers
        "primary_color": (check.color, False),            # headers, buttons, totals
        "light_color": (check.color, False),              # table headers, footers, rules
        "background_color": (check.color, False),         # page background
    }

    def __init__(self, logo_url=None, login_hero_url=None, tagline=None,
                 primary_color="#b5581a", light_color="#fdf0e4", background_color="#fdf6ee"):
        self.logo_url = logo_url
        self.login_hero_url = login_hero_url
        self.tagline = tagline
        self.primary_color = primary_color
        self.light_color = light_color
        self.background_color = background_color

    def to_dict(self):
        return check.drop_none({
            "logo_url": self.logo_url,
            "login_hero_url": self.login_hero_url,
            "tagline": self.tagline,
            "primary_color": self.primary_color,
            "light_color": self.light_color,
            "background_color": self.background_color,
        })

    @classmethod
    def from_dict(cls, data):
        data = data or {}
        values = {field: check.convert_field(cls.RULES, data, field) for field in cls.RULES}
        return cls(**{k: v for k, v in values.items() if v is not None})

    @classmethod
    def validate(cls, data, prefix="branding.", require_complete=True):
        return check.validate_fields(cls, data, prefix, require_complete)


class LocaleSettings:
    """
    Time zone, languages, currency and country (names as planned by Phase 5,
    which adds the tax model later). Defaults: owner decisions 2.8 and 2.11.
    """

    RULES = {
        "timezone": (check.timezone, False),             # IANA, e.g. America/Moncton; "today" on boards and reports
        "locales": (check.list_of(check.supported_locale), False),  # fr-* / en-* only; first one is the default and the first language of emails
        "currency": (check.currency, False),             # ISO 4217
        "country": (check.country, False),               # ISO 3166-1 alpha-2, phone parsing default
        "default_region": (check.optional(check.text), False),  # pre-filled region in address forms
    }

    def __init__(self, timezone="UTC", locales=None, currency="CAD", country="CA",
                 default_region=None):
        self.timezone = timezone
        self.locales = locales or ["en-CA"]
        self.currency = currency
        self.country = country
        self.default_region = default_region

    def to_dict(self):
        return check.drop_none({
            "timezone": self.timezone,
            "locales": list(self.locales),
            "currency": self.currency,
            "country": self.country,
            "default_region": self.default_region,
        })

    @classmethod
    def from_dict(cls, data):
        data = data or {}
        values = {field: check.convert_field(cls.RULES, data, field) for field in cls.RULES}
        return cls(**{k: v for k, v in values.items() if v is not None})

    @classmethod
    def validate(cls, data, prefix="locale.", require_complete=True):
        return check.validate_fields(cls, data, prefix, require_complete)


class SelfServiceMode:
    """How far customers can act on their own order through an order-view link."""

    STAFF_ONLY = "staff_only"                # links can only show the order
    PAY_ONLY = "pay_only"                    # links can show and pay
    FULL_SELF_SERVICE = "full_self_service"  # links can also edit items, delivery and tip
    ALL = (STAFF_ONLY, PAY_ONLY, FULL_SELF_SERVICE)


class FeatureSettings:
    """
    Per-tenant feature switches. Enforced by the backend where the feature
    has an endpoint (owner decision 2.9); prep_sheet and order_calendar have
    none and only drive the admin console (order_board also gates the prep queue).
    """

    RULES = {
        "customization": (check.boolean, False),
        "partial_payment": (check.boolean, False),
        "store_credit": (check.boolean, False),
        "order_board": (check.boolean, False),
        "prep_sheet": (check.boolean, False),
        "order_calendar": (check.boolean, False),
        "sort_order": (check.boolean, False),
        "multi_category": (check.boolean, False),
        "shared_customization_groups": (check.boolean, False),
        "payment_due_dates": (check.boolean, False),
        "inventory": (check.boolean, False),
        "waitlist": (check.boolean, False),
        "bulk_order_status": (check.boolean, False),
        "market_hours": (check.boolean, False),
        "order_self_service_mode": (check.one_of(SelfServiceMode.ALL), False),
    }

    def __init__(self, customization=True, partial_payment=False, store_credit=False,
                 order_board=False, prep_sheet=False, order_calendar=False, sort_order=True,
                 multi_category=False, shared_customization_groups=False, payment_due_dates=False, inventory=False,
                 waitlist=False, bulk_order_status=False, market_hours=False, order_self_service_mode=SelfServiceMode.PAY_ONLY):
        self.customization = customization
        self.partial_payment = partial_payment
        self.store_credit = store_credit
        self.order_board = order_board
        self.prep_sheet = prep_sheet
        self.order_calendar = order_calendar
        self.sort_order = sort_order
        self.multi_category = multi_category                              # an item may belong to several categories
        self.shared_customization_groups = shared_customization_groups    # one customization group may serve several items / categories
        self.payment_due_dates = payment_due_dates                        # instalments carry due dates and overdue (needs partial_payment)
        self.inventory = inventory                                        # option stock ledger, low-stock alerts (settings.inventory)
        self.waitlist = waitlist                                          # sold-out items take a waitlist and email it on restock
        self.bulk_order_status = bulk_order_status                        # PATCH /orders/bulk-status
        self.market_hours = market_hours                                  # weekly opening hours per market
        self.order_self_service_mode = order_self_service_mode

    def to_dict(self):
        return {
            "customization": self.customization,
            "partial_payment": self.partial_payment,
            "store_credit": self.store_credit,
            "order_board": self.order_board,
            "prep_sheet": self.prep_sheet,
            "order_calendar": self.order_calendar,
            "sort_order": self.sort_order,
            "multi_category": self.multi_category,
            "shared_customization_groups": self.shared_customization_groups,
            "payment_due_dates": self.payment_due_dates,
            "inventory": self.inventory,
            "waitlist": self.waitlist,
            "bulk_order_status": self.bulk_order_status,
            "market_hours": self.market_hours,
            "order_self_service_mode": self.order_self_service_mode,
        }

    @classmethod
    def from_dict(cls, data):
        data = data or {}
        values = {field: check.convert_field(cls.RULES, data, field) for field in cls.RULES}
        return cls(**{k: v for k, v in values.items() if v is not None})

    @classmethod
    def validate(cls, data, prefix="features.", require_complete=True):
        errors = check.validate_fields(cls, data, prefix, require_complete)
        if isinstance(data, dict) and not errors:
            # Sharing a group needs groups: it can't be on while customization is explicitly off.
            sharing = check.boolean(data["shared_customization_groups"]) if data.get("shared_customization_groups") not in (None, "") else False
            custom = check.boolean(data["customization"]) if data.get("customization") not in (None, "") else True
            if sharing and not custom:
                errors.append(f"{prefix}shared_customization_groups: needs {prefix}customization to be on")
            # Due dates are for partial-payment plans: off unless partial_payment is on (its default is off).
            due = check.boolean(data["payment_due_dates"]) if data.get("payment_due_dates") not in (None, "") else False
            partial = check.boolean(data["partial_payment"]) if data.get("partial_payment") not in (None, "") else False
            if due and not partial:
                errors.append(f"{prefix}payment_due_dates: needs {prefix}partial_payment to be on")
        return errors


class PartialPaymentSettings:
    """Deposit rules, used when features.partial_payment is on."""

    RULES = {
        "min_deposit_percent": (check.decimal(0, 100), False),
        "min_order_value": (check.decimal(0), False),
        "prep_gate_percent": (check.decimal(0, 100), False),  # paid share required before preparation
        "schedule": (check.instalment_schedule, False),                  # instalment percentages, summing to 100
        "due_days_before": (check.due_offsets, False),                   # when each instalment is due (features.payment_due_dates)
        "intent_rule": (check.one_of(("minimum_deposit", "instalment_or_balance")), False),   # what a payment intent allows
    }

    def __init__(self, min_deposit_percent=Decimal("30"), min_order_value=Decimal("0"),
                 prep_gate_percent=Decimal("0"), schedule=None, due_days_before=None,
                 intent_rule="minimum_deposit"):
        self.min_deposit_percent = min_deposit_percent
        self.min_order_value = min_order_value
        self.prep_gate_percent = prep_gate_percent
        self.schedule = schedule or [Decimal("30"), Decimal("30"), Decimal("40")]
        # One entry per instalment: "order" = due when the order is placed, a number = days before the delivery / pick-up date.
        # Default for every tenant: the deposit at order, the second a week before, the last two days before.
        self.due_days_before = list(due_days_before or ["order", 7, 2])
        # What a payment intent (a pre-charge check of the amount) allows. "minimum_deposit" (the default for every tenant): the first
        # payment is at least the minimum deposit and no payment exceeds the balance. "instalment_or_balance": additionally every
        # payment is the next instalment's amount or the whole balance.
        self.intent_rule = intent_rule or "minimum_deposit"

    def to_dict(self):
        return {
            "min_deposit_percent": self.min_deposit_percent,
            "min_order_value": self.min_order_value,
            "prep_gate_percent": self.prep_gate_percent,
            "schedule": list(self.schedule),
            "due_days_before": list(self.due_days_before),
            "intent_rule": self.intent_rule,
        }

    @classmethod
    def from_dict(cls, data):
        data = data or {}
        values = {field: check.convert_field(cls.RULES, data, field) for field in cls.RULES}
        return cls(**{k: v for k, v in values.items() if v is not None})

    @classmethod
    def validate(cls, data, prefix="partial_payment.", require_complete=True):
        errors = check.validate_fields(cls, data, prefix, require_complete)
        if isinstance(data, dict) and not errors and data.get("schedule") and data.get("due_days_before"):
            if len(data["schedule"]) != len(data["due_days_before"]):
                errors.append(f"{prefix}due_days_before: needs one entry per instalment ({len(data['schedule'])} in schedule)")
        return errors


class InventorySettings:
    """Stock rules, used when features.inventory is on (docs/new/INVENTORY_MANAGEMENT_DESIGN.md, docs/INVENTORY_MANAGEMENT_REQUEST.md)."""

    RULES = {
        "block_on_insufficient_stock": (check.boolean, False),     # refuse an order line asking for more than is on hand
        "low_stock_alerts": (check.boolean, False),                # email when an option's stock falls to its threshold
        "alert_email": (check.email, False),                       # where the alert goes; default email.orders_group, else store.email
        "low_stock_threshold_default": (check.whole_number(0, 1000000), False),   # pre-fill for the form that turns tracking on; never enforced
        "draft_hold_days": (check.whole_number(1, 365), False),   # a Draft order untouched this long may be released (POST /orders/release-stale-drafts)
        "count_signoff_by_other": (check.boolean, False),          # whoever signs off a stock count's discrepancies must not be the one who counted
    }

    def __init__(self, block_on_insufficient_stock=False, low_stock_alerts=False, alert_email=None, low_stock_threshold_default=5,
                 draft_hold_days=7, count_signoff_by_other=False):
        self.block_on_insufficient_stock = block_on_insufficient_stock
        self.low_stock_alerts = low_stock_alerts
        self.alert_email = alert_email or None
        self.low_stock_threshold_default = low_stock_threshold_default
        self.draft_hold_days = draft_hold_days
        self.count_signoff_by_other = count_signoff_by_other

    def to_dict(self):
        return {
            "block_on_insufficient_stock": self.block_on_insufficient_stock,
            "low_stock_alerts": self.low_stock_alerts,
            "alert_email": self.alert_email,
            "low_stock_threshold_default": self.low_stock_threshold_default,
            "draft_hold_days": self.draft_hold_days,
            "count_signoff_by_other": self.count_signoff_by_other,
        }

    @classmethod
    def from_dict(cls, data):
        data = data or {}
        values = {field: check.convert_field(cls.RULES, data, field) for field in cls.RULES}
        return cls(**{k: v for k, v in values.items() if v is not None})

    @classmethod
    def validate(cls, data, prefix="inventory.", require_complete=True):
        return check.validate_fields(cls, data, prefix, require_complete)


class LinkSettings:
    """
    Lifetime of the links sent to customers, in seconds. Capped by the
    platform maximums (MAX_PAY_LINK_TTL_SECONDS, MAX_ORDER_LINK_TTL_SECONDS).
    """

    RULES = {
        "pay_link_expiry_seconds": (check.whole_number(1, lambda: config["MAX_PAY_LINK_TTL_SECONDS"]), False),
        "order_view_expiry_seconds": (check.whole_number(1, lambda: config["MAX_ORDER_LINK_TTL_SECONDS"]), False),
    }

    def __init__(self, pay_link_expiry_seconds=604800, order_view_expiry_seconds=604800):
        self.pay_link_expiry_seconds = pay_link_expiry_seconds
        self.order_view_expiry_seconds = order_view_expiry_seconds

    def to_dict(self):
        return {
            "pay_link_expiry_seconds": self.pay_link_expiry_seconds,
            "order_view_expiry_seconds": self.order_view_expiry_seconds,
        }

    @classmethod
    def from_dict(cls, data):
        data = data or {}
        values = {field: check.convert_field(cls.RULES, data, field) for field in cls.RULES}
        return cls(**{k: v for k, v in values.items() if v is not None})

    @classmethod
    def validate(cls, data, prefix="links.", require_complete=True):
        return check.validate_fields(cls, data, prefix, require_complete)


class SwimlaneMode:
    PER_MARKET = "per_market"
    PICKUP_DELIVERY = "pickup_delivery"
    ALL = (PER_MARKET, PICKUP_DELIVERY)


class BoardSettings:
    """Admin console order board (console display only, features.order_board)."""

    RULES = {
        "pickup_label": (check.text, False),
        "delivery_label": (check.text, False),
        "swimlane_mode": (check.one_of(SwimlaneMode.ALL), False),
        "default_window_days": (check.whole_number(1), False),
        "show_draft_orders": (check.boolean, False),
        "show_completed_delivered": (check.boolean, False),
        "show_canceled": (check.boolean, False),
        "show_refunded": (check.boolean, False),
    }

    def __init__(self, pickup_label="Pickup", delivery_label="Home Delivery",
                 swimlane_mode=SwimlaneMode.PER_MARKET, default_window_days=60,
                 show_draft_orders=False, show_completed_delivered=True, show_canceled=False,
                 show_refunded=True):
        self.pickup_label = pickup_label
        self.delivery_label = delivery_label
        self.swimlane_mode = swimlane_mode
        self.default_window_days = default_window_days
        self.show_draft_orders = show_draft_orders
        self.show_completed_delivered = show_completed_delivered
        self.show_canceled = show_canceled
        self.show_refunded = show_refunded

    def to_dict(self):
        return {
            "pickup_label": self.pickup_label,
            "delivery_label": self.delivery_label,
            "swimlane_mode": self.swimlane_mode,
            "default_window_days": self.default_window_days,
            "show_draft_orders": self.show_draft_orders,
            "show_completed_delivered": self.show_completed_delivered,
            "show_canceled": self.show_canceled,
            "show_refunded": self.show_refunded,
        }

    @classmethod
    def from_dict(cls, data):
        data = data or {}
        values = {field: check.convert_field(cls.RULES, data, field) for field in cls.RULES}
        return cls(**{k: v for k, v in values.items() if v is not None})

    @classmethod
    def validate(cls, data, prefix="board.", require_complete=True):
        return check.validate_fields(cls, data, prefix, require_complete)


class PrepSheetSettings:
    """Admin console prep sheet (console display only, features.prep_sheet)."""

    RULES = {"default_window_days": (check.whole_number(1), False)}

    def __init__(self, default_window_days=7):
        self.default_window_days = default_window_days

    def to_dict(self):
        return {"default_window_days": self.default_window_days}

    @classmethod
    def from_dict(cls, data):
        value = check.convert_field(cls.RULES, data or {}, "default_window_days")
        return cls() if value is None else cls(default_window_days=value)

    @classmethod
    def validate(cls, data, prefix="prep_sheet.", require_complete=True):
        return check.validate_fields(cls, data, prefix, require_complete)


class MarketSettings:
    """Pre-filled values for a new market in the admin console."""

    RULES = {
        "default_type": (check.text, False),
        "default_country": (check.text, False),  # full name stored on a market, unlike locale.country
    }

    def __init__(self, default_type="seasonal", default_country="Canada"):
        self.default_type = default_type
        self.default_country = default_country

    def to_dict(self):
        return {"default_type": self.default_type, "default_country": self.default_country}

    @classmethod
    def from_dict(cls, data):
        data = data or {}
        values = {field: check.convert_field(cls.RULES, data, field) for field in cls.RULES}
        return cls(**{k: v for k, v in values.items() if v is not None})

    @classmethod
    def validate(cls, data, prefix="markets.", require_complete=True):
        return check.validate_fields(cls, data, prefix, require_complete)


class PaymentGateway:
    HELCIM = "helcim"
    SQUARE = "square"
    ALL = (HELCIM, SQUARE)


class PaymentSettings:
    """
    Non-secret payment gateway settings. The gateway tokens themselves are
    never stored here: they live in SSM Parameter Store as a SecureString per
    tenant and gateway, /nh/<env>/tenants/<tenant_id>/<gateway> (answer 2.15).
    """

    RULES = {
        "gateways": (check.list_of(check.one_of(PaymentGateway.ALL)), False),
        "square_environment": (check.one_of(("production", "sandbox")), False),
        "square_location_id": (check.optional(check.text), False),
    }

    def __init__(self, gateways=None, square_environment="production", square_location_id=None):
        self.gateways = gateways or []
        self.square_environment = square_environment
        self.square_location_id = square_location_id

    def to_dict(self):
        return check.drop_none({
            "gateways": list(self.gateways),
            "square_environment": self.square_environment,
            "square_location_id": self.square_location_id,
        })

    @classmethod
    def from_dict(cls, data):
        data = data or {}
        values = {field: check.convert_field(cls.RULES, data, field) for field in cls.RULES}
        return cls(**{k: v for k, v in values.items() if v is not None})

    @classmethod
    def validate(cls, data, prefix="payments.", require_complete=True):
        return check.validate_fields(cls, data, prefix, require_complete)


class EcomRoute:
    """One route a storefront (ecom) key may or may not call: HTTP method plus the exact Quart rule."""

    def __init__(self, method, rule):
        self.method = method
        self.rule = rule

    def key(self):
        return (self.method, self.rule)

    def to_dict(self):
        return {"method": self.method, "rule": self.rule}

    @classmethod
    def from_dict(cls, data):
        return cls(method=str(data.get("method", "")).upper(), rule=data.get("rule"))


class ApiAccessSettings:
    """
    Which routes this tenant's storefront key may call (owner request 2.12).
    Effective list = the platform default (ECOM_ALLOWED_ROUTES) + ecom_allow
    - ecom_deny, never including the platform's never-allowed routes
    (ECOM_NEVER_ALLOWED_ROUTES / _PREFIXES in src/config/config.py).
    """

    RULES = {
        "ecom_allow": (check.list_of(check.grantable_ecom_route), False),  # extra routes for this tenant
        "ecom_deny": (check.list_of(check.ecom_route), False),             # default routes turned off
    }

    def __init__(self, ecom_allow=None, ecom_deny=None):
        self.ecom_allow = typed_list(EcomRoute, ecom_allow)
        self.ecom_deny = typed_list(EcomRoute, ecom_deny)

    def ecom_routes(self, platform_default):
        """The (method, rule) set this tenant's ecom key may call."""
        from src.config.config import ecom_route_never_allowed
        routes = (set(platform_default) | {r.key() for r in self.ecom_allow}) - {r.key() for r in self.ecom_deny}
        return {r for r in routes if not ecom_route_never_allowed(*r)}

    def to_dict(self):
        return {
            "ecom_allow": [r.to_dict() for r in self.ecom_allow],
            "ecom_deny": [r.to_dict() for r in self.ecom_deny],
        }

    @classmethod
    def from_dict(cls, data):
        data = data or {}
        return cls(ecom_allow=data.get("ecom_allow") or [], ecom_deny=data.get("ecom_deny") or [])

    @classmethod
    def validate(cls, data, prefix="api_access.", require_complete=True):
        return check.validate_fields(cls, data, prefix, require_complete)


class CacheSettings:
    """
    How long this tenant's records stay in the read cache (owner requests
    2.13 / 2.14). Each TTL: seconds (0 = don't cache, max 24 h) or
    "container" (kept until the Lambda container is recycled or the entry is
    evicted). Default 60 s; per-table values fall back to `default_ttl`.

    Anything longer than 60 s needs the tenant's recorded acceptance of the
    consequences (CONSEQUENCES), given at onboarding through
    `scripts/tenant_settings.py set --accept-cache-risk "<name>"`. The
    acceptance fields can't be set from a settings file. Without an
    acceptance on record, a longer TTL is ignored and 60 s is used.
    """

    CONTAINER = check.CACHE_FOR_CONTAINER
    DEFAULT_TTL_SECONDS = 60
    TABLE_FIELDS = {"Items": "items_ttl", "Categories": "categories_ttl", "Markets": "markets_ttl"}
    TTL_FIELDS = ("default_ttl", "items_ttl", "categories_ttl", "markets_ttl")
    ACCEPTANCE_FIELDS = ("long_ttl_accepted_by", "long_ttl_accepted_at")
    CONSEQUENCES = (
        "Caching records longer than 60 seconds means:\n"
        "  - A change saved through one server instance (e.g. a new price, an item made\n"
        "    unavailable, a category or market edit) is NOT seen by the other running\n"
        "    instances until their cached copy expires: up to the TTL you chose, or for\n"
        "    \"container\", until that instance is recycled (can be hours).\n"
        "  - Changes made by scripts or imports are not seen by any running instance\n"
        "    until the cache expires.\n"
        "  - Orders are priced from cached items, so customers can be charged, and\n"
        "    shown, an old price or an item that is no longer available.\n"
        "  - Lowering the TTL later doesn't shorten entries already cached.\n"
        "The platform doesn't correct orders or refunds caused by this."
    )

    RULES = {
        "default_ttl": (check.cache_ttl, False),
        "items_ttl": (check.cache_ttl, False),
        "categories_ttl": (check.cache_ttl, False),
        "markets_ttl": (check.cache_ttl, False),
        "long_ttl_accepted_by": (check.optional(check.text), False),     # who accepted CONSEQUENCES
        "long_ttl_accepted_at": (check.optional(check.iso_datetime), False),
    }

    def __init__(self, default_ttl=DEFAULT_TTL_SECONDS, items_ttl=None, categories_ttl=None,
                 markets_ttl=None, long_ttl_accepted_by=None, long_ttl_accepted_at=None):
        self.default_ttl = default_ttl
        self.items_ttl = items_ttl
        self.categories_ttl = categories_ttl
        self.markets_ttl = markets_ttl
        self.long_ttl_accepted_by = long_ttl_accepted_by
        self.long_ttl_accepted_at = long_ttl_accepted_at

    @classmethod
    def is_long(cls, ttl):
        return ttl == cls.CONTAINER or (ttl is not None and ttl > cls.DEFAULT_TTL_SECONDS)

    def has_long_ttl(self):
        return any(self.is_long(getattr(self, f)) for f in self.TTL_FIELDS)

    def long_ttl_accepted(self):
        return bool(self.long_ttl_accepted_by and self.long_ttl_accepted_at)

    def ttls(self):
        return {f: getattr(self, f) for f in self.TTL_FIELDS}

    def ttl_for(self, base_table_name):
        """Seconds or CONTAINER for one table. A TTL over 60 s with no
        acceptance on record falls back to 60 s."""
        field = self.TABLE_FIELDS.get(base_table_name)
        value = getattr(self, field) if field else None
        value = value if value is not None else self.default_ttl
        if value is None:
            return self.DEFAULT_TTL_SECONDS
        if self.is_long(value) and not self.long_ttl_accepted():
            return self.DEFAULT_TTL_SECONDS
        return value

    def to_dict(self):
        return check.drop_none({
            "default_ttl": self.default_ttl,
            "items_ttl": self.items_ttl,
            "categories_ttl": self.categories_ttl,
            "markets_ttl": self.markets_ttl,
            "long_ttl_accepted_by": self.long_ttl_accepted_by,
            "long_ttl_accepted_at": self.long_ttl_accepted_at,
        })

    @classmethod
    def from_dict(cls, data):
        data = data or {}
        values = {field: check.convert_field(cls.RULES, data, field) for field in cls.RULES}
        return cls(**{k: v for k, v in values.items() if v is not None})

    @classmethod
    def validate(cls, data, prefix="cache.", require_complete=True):
        errors = check.validate_fields(cls, data, prefix, require_complete)
        if errors or not isinstance(data, dict):
            return errors
        settings = cls.from_dict(data)
        if settings.has_long_ttl() and not settings.long_ttl_accepted():
            errors.append(
                f"{prefix.rstrip('.')}: a TTL over {cls.DEFAULT_TTL_SECONDS} s needs the tenant's acceptance "
                "of the consequences (scripts/tenant_settings.py set --accept-cache-risk)"
            )
        return errors


class LimitSettings:
    """
    This tenant's traffic limits (Phase 6, owner answer 6.Q1), so one tenant can't crowd out the others.
    Each is a whole number (0 = no limit). New tenants get the platform defaults (config["LIMITS"]) stored here
    at creation (`fill_defaults`); a tenant created before that, with a field unset, is read with the platform
    default until `scripts/tenant_settings.py fill-defaults` stores it:
    requests per minute for the admin key (and staff sessions) and for the storefront key,
    customer/internal emails per day, staff sign-in emails per day (one-time codes, reset codes, set-password
    links: counted apart so a flood of them can't use up the customer allowance, and never blocked by it),
    and address lookups (geocoding) per day. Nominatim allows one request a second for the whole platform;
    a tenant past its daily lookups gets the same fallback as a failed lookup (its default delivery fee).
    """

    # field -> key in config["LIMITS"]
    FIELDS = {
        "admin_requests_per_minute": "ADMIN_REQUESTS_PER_MINUTE",
        "ecom_requests_per_minute": "ECOM_REQUESTS_PER_MINUTE",
        "emails_per_day": "EMAILS_PER_DAY",
        "staff_emails_per_day": "STAFF_EMAILS_PER_DAY",
        "geocodes_per_day": "GEOCODES_PER_DAY",
    }
    RULES = {name: (check.whole_number(0, 1000000), False) for name in FIELDS}

    def __init__(self, admin_requests_per_minute=None, ecom_requests_per_minute=None, emails_per_day=None,
                 staff_emails_per_day=None, geocodes_per_day=None):
        self.admin_requests_per_minute = admin_requests_per_minute
        self.ecom_requests_per_minute = ecom_requests_per_minute
        self.emails_per_day = emails_per_day
        self.staff_emails_per_day = staff_emails_per_day
        self.geocodes_per_day = geocodes_per_day

    @classmethod
    def platform_defaults(cls):
        """The platform's default for each field (config["LIMITS"]), as stored values."""
        return {name: config["LIMITS"][key] for name, key in cls.FIELDS.items()}

    def fill_defaults(self):
        """Store the platform default in every field not set yet (a value the tenant already has is kept).
        Returns the names of the fields it filled. Used when a tenant is created and by
        `scripts/tenant_settings.py fill-defaults`, so a tenant's limits are always readable in its settings."""
        filled = []
        for name, value in self.platform_defaults().items():
            if getattr(self, name) is None:
                setattr(self, name, value)
                filled.append(name)
        return filled

    def _effective(self, name):
        own = getattr(self, name)
        value = own if own is not None else config["LIMITS"][self.FIELDS[name]]
        return value or None  # 0 means unlimited

    def requests_per_minute(self, scope):
        """The limit for an api scope ("admin" or "ecom"), or None for no limit."""
        return self._effective("ecom_requests_per_minute" if scope == "ecom" else "admin_requests_per_minute")

    def emails_per_day_cap(self):
        return self._effective("emails_per_day")

    def staff_emails_per_day_cap(self):
        return self._effective("staff_emails_per_day")

    def geocodes_per_day_cap(self):
        return self._effective("geocodes_per_day")

    def to_dict(self):
        return check.drop_none({name: getattr(self, name) for name in self.FIELDS})

    @classmethod
    def from_dict(cls, data):
        data = data or {}
        return cls(**{f: check.convert_field(cls.RULES, data, f) for f in cls.RULES})

    @classmethod
    def validate(cls, data, prefix="limits.", require_complete=True):
        return check.validate_fields(cls, data, prefix, require_complete)


class TenantSettings:
    """Everything business-specific about one tenant. Embedded in `Tenant.settings`."""

    RULES = {
        "order_number_prefix": (check.order_prefix, False),  # "NH" in NH-261207-48213
    }
    SECTIONS = {
        "store": StoreSettings,
        "tax": TaxSettings,
        "delivery": DeliverySettings,
        "email": EmailSettings,
        "urls": UrlSettings,
        "branding": BrandingSettings,
        "locale": LocaleSettings,
        "features": FeatureSettings,
        "partial_payment": PartialPaymentSettings,
        "inventory": InventorySettings,
        "links": LinkSettings,
        "board": BoardSettings,
        "prep_sheet": PrepSheetSettings,
        "markets": MarketSettings,
        "payments": PaymentSettings,
        "api_access": ApiAccessSettings,
        "cache": CacheSettings,
        "limits": LimitSettings,
    }

    def __init__(self, store=None, tax=None, delivery=None, email=None, urls=None,
                 branding=None, locale=None, features=None, partial_payment=None, inventory=None, links=None,
                 board=None, prep_sheet=None, markets=None, payments=None,
                 api_access=None, cache=None, limits=None, order_number_prefix="NH"):
        self.store = store or StoreSettings()
        self.tax = tax or TaxSettings()
        self.delivery = delivery or DeliverySettings()
        self.email = email or EmailSettings()
        self.urls = urls or UrlSettings()
        self.branding = branding or BrandingSettings()
        self.locale = locale or LocaleSettings()
        self.features = features or FeatureSettings()
        self.partial_payment = partial_payment or PartialPaymentSettings()
        self.inventory = inventory or InventorySettings()
        self.links = links or LinkSettings()
        self.board = board or BoardSettings()
        self.prep_sheet = prep_sheet or PrepSheetSettings()
        self.markets = markets or MarketSettings()
        self.payments = payments or PaymentSettings()
        self.api_access = api_access or ApiAccessSettings()
        self.cache = cache or CacheSettings()
        self.limits = limits or LimitSettings()
        self.order_number_prefix = order_number_prefix

    def tax_for_destination(self, country=None, region=None):
        """
        The taxes (list of TaxComponent) on a sale delivered to `country`/`region`; an empty list
        means no tax, and None means the store's own region (pickup, an unknown destination, or the
        home region itself), read from `tax.home_components()` only when a tax is actually
        charged, so an order with nothing taxable doesn't need `tax.rate`. Raises TaxRegionError
        when the tenant doesn't ship to the destination.
        """
        from src.exceptions import TaxRegionError
        from src.business_logic.tax_regions import country_code, region_code
        home_country = country_code(self.store.address.country)
        home_region = region_code(self.store.address.state)
        dest_country = country_code(country) or home_country
        dest_region = region_code(region)
        if dest_country != home_country:
            if not (self.tax.ships_internationally and self.tax.international_no_tax_confirmed):
                raise TaxRegionError(f"This store does not ship to {country}.")
            return []
        if not dest_region or dest_region == home_region:
            return None
        listed = self.tax.region_components(dest_region)
        if listed is not None:
            return listed
        if not self.tax.regions:
            return None  # no regional table: every in-country delivery at the home rate
        raise TaxRegionError(f"This store does not ship to {region}.")

    def internal_orders_email(self):
        """Where internal order notifications go: email.orders_group, else store.email."""
        return self.email.orders_group or self.store.email

    def to_dict(self):
        return {
            "store": self.store.to_dict(),
            "tax": self.tax.to_dict(),
            "delivery": self.delivery.to_dict(),
            "email": self.email.to_dict(),
            "urls": self.urls.to_dict(),
            "branding": self.branding.to_dict(),
            "locale": self.locale.to_dict(),
            "features": self.features.to_dict(),
            "partial_payment": self.partial_payment.to_dict(),
            "inventory": self.inventory.to_dict(),
            "links": self.links.to_dict(),
            "board": self.board.to_dict(),
            "prep_sheet": self.prep_sheet.to_dict(),
            "markets": self.markets.to_dict(),
            "payments": self.payments.to_dict(),
            "api_access": self.api_access.to_dict(),
            "cache": self.cache.to_dict(),
            "limits": self.limits.to_dict(),
            "order_number_prefix": self.order_number_prefix,
        }

    @classmethod
    def from_dict(cls, data):
        data = data or {}
        return cls(
            store=StoreSettings.from_dict(data.get("store")),
            tax=TaxSettings.from_dict(data.get("tax")),
            delivery=DeliverySettings.from_dict(data.get("delivery")),
            email=EmailSettings.from_dict(data.get("email")),
            urls=UrlSettings.from_dict(data.get("urls")),
            branding=BrandingSettings.from_dict(data.get("branding")),
            locale=LocaleSettings.from_dict(data.get("locale")),
            features=FeatureSettings.from_dict(data.get("features")),
            partial_payment=PartialPaymentSettings.from_dict(data.get("partial_payment")),
            inventory=InventorySettings.from_dict(data.get("inventory")),
            links=LinkSettings.from_dict(data.get("links")),
            board=BoardSettings.from_dict(data.get("board")),
            prep_sheet=PrepSheetSettings.from_dict(data.get("prep_sheet")),
            markets=MarketSettings.from_dict(data.get("markets")),
            payments=PaymentSettings.from_dict(data.get("payments")),
            api_access=ApiAccessSettings.from_dict(data.get("api_access")),
            cache=CacheSettings.from_dict(data.get("cache")),
            limits=LimitSettings.from_dict(data.get("limits")),
            order_number_prefix=check.convert_field(cls.RULES, data, "order_number_prefix") or "NH",
        )

    @classmethod
    def validate(cls, data, require_complete=True):
        """
        Problems with a raw settings dict, as "path: problem" strings (empty
        when valid). Unknown keys are errors. With require_complete, missing
        required fields are errors too.
        """
        return check.validate_fields(cls, data, "", require_complete)
