from src.dao.base_dao import BaseDAO
from src.models.client import Client

class ClientDAO(BaseDAO):
    model_cls = Client