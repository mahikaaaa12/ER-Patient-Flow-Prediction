import logging
import sys
from app.core.config import settings
from app.core.error_handling import RequestIdLogFilter


def setup_logging() -> None:
    """Configures structured logging with request correlation ID filter."""
    log_level = getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO)
    logging.basicConfig(
        level=log_level,
        format="%(asctime)s [%(levelname)s] [req:%(request_id)s] %(name)s - %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout)
        ]
    )
    req_filter = RequestIdLogFilter()
    root = logging.getLogger()
    root.addFilter(req_filter)
    for h in root.handlers:
        h.addFilter(req_filter)
