"""
Format checks for request values (moved out of src/models/customer/client.py).
Return True/False; callers decide the error.
"""
import re

EMAIL_RE = re.compile(r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$")
PHONE_RE = re.compile(r"^\+?[1-9]\d{1,14}$")  # E.164-style: optional +, 2-15 digits


def is_valid_email(email):
    return isinstance(email, str) and bool(EMAIL_RE.match(email))


def is_valid_phone_number(phone_number):
    return isinstance(phone_number, str) and bool(PHONE_RE.match(phone_number))
