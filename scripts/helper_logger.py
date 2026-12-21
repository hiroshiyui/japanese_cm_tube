#!/usr/bin/env python3
"""Logging helper for Japanese CM Tube."""

import logging

LOG_FILE = "japanese_cm_tube.log"


def get_logger(name: str = "japanese_cm_tube") -> logging.Logger:
    """Return a logger that appends UTF-8 messages to japanese_cm_tube.log."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        logger.setLevel(logging.INFO)
        handler = logging.FileHandler(LOG_FILE, mode="a", encoding="utf-8")
        formatter = logging.Formatter(
            "%(levelname).1s, [%(asctime)s] %(levelname)5s -- : %(message)s"
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    return logger
