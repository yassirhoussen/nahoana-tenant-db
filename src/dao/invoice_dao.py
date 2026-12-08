from src.dao.base_dao import BaseDAO
from src.models.invoice import Invoice

class InvoiceDAO(BaseDAO):
    model_cls = Invoice