"""
The instalment schedule of a partial-payment order (docs/PARTIAL_PAYMENT_SCHEDULE_REQUEST.md, built in this repo).

The tenant's `settings.partial_payment.schedule` is a list of percentages summing to 100 (default 30, 30, 40). This
module turns it into amounts for one invoice and says where the payer stands. Nothing is stored: the schedule is derived
on every read from the invoice total and what has been paid (`total - balance_due`), so it can never drift.

An instalment is met when the amount paid so far reaches its *cumulative* target (the percentages added up, the last one
being the whole total), so a payer who pays more than the next instalment, or in uneven amounts, is placed correctly
instead of by counting payments. Cents: each target is rounded to cents from the total, so the last instalment absorbs
any rounding.

Due dates (tenant feature `payment_due_dates`, which needs `partial_payment`): each instalment may carry an *estimated* due date, set by
`partial_payment.due_days_before` (one entry per instalment: "order" = the day the order was placed, a number = that many days before the
order's delivery or pick-up date, never earlier than the day it was placed). An unpaid instalment whose due date is before the tenant's
today is `overdue`. Nothing is stored and nothing is sent: a reminder job reads these fields (docs/FUTURE_RELEASES.md).
"""
from datetime import date, timedelta
from decimal import Decimal

from src.config.tenant_settings import current_settings
from src.utils.tenant_time import tenant_today
from src.utils.utils import decimal_2_places
from src.core.base_logic import BaseLogic
from src.business_logic.tenant.features import Features
from src.business_logic.constants import PAID, PARTIAL, NEXT, UPCOMING, _HUNDRED


class PaymentSchedule(BaseLogic):
    """The instalment schedule of a partial-payment order (docs/PARTIAL_PAYMENT_SCHEDULE_REQUEST.md, built in this repo)."""

    @classmethod
    def _money(cls, value) -> str:
        return str(decimal_2_places(Decimal(str(value))))

    @classmethod
    def _percent(cls, value) -> str:
        return str(Decimal(str(value)).normalize()) if Decimal(str(value)) % 1 else str(int(Decimal(str(value))))

    @classmethod
    def _day(cls, value):
        """A date from an ISO date or date-time string (or a date), else None."""
        if isinstance(value, date):
            return value if not hasattr(value, "date") else value.date()
        try:
            return date.fromisoformat(str(value)[:10]) if value else None
        except ValueError:
            return None

    @classmethod
    def due_date(cls, offset, event, placed):
        """(due date, basis) of one instalment: "order" is the placing day; a number of days is counted back from the delivery / pick-up day."""
        if offset == "order":
            return placed, "order"
        if event is None:
            return None, "no_delivery_date"
        return max(event - timedelta(days=int(offset)), placed), "delivery_date"

    @classmethod
    def _offset(cls, offsets, index):
        """The entry for instalment `index`; a list that is shorter than the schedule repeats its last entry."""
        return offsets[min(index, len(offsets) - 1)]

    @classmethod
    def compute(cls, total, balance_due, schedule, min_deposit_percent=0, prep_gate_percent=0, dates=None) -> dict:
        """
        The schedule for one invoice: pure arithmetic, no I/O. `dates` (optional) is {"offsets": due_days_before, "event": the delivery or
        pick-up date or None, "placed": the day the order was placed, "today": the tenant's today}: each instalment then gets due_date,
        due_basis, overdue_from, overdue and days_overdue, and the answer gets overdue and overdue_amount.
        """
        total = decimal_2_places(Decimal(str(total or 0)))
        balance = max(decimal_2_places(Decimal(str(balance_due or 0))), Decimal(0))
        paid = min(max(total - balance, Decimal(0)), total)
        percents = [Decimal(str(p)) for p in schedule] or [_HUNDRED]
        instalments, running, previous, next_found = [], Decimal(0), Decimal(0), None
        for number, percent in enumerate(percents, start=1):
            running += percent
            target = total if number == len(percents) else decimal_2_places(total * running / _HUNDRED)
            if paid >= target:
                status = PAID
            elif next_found is None:
                status = PARTIAL if paid > previous else NEXT
                next_found = {"number": number, "amount_due": cls._money(target - paid)}
            else:
                status = UPCOMING
            row = {"number": number, "percent": cls._percent(percent), "amount": cls._money(target - previous),
                   "due_cumulative": cls._money(target), "status": status}
            if dates is not None:
                due, basis = cls.due_date(cls._offset(dates["offsets"], number - 1), dates["event"], dates["placed"])
                late = status != PAID and due is not None and due < dates["today"]
                row.update(due_date=due.isoformat() if due else None, due_basis=basis,
                           overdue_from=(due + timedelta(days=1)).isoformat() if due else None,
                           overdue=late, days_overdue=(dates["today"] - due).days if late else 0)
            instalments.append(row)
            previous = target
        paid_percent = decimal_2_places(paid * _HUNDRED / total) if total > 0 else Decimal(0)
        gate = Decimal(str(prep_gate_percent or 0))
        answer = {
            "total": cls._money(total), "paid": cls._money(paid), "balance_due": cls._money(balance), "paid_percent": str(paid_percent),
            "instalments": instalments, "next": next_found,
            "minimum_deposit": cls._money(total * Decimal(str(min_deposit_percent or 0)) / _HUNDRED) if paid == 0 else "0.00",
            "prep_gate": {"percent": str(gate.normalize() if gate % 1 else int(gate)), "met": paid_percent >= gate},
        }
        if dates is not None:
            late = [i for i in instalments if i["overdue"]]
            # What should have been paid by now and is not: up to the last overdue instalment's running target.
            answer["overdue"] = bool(late)
            answer["overdue_amount"] = cls._money(Decimal(late[-1]["due_cumulative"]) - paid) if late else "0.00"
            if answer["next"]:
                row = instalments[answer["next"]["number"] - 1]
                answer["next"].update({k: row[k] for k in ("due_date", "overdue", "days_overdue")})
        return answer

    @classmethod
    def for_invoice(cls, invoice_dict, order) -> dict | None:
        """The schedule of an invoice read, or None when the tenant has partial payment off or the order does not allow it."""
        if order is None or not getattr(order, "allow_partial_payment", False) or not Features.feature_enabled("partial_payment"):
            return None
        rules = current_settings().partial_payment
        dates = None
        if Features.feature_enabled("payment_due_dates"):
            dates = {"offsets": rules.due_days_before, "event": cls._day(getattr(order, "delivery_date", None)),
                     "placed": cls._day(getattr(order, "created_at", None)) or tenant_today(), "today": tenant_today()}
        return cls.compute(invoice_dict.get("total"), invoice_dict.get("balance_due"), rules.schedule,
                       rules.min_deposit_percent, rules.prep_gate_percent, dates)

    @classmethod
    def paid_percent(cls, invoice_dict) -> Decimal:
        """Share of the invoice paid so far (0 to 100), for the preparation gate."""
        total = Decimal(str(invoice_dict.get("total") or 0))
        if total <= 0:
            return Decimal(100)
        paid = max(total - Decimal(str(invoice_dict.get("balance_due") or 0)), Decimal(0))
        return paid * _HUNDRED / total
