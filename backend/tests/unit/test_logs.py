"""App logs reach stderr under uvicorn's default logging config. No caplog: it sets levels."""

import logging
import logging.config
import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from uvicorn.config import LOGGING_CONFIG

import app.main as main_module
from app.core.config import Settings
from app.core.logs import configure_logging

LINE = re.compile(
    r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3} INFO app\.retrieval\.hybrid retrieval mode=rrf$"
)


@pytest.fixture(autouse=True)
def restore_app_logger() -> Iterator[None]:
    app_logger = logging.getLogger("app")
    handlers, level = list(app_logger.handlers), app_logger.level
    yield
    app_logger.handlers[:] = handlers
    app_logger.setLevel(level)


def lines(capsys: pytest.CaptureFixture[str]) -> list[str]:
    return [line for line in capsys.readouterr().err.splitlines() if line.strip()]


def test_startup_enables_app_info_once_with_time_level_and_name(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    logging.config.dictConfig(LOGGING_CONFIG)  # what `uvicorn app.main:app` applies first
    settings = Settings(_env_file=None)  # type: ignore[call-arg]  # LOG_LEVEL default INFO
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    with TestClient(main_module.create_app()):
        pass
    with TestClient(main_module.create_app()):  # a second startup must not add a second handler
        capsys.readouterr()
        logging.getLogger("app.retrieval.hybrid").info("retrieval mode=rrf")
        logging.getLogger("app.retrieval.hybrid").debug("debug detail")
        logging.getLogger("httpx").info("GET https://example.test/?q=private-question")
        logging.getLogger("fastembed").info("third-party info")
        got = lines(capsys)
    assert len(got) == 1, got
    assert LINE.match(got[0]), got[0]


def test_log_level_setting_is_applied(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("WARNING")
    log = logging.getLogger("app.retrieval.hybrid")
    log.info("hidden at WARNING")
    log.warning("shown")
    got = lines(capsys)
    assert len(got) == 1 and got[0].endswith(" WARNING app.retrieval.hybrid shown")


def test_third_party_loggers_stay_at_warning() -> None:
    configure_logging("DEBUG")
    for name in ("httpx", "httpcore", "google_genai", "fastembed", "psycopg", ""):
        assert not logging.getLogger(name).isEnabledFor(logging.INFO), name
