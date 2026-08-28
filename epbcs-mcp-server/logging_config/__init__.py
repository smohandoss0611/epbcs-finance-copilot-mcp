"""
logging_config
---------------
Centralized logging for the Oracle EPBCS MCP Server, kept in its own package
(separate from the tool/business logic modules) so log configuration and
the write-audit trail can evolve independently.

Everything -- general app logs, every MCP tool call (calls.py), every HTTP
transaction to Oracle EPBCS (transactions.py), and every write-governance
decision (audit.py) -- lands in ONE log file (logs/epbcs_mcp.log by
default). Each category uses its own logger name and a distinct event
prefix (CALL_*, TXN_*, WRITE_*) so `grep` can still pull one category out
on its own, and every line carries a shared trace_id/session_id (see
tracing.py) so `grep trace=<id>` reconstructs one call end-to-end and
`grep session=<id>` reconstructs one user's whole session.

Usage (server.py, once, at startup, before importing tools/epm_client):

    from logging_config import configure_logging
    configure_logging()

Everywhere else, modules keep using the standard pattern:

    import logging
    logger = logging.getLogger(__name__)

configure_logging() only attaches handlers to the root logger, so every
existing logger.getLogger(...) call across the codebase -- including
audit.py, calls.py, and transactions.py, which have no handlers of their
own -- propagates up to it and lands in the same file automatically.
"""

from .setup import configure_logging, get_logger
from .audit import get_audit_logger, log_write_attempt, log_write_result
from .calls import get_call_logger, log_call_start, log_call_end
from .transactions import get_transaction_logger, log_transaction
from .tracing import traced, get_trace_id, get_session_id, set_session_id

__all__ = [
    "configure_logging",
    "get_logger",
    "get_audit_logger",
    "log_write_attempt",
    "log_write_result",
    "get_call_logger",
    "log_call_start",
    "log_call_end",
    "get_transaction_logger",
    "log_transaction",
    "traced",
    "get_trace_id",
    "get_session_id",
    "set_session_id",
]
