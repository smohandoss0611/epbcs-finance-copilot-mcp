"""
logging_config/setup.py
------------------------
Owns *how* log records are handled: format, level, console output, and a
rotating log file written to a dedicated logs/ folder that lives alongside
the code but is never committed to source control (see .gitignore).

Modules elsewhere keep using the standard `logging.getLogger(__name__)`
pattern -- this module only attaches handlers to the root logger, once.

Environment variables:
    EPM_LOG_LEVEL          DEBUG | INFO | WARNING | ERROR      (default: INFO)
    EPM_LOG_DIR            Directory for log files             (default: ./logs)
    EPM_LOG_FILE           App log file name                   (default: epbcs_mcp.log)
    EPM_LOG_MAX_BYTES      Max size per file before rotation    (default: 5_000_000)
    EPM_LOG_BACKUP_COUNT   Number of rotated files to keep      (default: 5)
    EPM_LOG_TO_CONSOLE     "true" | "false"                     (default: true)
"""

from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

_CONFIGURED = False

LOG_FORMAT = (
    "%(asctime)s %(levelname)s %(name)s "
    "[trace=%(trace_id)s session=%(session_id)s user=%(user)s] "
    "[%(filename)s:%(lineno)d]: %(message)s"
)
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

DEFAULT_LOG_DIR = "logs"


class _TraceContextFilter(logging.Filter):
    """Stamps the current call's trace_id/session_id/user (see tracing.py) onto every record."""

    def filter(self, record: logging.LogRecord) -> bool:
        from .tracing import get_session_id, get_trace_id, get_user

        record.trace_id = get_trace_id() or "-"
        record.session_id = get_session_id() or "-"
        record.user = get_user() or "-"
        return True


def _bool_env(name: str, default: bool) -> bool:
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() not in ("false", "0", "no", "")


def get_log_dir() -> Path:
    """Resolve (and create) the dedicated log directory."""
    log_dir = Path(os.environ.get("EPM_LOG_DIR", DEFAULT_LOG_DIR))
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir


def configure_logging() -> None:
    """
    Attach a rotating file handler (and, by default, a console handler) to
    the root logger. Safe to call more than once -- only configures once
    per process.
    """
    global _CONFIGURED
    if _CONFIGURED:
        return

    level_name = os.environ.get("EPM_LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)

    log_dir = get_log_dir()
    log_file = log_dir / os.environ.get("EPM_LOG_FILE", "epbcs_mcp.log")

    max_bytes = int(os.environ.get("EPM_LOG_MAX_BYTES", "5000000"))
    backup_count = int(os.environ.get("EPM_LOG_BACKUP_COUNT", "5"))
    log_to_console = _bool_env("EPM_LOG_TO_CONSOLE", True)

    formatter = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)
    trace_filter = _TraceContextFilter()

    root = logging.getLogger()
    root.setLevel(level)

    file_handler = RotatingFileHandler(
        log_file, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    file_handler.addFilter(trace_filter)
    root.addHandler(file_handler)

    if log_to_console:
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(formatter)
        console_handler.addFilter(trace_filter)
        root.addHandler(console_handler)

    _CONFIGURED = True

    logging.getLogger("epbcs_mcp").info(
        "Logging configured: level=%s file=%s max_bytes=%s backups=%s console=%s",
        level_name, log_file, max_bytes, backup_count, log_to_console,
    )


def get_logger(name: str) -> logging.Logger:
    """Convenience wrapper -- configures logging on first use if needed."""
    if not _CONFIGURED:
        configure_logging()
    return logging.getLogger(name)
