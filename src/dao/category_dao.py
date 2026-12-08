from src.dao.base_dao import BaseDAO
from src.models.category import Category


class CategoryDAO(BaseDAO):
    model_cls = Category
    cacheable = True
