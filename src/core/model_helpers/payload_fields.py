"""Helpers for routes that accept only an explicit list of payload fields."""


def split_fields(data, allowed):
    """
    Split a payload into (accepted, rejected_names).

    accepted: {name: value} for the keys in `allowed`.
    rejected_names: sorted names of every other key, so a route can refuse a
    payload that tries to set a field it must not (for example a role sent to
    the status route) instead of copying it onto a record.
    """
    allowed = set(allowed)
    accepted = {k: v for k, v in data.items() if k in allowed}
    rejected = sorted(k for k in data if k not in allowed)
    return accepted, rejected
