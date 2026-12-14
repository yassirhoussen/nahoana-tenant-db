from datetime import datetime

from src.models.base_model import BaseModel


class UserClaim(BaseModel):
    """
    Claim on an email or username inside one tenant: `email#<lowercased>` or
    `username#<lowercased>`. Written in the same transaction as the User, with
    a condition that the claim is absent, which is what makes uniqueness atomic
    (a GSI cannot enforce it). A deleted user keeps its claims; changing an
    email or username moves the claim. See Phase 4 record 4.18.
    """

    base_table_name = "UserClaims"
    key_schema = [{"AttributeName": "claim_key", "KeyType": "HASH"}]
    attribute_definitions = [{"AttributeName": "claim_key", "AttributeType": "S"}]
    global_secondary_indexes = None
    provisioned_throughput = None

    def __init__(self, claim_key, user_id, created_at=None):
        self.tenant_id = self.current_tenant_id()
        self.claim_key = claim_key
        self.user_id = user_id
        self.created_at = created_at or datetime.now().isoformat()

    @staticmethod
    def email_key(email):
        return f"email#{(email or '').strip().lower()}"

    @staticmethod
    def username_key(username):
        return f"username#{(username or '').strip().lower()}"

    def to_dict(self):
        return {
            "claim_key": self.claim_key,
            "tenant_id": self.tenant_id,
            "user_id": self.user_id,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data):
        return cls(claim_key=data.get("claim_key"), user_id=data.get("user_id"), created_at=data.get("created_at"))
