"""
Is a tenant's customer-mail sender a verified SES identity? Shared by `scripts/provision_tenant.py` (a new tenant is
refused until its sender is verified) and `scripts/tenant_settings.py verify-sender`.

Customer mail never leaves from the platform's shared sender (owner rule, 2026-12-22), so every tenant needs its own
`email.sender`, added to SES and verified before the tenant exists.
"""
from src.config.config import config


def sender_status(sender):
    """({identity: SES status}, verified) for the sender address and its domain: verified when either is `Success`."""
    import boto3

    domain = sender.split("@", 1)[1]
    ses = boto3.client("ses", region_name=config.get("AWS_REGION", "ca-central-1"))
    attrs = ses.get_identity_verification_attributes(Identities=[sender, domain])["VerificationAttributes"]
    statuses = {identity: attrs.get(identity, {}).get("VerificationStatus", "NotFound") for identity in (sender, domain)}
    return statuses, "Success" in statuses.values()
