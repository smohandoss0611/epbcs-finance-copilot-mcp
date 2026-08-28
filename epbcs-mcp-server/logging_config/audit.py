"""
logging_config/audit.py
------------------------
A dedicated audit trail for write-capable tools (set_scenario_assumptions,
run_business_rule): who wrote what, where, and whether it was allowed.
Writes to the single application log file (see setup.py) under its own
logger name ("epbcs_mcp.audit") with a WRITE_* prefix, so it's still easy
to grep out on its own even though everything lives in one file.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

_AUDIT_LOGGER_NAME = "epbcs_mcp.audit"


def get_audit_logger() -> logging.Logger:
    """
    Returns the audit logger. It has no handlers of its own -- it propagates
    up to the root logger's handlers (see setup.configure_logging), so every
    entry lands in the same single log file as everything else, tagged with
    its own "epbcs_mcp.audit" logger name and a WRITE_* prefix so it's still
    easy to grep out on its own.
    """
    return logging.getLogger(_AUDIT_LOGGER_NAME)


def log_write_attempt(
    tool: str,
    user: Optional[str],
    scenario: Optional[str],
    version: Optional[str],
    confirmed: bool,
    detail: Optional[Dict[str, Any]] = None,
) -> None:
    """Record every call to a write-capable tool, proposal or confirmed."""
    get_audit_logger().info(
        "WRITE_ATTEMPT tool=%s user=%s scenario=%s version=%s confirmed=%s detail=%s",
        tool, user or "UNKNOWN", scenario, version, confirmed, detail or {},
    )


def log_write_result(
    tool: str,
    user: Optional[str],
    scenario: Optional[str],
    version: Optional[str],
    success: bool,
    job_id: Optional[str] = None,
    error: Optional[str] = None,
) -> None:
    """Record the outcome of a confirmed write (or why it was blocked)."""
    if success:
        get_audit_logger().info(
            "WRITE_SUCCESS tool=%s user=%s scenario=%s version=%s job_id=%s",
            tool, user or "UNKNOWN", scenario, version, job_id,
        )
    else:
        get_audit_logger().warning(
            "WRITE_BLOCKED tool=%s user=%s scenario=%s version=%s error=%s",
            tool, user or "UNKNOWN", scenario, version, error,
        )
