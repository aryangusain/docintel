"""Logging for the ``app.*`` loggers only.

uvicorn configures only its own loggers and leaves the root at WARNING with no handler, so
without this the app's INFO lines are dropped. Third-party loggers stay at WARNING: their
INFO/DEBUG output could include URLs, headers or question text.
"""

import logging

_HANDLER_NAME = "docintel-app"
FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"


def configure_logging(level: str) -> None:
    """Idempotent: calling it again replaces the handler, so each line is written once."""
    app_logger = logging.getLogger("app")
    for handler in [h for h in app_logger.handlers if h.get_name() == _HANDLER_NAME]:
        app_logger.removeHandler(handler)
    handler = logging.StreamHandler()  # stderr, like uvicorn's own lines
    handler.set_name(_HANDLER_NAME)
    handler.setFormatter(logging.Formatter(FORMAT))
    app_logger.addHandler(handler)
    app_logger.setLevel(level)
    # Propagation stays on so pytest's caplog still sees records; the root has no handler
    # under uvicorn's default config, so nothing is printed twice.
