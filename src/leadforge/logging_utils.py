"""Logging setup: human-readable console output plus an optional JSONL run log."""

from __future__ import annotations

import json
import logging
import logging.handlers
from pathlib import Path


class JsonFormatter(logging.Formatter):
    """Minimal structured formatter, one JSON object per line."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(
    level: str = "INFO",
    verbose: bool = False,
    json_logs: bool = False,
    log_file: Path | None = None,
    quiet: bool = False,
) -> logging.Logger:
    """Configure the root logger and return the ``leadforge`` logger.

    ``quiet`` suppresses console output (the JSONL file still gets everything),
    which keeps CI logs clean.
    """
    logger = logging.getLogger("leadforge")
    logger.setLevel(logging.DEBUG if verbose else getattr(logging, level.upper(), logging.INFO))
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    if not quiet:
        if json_logs:
            console: logging.Handler = logging.StreamHandler()
            console.setFormatter(JsonFormatter())
        else:
            from rich.logging import RichHandler

            console = RichHandler(rich_tracebacks=True, show_path=False, markup=False)
            console.setFormatter(logging.Formatter("%(message)s"))
        console.setLevel(logging.DEBUG if verbose else logging.INFO)
        logger.addHandler(console)

    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        file_handler.setFormatter(JsonFormatter())
        file_handler.setLevel(logging.DEBUG)
        logger.addHandler(file_handler)

    if not logger.handlers:  # nothing enabled at all, keep it silent but valid
        logger.addHandler(logging.NullHandler())
    return logger
