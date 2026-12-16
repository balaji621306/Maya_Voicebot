import logging
import sys


def setup_logger(name="kapture"):
    logger = logging.getLogger(name)
    if not logger.handlers:
        logger.setLevel(logging.INFO)
        # Windows consoles default to cp1252.  Call transcripts contain Tamil,
        # Hindi, Telugu, Kannada and Malayalam text, so force UTF-8 where the
        # stream supports it and never let logging crash a webhook.
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
        handler = logging.StreamHandler(sys.stdout)
        fmt = logging.Formatter("[%(asctime)s] [%(levelname)s] %(name)s: %(message)s")
        handler.setFormatter(fmt)
        logger.addHandler(handler)
    return logger

logger = setup_logger()
