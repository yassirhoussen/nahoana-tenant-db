"""
Password rules (Phase 4 record 4.Q10). Enforced by nahoana-tenant-db wherever a
password is set (reset-password, update-password); nahoana-tenant-admin shows
the same rules in its forms for early feedback, but this is the authority.

Proposed defaults, in config["STAFF_AUTH"]: 12-128 characters, no composition
rules, not equal to the username or email, not a very common password.
"""
from src.config.config import config

REASON_TOO_SHORT = "too_short"
REASON_TOO_LONG = "too_long"
REASON_COMMON = "common"
REASON_SAME_AS_USERNAME = "same_as_username"
REASON_SAME_AS_EMAIL = "same_as_email"
REASON_SAME_AS_CURRENT = "same_as_current"  # update-password only; no history is kept

ALL_REASONS = (REASON_TOO_SHORT, REASON_TOO_LONG, REASON_COMMON, REASON_SAME_AS_USERNAME,
               REASON_SAME_AS_EMAIL, REASON_SAME_AS_CURRENT)

# A short list of the most common passwords that still meet a length of 12 or
# more, lowercase. Not exhaustive: a stronger list can replace it without
# changing callers.
COMMON_PASSWORDS = frozenset({
    "password1234", "password12345", "123456789012", "1234567890123", "qwertyuiop12",
    "qwertyuiop123", "iloveyou1234", "letmein12345", "welcome12345", "admin1234567",
    "administrator", "changeme1234", "changemenow1", "passwordpassword", "password123456",
    "1q2w3e4r5t6y", "abcdefghijkl", "abc123456789", "111111111111", "000000000000",
    "aaaaaaaaaaaa", "football1234", "baseball1234", "trustno1trustno1", "monkey123456",
    "dragon123456", "sunshine1234", "princess1234", "superman1234", "whatever1234",
    "passw0rd1234", "p@ssw0rd1234", "p@ssword1234", "welcome123456", "qazwsxedcrfv",
    "zaq12wsxcde3", "1qaz2wsx3edc", "myspace123456", "starwars1234", "masterkey1234",
})


def check_password(password, username=None, email=None):
    """The list of rule codes a password breaks (empty list = acceptable)."""
    cfg = config["STAFF_AUTH"]
    if not isinstance(password, str):
        return [REASON_TOO_SHORT]
    reasons = []
    if len(password) < cfg["PASSWORD_MIN_LENGTH"]:
        reasons.append(REASON_TOO_SHORT)
    if len(password) > cfg["PASSWORD_MAX_LENGTH"]:
        reasons.append(REASON_TOO_LONG)
    lowered = password.strip().lower()
    if lowered in COMMON_PASSWORDS:
        reasons.append(REASON_COMMON)
    if username and lowered == str(username).strip().lower():
        reasons.append(REASON_SAME_AS_USERNAME)
    if email and lowered == str(email).strip().lower():
        reasons.append(REASON_SAME_AS_EMAIL)
    return reasons


def rules():
    """The numbers and reason codes, for GET /api/users/password-rules (pre-login forms read these)."""
    cfg = config["STAFF_AUTH"]
    return {
        "min_length": cfg["PASSWORD_MIN_LENGTH"],
        "max_length": cfg["PASSWORD_MAX_LENGTH"],
        "reasons": list(ALL_REASONS),
    }
