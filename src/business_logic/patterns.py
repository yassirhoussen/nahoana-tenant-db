"""The compiled regular expressions the business logic matches against, grouped by the module that uses them."""
import re


# ----- market_hours ----------------------------------------------------------------------------------------

_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


# ----- user_logic ------------------------------------------------------------------------------------------

USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9._-]{3,64}$")


# ----- waitlist_logic --------------------------------------------------------------------------------------

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
