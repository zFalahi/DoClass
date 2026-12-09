"""Safe logging: document content is never logged, and every log line passes
through the redaction filter as a second line of defence."""

from __future__ import annotations

import logging
from pathlib import Path

from .rules import RuleEngine

LOGGER_NAME = "docclass"


class RedactingFilter(logging.Filter):
    def __init__(self, engine: RuleEngine):
        super().__init__()
        self.engine = engine

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001
            return True
        record.msg = self.engine.redact(message)
        record.args = ()
        return True


def setup_run_logging(log_path: Path, level: str, engine: RuleEngine) -> logging.Handler:
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    log_path.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(log_path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    handler.addFilter(RedactingFilter(engine))
    logger.addHandler(handler)
    return handler


def close_handler(handler: logging.Handler) -> None:
    logging.getLogger(LOGGER_NAME).removeHandler(handler)
    handler.close()
