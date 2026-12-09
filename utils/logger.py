"""Central logging configuration with daily file rotation and Streamlit rerun safety."""

import logging
import sys
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

_REPO_LOG_DIR = Path(__file__).parent.parent / "logs"
_ON_READONLY_MOUNT = "/mount" in str(Path(__file__).parent)
LOG_DIR = Path("/tmp/rbi_rag_logs") if _ON_READONLY_MOUNT else _REPO_LOG_DIR
LOG_FILE = LOG_DIR / "rbi_rag.log"

_NOISY_LOGGERS = ("httpx", "httpx2", "qdrant_client", "google_genai.models")


def setup_logging(level: str = "INFO") -> None:
    fmt = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))

    if not any(getattr(h, "_rbi_rag_console", False) for h in root.handlers) and not root.handlers:
        console = logging.StreamHandler(sys.stdout)
        console.setFormatter(fmt)
        console._rbi_rag_console = True
        root.addHandler(console)

    if not any(getattr(h, "_rbi_rag_file", False) for h in root.handlers):
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            file_h = TimedRotatingFileHandler(
                LOG_FILE, when="midnight", backupCount=7, encoding="utf-8"
            )
            file_h.setFormatter(fmt)
            file_h._rbi_rag_file = True
            root.addHandler(file_h)
        except OSError:
            pass

    for name in _NOISY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
