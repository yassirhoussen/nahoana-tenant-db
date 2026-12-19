"""
The waitlist for sold-out items (feature `waitlist`).

A customer (or staff for them) joins with an email; staff run `restock-notify` once the item is back and every waiting customer whose
item or option is in stock gets one email. Deliberately small: no accounts, no unsubscribe link (one email, then the entry is spent), no
reservation of stock for the people waiting.
"""
import logging
import re
from datetime import datetime

from src.business_logic import item_logic
from src.business_logic.features import ensure_feature, feature_enabled
from src.config.config import config
from src.config.tenant_settings import current_settings
from src.dao.waitlist_dao import WaitlistDAO
from src.email_template.language import Language
from src.email_template.waitlist_restock import generate_waitlist_restock_email
from src.exceptions import Conflict, NotFound, ValidationFailed
from src.models.waitlist_entry import WaitlistEntry, WaitlistStatus
from src.services.email_service import EmailService
from src.services import metrics

logger = logging.getLogger(__name__)

MAX_WAITING_PER_ITEM = 1000
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def in_stock(item, option_id=None) -> bool:
    """Whether the item (or one option) can be ordered now: available, not deleted, and, where stock is tracked, more than zero left."""
    if not item.is_available or item.status == "deleted":
        return False
    tracking = feature_enabled("inventory")
    if option_id:
        option = item.option(option_id)
        if option is None:
            raise NotFound("Option not found")
        return not (tracking and option.track_inventory) or (option.quantity_on_hand or 0) > 0
    options = [o for o in item.options if tracking and o.track_inventory]
    return not item.options or len(options) < len(item.options) or any((o.quantity_on_hand or 0) > 0 for o in options)


def join(item_id, email, quantity=1, option_id=None, name=None):
    """Put `email` on the item's waitlist. Returns (entry, created): joining again (same item, option, email) updates the quantity."""
    ensure_feature("waitlist")
    email = (email or "").strip().lower()
    if not _EMAIL.match(email) or len(email) > 254:
        raise ValidationFailed("email must be a valid email address")
    item = item_logic.load_item(item_id)
    if in_stock(item, option_id or None):
        raise Conflict("This item is in stock: there is nothing to wait for")
    rows = WaitlistDAO.by_item(item_id)
    for row in rows:
        if row.status == WaitlistStatus.WAITING and row.email == email and (row.option_id or None) == (option_id or None):
            row.quantity, row.updated_at = quantity, datetime.now()
            row.name = name or row.name
            WaitlistDAO.save(row)
            return row, False
    if sum(1 for r in rows if r.status == WaitlistStatus.WAITING) >= MAX_WAITING_PER_ITEM:
        raise Conflict("The waitlist for this item is full")
    entry = WaitlistEntry(item_id=item_id, option_id=option_id, email=email, quantity=quantity, name=name)
    WaitlistDAO.save(entry)
    return entry, True


def entries(item_id, status=None) -> list:
    item_logic.load_item(item_id)
    return [r for r in WaitlistDAO.by_item(item_id) if not status or r.status == status]


def notify_restocked(item_id, option_id=None, dry_run=False) -> dict:
    """
    Email every waiting customer of the item (of one option when `option_id` is given) whose item or option is in stock now.
    Returns {"notified": n, "waiting": n (still sold out or not emailed), "failed": n, "dry_run": bool}. A send that fails (daily email
    cap, no sender, SES) leaves the entry waiting, so running it again later retries only those.
    """
    ensure_feature("waitlist")
    item = item_logic.load_item(item_id)
    waiting = [r for r in WaitlistDAO.by_item(item_id) if r.status == WaitlistStatus.WAITING and (not option_id or r.option_id == option_id)]
    due = [r for r in waiting if in_stock(item, r.option_id)]
    result = {"notified": 0, "waiting": len(waiting) - len(due), "failed": 0, "would_notify": len(due) if dry_run else None, "dry_run": dry_run}
    if dry_run:
        return result
    store = current_settings().store.name
    for entry in due:
        option = item.option(entry.option_id) if entry.option_id else None
        plain, html = generate_waitlist_restock_email({
            "name": entry.name, "item_name": item.name, "option_name": option.name if option else "",
            "shop_url": (current_settings().urls.shop or config.get("SHOP_CANONICAL_ORIGIN", "")).rstrip("/")})
        sent = EmailService().send_email(
            to_address=entry.email, body_text=plain, body_html=html,
            subject=Language.current().t(f"« {item.name} » est de retour — {store}", f"\"{item.name}\" is back — {store}"))
        if sent.get("success"):
            entry.status, entry.notified_at = WaitlistStatus.NOTIFIED, datetime.now()
            entry.updated_at = entry.notified_at
            WaitlistDAO.save(entry)
            result["notified"] += 1
        else:
            result["failed"] += 1
            result["waiting"] += 1
    if result["notified"]:
        metrics.emit("WaitlistNotified", result["notified"])
    return result
