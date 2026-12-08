from src.dao.base_dao import BaseDAO
from src.models.user import User

class UserDAO(BaseDAO):
    model_cls = User
    requires_tenant = True  # tenant table: every method raises TenantNotSetError without a tenant
