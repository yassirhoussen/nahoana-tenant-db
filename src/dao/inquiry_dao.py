from src.dao.base_dao import BaseDAO
from src.models.inquiry import Inquiry


class InquiryDAO(BaseDAO):
    model_cls = Inquiry
