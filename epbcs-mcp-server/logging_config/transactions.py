"""
logging_config/transactions.py
-------------------------------
A dedicated log of every "transaction" this server makes against Oracle
EPBCS -- i.e. every HTTP request issued by EpmClient._request in
epm_client.py, which is the single choke point all Oracle REST calls pass
through (metadata reads, data slice import/export, business rule/job
submission, job polling).

Writes to the single application log file (see setup.py) under its own
logger name ("epbcs_mcp.transactions") with a TXN_* prefix, so "did we
actually call Oracle, with what, and what came back" can still be grepped
out on its own even though everything lives in one file. Every entry
carries the current trace_id / session_id (see tracing.py) so it can be
tied back to the MCP tool call that triggered it.

This logs metadata about each call (method, path, status, timing,
success/failure) -- not full request/response bodies, to avoid writing
large financial data payloads or Oracle error detail blobs unbounded into
the log. Use EPM_LOG_LEVEL=DEBUG plus application-level logging in
epm_client.py itself if full payload capture is ever needed for a specific
investigation.
"""

from __future__ import annotations

import logging
from typing import Optional

_TRANSACTION_LOGGER_NAME = "epbcs_mcp.transactions"


def get_transaction_logger() -> logging.Logger:
    """
    Returns the transaction logger. It has no handlers of its own -- it
    propagates up to the root logger's handlers (see setup.configure_logging),
    so every entry lands in the same single log file as everything else,
    tagged with its own "epbcs_mcp.transactions" logger name and a TXN_*
    prefix so it's still easy to grep out on its own.
    """
    return logging.getLogger(_TRANSACTION_LOGGER_NAME)


def log_transaction(
    method: str,
    path: str,
    status_code: Optional[int],
    elapsed_ms: float,
    success: bool,
    error: Optional[str] = None,
    application: Optional[str] = None,
) -> None:
    """
    Record one HTTP call to Oracle EPBCS. Called from EpmClient._request
    for every request, success or failure, so this file is a complete,
    ordered ledger of every transaction sent to Oracle.
    """
    if success:
        get_transaction_logger().info(
            "TXN_OK application=%s method=%s path=%s status=%s elapsed_ms=%.1f",
            application, method, path, status_code, elapsed_ms,
        )
    else:
        get_transaction_logger().warning(
            "TXN_FAILED application=%s method=%s path=%s status=%s elapsed_ms=%.1f error=%s",
            application, method, path, status_code, elapsed_ms, error,
        )
