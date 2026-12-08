from src.dao.base_dao import BaseDAO
from src.models.user import User

class UserDAO(BaseDAO):
    model_cls = User