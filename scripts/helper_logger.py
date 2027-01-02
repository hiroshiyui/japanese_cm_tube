#!/usr/bin/env python3
"""Logging helper for Japanese CM Tube."""

import logging
import re

LOG_FILE = "japanese_cm_tube.log"
# YouTube API errors quote the request URL, which contains the API key.
SECRET_PATTERN = re.compile(
    r"\b(key|access_token|refresh_token|client_secret)=[^&\s\"'<>]+", re.IGNORECASE
)


def redact_secrets(text: str) -> str:
    """Replace secret values in URLs with REDACTED."""
    return SECRET_PATTERN.sub(r"\1=REDACTED", text)


class RedactingFormatter(logging.Formatter):
    """Formatter that keeps secrets out of the log, including in tracebacks."""

    def format(self, record: logging.LogRecord) -> str:
        return redact_secrets(super().format(record))


def get_logger(name: str = "japanese_cm_tube") -> logging.Logger:
    """Return a logger that appends UTF-8 messages to japanese_cm_tube.log."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        logger.setLevel(logging.INFO)
        handler = logging.FileHandler(LOG_FILE, mode="a", encoding="utf-8")
        formatter = RedactingFormatter(
            "%(levelname).1s, [%(asctime)s] %(levelname)5s -- : %(message)s"
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    return logger
