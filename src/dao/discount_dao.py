from src.dao.base_dao import BaseDAO
from src.models.discount import Discount

class DiscountDAO(BaseDAO):
    model_cls = Discount