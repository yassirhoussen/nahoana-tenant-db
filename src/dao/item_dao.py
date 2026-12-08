from src.dao.base_dao import BaseDAO
from src.models.item import Item


class ItemDAO(BaseDAO):
    model_cls = Item
    cacheable = True
