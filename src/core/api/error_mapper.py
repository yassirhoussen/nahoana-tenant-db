"""
The app-level error mapper: one place that turns an NhBaseException raised anywhere under a route (a handler,
business logic, a before_request hook) into the standard error response.

    install_error_mapper(app)        # once, when the app is built

Server-side faults (status >= 500) are logged with the traceback; the response never carries it.
Anything that is not an NhBaseException keeps going to the app's existing 500 handler.
"""
import logging

from src.exceptions import NhBaseException
from src.core.api.response import app_error_response

logger = logging.getLogger(__name__)


def install_error_mapper(app) -> None:
    @app.errorhandler(NhBaseException)
    async def map_app_error(error):
        if error.status >= 500:
            logger.error("[app_error] %s %s", error.status, error.message, exc_info=error)
        else:
            logger.info("[app_error] %s %s", error.status, error.message)
        return await app_error_response(error)
