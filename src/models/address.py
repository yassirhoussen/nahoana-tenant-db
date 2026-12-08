from src.models.base_model import BaseModel


class Address(BaseModel):
    base_table_name = "Address"

    def __init__(
        self,
        street_name,
        civic_number,
        town,
        postal_code,
        province,
        address_id=None,
        latitude=None,
        longitude=None,
        country="Canada",
        geocode_source=None,
    ):
        self.address_id = address_id or self.generate_object_id()
        self.street_name = street_name
        self.civic_number = civic_number
        self.town = town
        self.postal_code = postal_code
        self.province = province
        self.latitude = latitude
        self.longitude = longitude
        self.country = country
        self.geocode_source = geocode_source  # "nominatim" | "payload" | None

    def to_dict(self):
        return {
            "address_id": self.address_id,
            "street_name": self.street_name,
            "civic_number": self.civic_number,
            "town": self.town,
            "postal_code": self.postal_code,
            "province": self.province,
            "country": self.country,
            "latitude": self.latitude if self.latitude is not None else "",
            "longitude": self.longitude if self.longitude is not None else "",
            "geocode_source": self.geocode_source or "",
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            address_id=data.get("address_id", cls.generate_object_id()),
            street_name=data.get("street_name"),
            civic_number=data.get("civic_number"),
            town=data.get("town"),
            postal_code=data.get("postal_code"),
            province=data.get("province"),  # no default: tenants aren't all in NB
            latitude=data.get("latitude", None),
            longitude=data.get("longitude", None),
            country=data.get("country", "Canada"),
            geocode_source=data.get("geocode_source", None),
        )
