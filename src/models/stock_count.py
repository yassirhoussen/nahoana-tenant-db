from datetime import datetime

from src.models.base_model import BaseModel
from src.models.constants import CountDecision
from src.utils import utils
from src.utils.model_fields import typed_list
from src.utils.utils import safe_int


def _when(value):
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return value


def _iso(value):
    return utils.dt_to_iso(value) if isinstance(value, datetime) else value


class StockCountLine(BaseModel):
    """
    One option as counted. `expected` is what the system held at the moment of the count; `variance` = counted - expected. A line with a
    variance is open until a signed-in person decides what it was (`decision`), which writes the matching stock movement (`movement_id`).
    """
    base_table_name = "StockCountLines"
    key_schema = [{"AttributeName": "option_id", "KeyType": "HASH"}]

    def __init__(self, item_id=None, option_id=None, item_name=None, option_name=None, expected=0, counted=0, variance=None,
                 decision=None, decision_note=None, resolved_by=None, resolved_at=None, movement_id=None):
        self.item_id = item_id
        self.option_id = option_id
        self.item_name = item_name
        self.option_name = option_name
        self.expected = safe_int(expected)
        self.counted = safe_int(counted)
        self.variance = safe_int(variance) if variance is not None else self.counted - self.expected
        self.decision = decision or None
        self.decision_note = decision_note or None
        self.resolved_by = resolved_by or None
        self.resolved_at = resolved_at or None
        self.movement_id = movement_id or None

    @property
    def is_open(self) -> bool:
        """A discrepancy nobody has signed off yet."""
        return self.variance != 0 and not self.decision

    def to_dict(self):
        return {
            "item_id": self.item_id, "option_id": self.option_id, "item_name": self.item_name, "option_name": self.option_name,
            "expected": self.expected, "counted": self.counted, "variance": self.variance,
            "decision": self.decision, "decision_note": self.decision_note, "resolved_by": self.resolved_by,
            "resolved_at": _iso(self.resolved_at), "movement_id": self.movement_id,
        }

    @classmethod
    def from_dict(cls, data):
        return cls(item_id=data.get("item_id"), option_id=data.get("option_id"), item_name=data.get("item_name"),
                   option_name=data.get("option_name"), expected=data.get("expected", 0), counted=data.get("counted", 0),
                   variance=data.get("variance"), decision=data.get("decision"), decision_note=data.get("decision_note"),
                   resolved_by=data.get("resolved_by"), resolved_at=_when(data.get("resolved_at")), movement_id=data.get("movement_id"))


class StockCount(BaseModel):
    """
    A physical stock-take (features.inventory): who counted (`counted_by`), when the counting was done (`counted_at`), what they found per
    option and every discrepancy against the system's figure. A discrepancy is signed off line by line with a decision; the count is `open`
    until each one is, then `closed`. Append-only in spirit: the counted figures never change after the count is recorded.
    """
    base_table_name = "StockCounts"
    key_schema = [{"AttributeName": "count_id", "KeyType": "HASH"}]
    attribute_definitions = [{"AttributeName": "count_id", "AttributeType": "S"}]
    global_secondary_indexes = None
    provisioned_throughput = None

    OPEN, CLOSED = "open", "closed"

    def __init__(self, count_id=None, note=None, counted_by=None, counted_at=None, lines=None, closed_at=None,
                 created_at=None, updated_at=None):
        # Owning tenant: always the request's tenant, never a payload value.
        self.tenant_id = self.current_tenant_id()
        self.count_id = count_id or self.generate_object_id()
        self.note = note or None
        self.counted_by = counted_by
        self.counted_at = counted_at or datetime.now()
        self.lines = lines
        self.closed_at = closed_at or None
        self.created_at = created_at or datetime.now()          # when it was recorded (counted_at may be earlier)
        self.updated_at = updated_at or self.created_at

    @property
    def lines(self):
        return self._lines

    @lines.setter
    def lines(self, value):
        self._lines = typed_list(StockCountLine, value)

    @property
    def status(self) -> str:
        return self.OPEN if any(line.is_open for line in self._lines) else self.CLOSED

    @property
    def open_lines(self) -> int:
        return sum(1 for line in self._lines if line.is_open)

    def to_dict(self):
        return {
            "count_id": self.count_id, "tenant_id": self.tenant_id, "note": self.note, "status": self.status,
            "counted_by": self.counted_by, "counted_at": _iso(self.counted_at), "closed_at": _iso(self.closed_at),
            "lines": [line.to_dict() for line in self._lines],
            "lines_counted": len(self._lines), "lines_with_variance": sum(1 for line in self._lines if line.variance != 0),
            "lines_open": self.open_lines,
            "created_at": _iso(self.created_at), "updated_at": _iso(self.updated_at),
        }

    @classmethod
    def from_dict(cls, data):
        return cls(count_id=data.get("count_id"), note=data.get("note"), counted_by=data.get("counted_by"),
                   counted_at=_when(data.get("counted_at")), lines=data.get("lines") or [], closed_at=_when(data.get("closed_at")),
                   created_at=_when(data.get("created_at")), updated_at=_when(data.get("updated_at")))
