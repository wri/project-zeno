"""Tests assert on log records with ``structlog.testing.capture_logs``.

The app configures structlog with ``cache_logger_on_first_use=True``, so a
module logger keeps the processor list it had when it first logged.
``capture_logs`` swaps the processors inside that same list (as it does in
the structlog the repo pins, 25.x), so it still sees the records of a logger
that has already logged. There is no need to swap a module's ``logger`` for a recorder.

If this test fails, ``capture_logs`` misses cached loggers: check for a
structlog downgrade, or for code that calls ``structlog.configure`` with a
new processor list after the loggers were first used.
"""

import structlog

from src.shared.logging_config import get_logger


def test_capture_sees_a_logger_that_has_already_logged():
    logger = get_logger("tests.log_capture_probe")
    logger.info("log_capture_probe_before")

    with structlog.testing.capture_logs() as logs:
        logger.warning("log_capture_probe", field=1)

    assert logs == [
        {"event": "log_capture_probe", "field": 1, "log_level": "warning"}
    ]
