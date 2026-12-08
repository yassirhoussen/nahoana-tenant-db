"""
Customer-supplied text is escaped in email HTML and left raw in plain text
(Phase 2 record 2.D20).

Pure rendering, no AWS. Run directly:

    python3 tests/test_email_escaping.py

Every template gets the same hostile value in every text field it shows.
The HTML must never contain it raw, must contain its escaped form, and the
plain-text body must contain it unchanged.
"""
import os
import sys

sys.path.insert(0, ".")
os.environ.setdefault("TABLE_PREFIX", "nh_test_")

from src.email_template.OTP import generate_otp_email  # noqa: E402
from src.email_template.customer_payment_receipt import generate_customer_payment_receipt_email  # noqa: E402
from src.email_template.inquiry_confirmation import generate_inquiry_confirmation_email  # noqa: E402
from src.email_template.inquiry_internal import generate_inquiry_internal_email  # noqa: E402
from src.email_template.order_confirmation import generate_order_confirmation_email  # noqa: E402
from src.email_template.order_payment_received import generate_order_payment_received_email  # noqa: E402
from src.email_template.order_updated import generate_order_update_email  # noqa: E402
from src.email_template.password_changed import generate_password_changed_email  # noqa: E402
from src.email_template.password_reset import generate_password_reset_email  # noqa: E402
from src.email_template.password_reset_link import generate_password_reset_link_email  # noqa: E402

EVIL = '<script>alert("x")</script> & Co'
ESCAPED = "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; Co"
RAW_MARKERS = ("<script", 'alert("x")')

BRANDING = {
    "name": "Bea's <Bakery> & Co",
    "contact_email": "hello@bea.test",
    "phone": "506-555-0100",
    "website": "https://bea.test",
    "footer_address": "1 Main St",
    "logo_url": 'https://cdn.bea.test/logo.png?a=1&b="2"',
    "primary_color": "#112233",
    "light_color": "#f0f0f0",
    "background_color": "#ffffff",
}


def order_data():
    address = {"civic_number": "1", "street_name": EVIL, "town": "Moncton", "province": "NB", "postal_code": "E1A 1A1"}
    item = {
        "item_id": "items_1", "name": EVIL, "option_name": EVIL, "quantity": 2,
        "unit_price": "5.00", "subtotal": "10.00", "discounted_subtotal": "10.00", "is_taxable": True,
        "customizations": [{"group_name": EVIL, "summary": EVIL}],
    }
    order = {
        "order_id": "orders_1", "order_number": "AA-261207-00001", "status": "Placed",
        "delivery_method": "Delivery", "delivery_date": "2026-12-24", "delivery_note": EVIL,
        "delivery_address": address, "source": "ecommerce", "created_at": "2026-12-07T10:00:00",
    }
    client = {"first_name": EVIL, "last_name": EVIL, "email": "x@bea.test", "phone_number": EVIL}
    invoice = {
        "invoice_id": "invoices_1", "invoice_number": "AA-261207-00002", "status": "Paid",
        "items": [item], "discounted_subtotal": "10.00", "discount_total": "0.00", "tax": "1.50",
        "charge_type": EVIL, "charge_amount": "1.00", "total_before_charge": "11.50", "total": "11.50",
    }
    payment = {
        "payment_id": "payments_1", "payment_type": "Credit Card", "payment_source": "Helcim",
        "payment_method": "Online", "payment_stage": "Full", "total": "12.50",
        "transaction_number": EVIL, "notes": EVIL, "payment_datetime": "2026-12-07T10:05:00",
    }
    summary = {"items": [item], "total_after_charge": "11.50", "tax": "1.50", "discount_total": "0.00", "tip_amount": "0.00"}
    return {
        "order": order, "client": client, "invoice": invoice, "payment": payment, "summary": summary,
        "order_url": 'https://shop.bea.test/o/1?t=a&x="y"', "branding": BRANDING,
    }


def assert_escaped(name, plain, html, expect_evil_in_plain=True):
    for marker in RAW_MARKERS:
        assert marker not in html, f"{name}: raw {marker!r} in HTML"
    assert ESCAPED in html, f"{name}: escaped text missing from HTML"
    assert "<Bakery>" not in html, f"{name}: brand name not escaped in HTML"
    if "Bakery" in html:
        assert "Bea&#x27;s &lt;Bakery&gt; &amp; Co" in html, f"{name}: brand name not escaped in HTML"
    if expect_evil_in_plain:
        assert EVIL in plain, f"{name}: plain text should keep the value as typed"
    print(f"PASS {name}")


def check_templates():
    d = order_data()
    inquiry = {
        "first_name": EVIL, "last_name": EVIL, "email": "x@bea.test", "message": EVIL, "subject": EVIL,
        "phone": EVIL, "expected_date": EVIL, "expected_location": EVIL, "branding": BRANDING,
    }
    assert_escaped("inquiry_internal", *generate_inquiry_internal_email(inquiry))
    assert_escaped("inquiry_confirmation", *generate_inquiry_confirmation_email(inquiry))

    for name, fn in (("order_confirmation", generate_order_confirmation_email),
                     ("order_updated", generate_order_update_email)):
        plain, html = fn(d)
        assert_escaped(name, plain, html)
        assert 'href="https://shop.bea.test/o/1?t=a&amp;x=&quot;y&quot;"' in html, f"{name}: order_url href not escaped"
        assert 'src="https://cdn.bea.test/logo.png?a=1&amp;b=&quot;2&quot;"' in html, f"{name}: logo src not escaped"

    for stage in ("Full", "Partial"):
        plain, html = generate_customer_payment_receipt_email({**d, "payment_stage": stage, "balance_due": "5.00"})
        assert_escaped(f"customer_payment_receipt ({stage})", plain, html)
    assert_escaped("order_payment_received", *generate_order_payment_received_email(d))

    user = {"first_name": EVIL, "branding": BRANDING}
    assert_escaped("password_changed", *generate_password_changed_email(user))
    link = 'https://admin.bea.test/?email=a%40b.test&reset_code=1"><script>'
    plain, html = generate_password_reset_link_email({**user, "reset_link": link})
    assert_escaped("password_reset_link", plain, html)
    assert link in plain and 'href="https://admin.bea.test/?email=a%40b.test&amp;reset_code=1&quot;&gt;' in html

    plain, html = generate_password_reset_email({**user, "reset_code": "abc-123"})
    assert_escaped("password_reset", plain, html)
    assert "abc-123" in plain and "abc-123" in html

    plain, html = generate_otp_email({**user, "otp": "042917"})
    assert_escaped("OTP", plain, html)
    assert "042917" in plain and "042917" in html


if __name__ == "__main__":
    check_templates()
    print("\nAll email escaping checks passed.")
