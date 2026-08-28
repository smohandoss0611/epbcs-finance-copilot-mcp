"""
logging_config/calls.py
-------------------------
A dedicated log of every MCP tool call this server receives -- read tools
and write tools alike -- with the arguments it was called with and a
summary of what it returned. Writes to the single application log file
(see setup.py) under its own logger name ("epbcs_mcp.calls") with a
CALL_* prefix, so "what did the agent ask for, and what did we hand back"
can still be grepped out on its own even though everything lives in one
file.

This complements, rather than replaces, audit.py: audit.py is specifically
about write-governance decisions (WRITE_ATTEMPT/SUCCESS/BLOCKED) on the two
write-capable tools; this module covers every tool, on every call.

Argument/result values are truncated (see _safe_repr) to keep entries
bounded -- this is a call ledger, not a full payload dump.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

_CALL_LOGGER_NAME = "epbcs_mcp.calls"

_MAX_VALUE_LEN = 500


def _safe_repr(value: Any) -> str:
    """Bounded, single-line repr so one huge argument/result can't blow up a log line."""
    try:
        text = repr(value)
    except Exception:
        text = f"<unreprable {type(value).__name__}>"
    text = text.replace("\n", " ")
    if len(text) > _MAX_VALUE_LEN:
        text = text[:_MAX_VALUE_LEN] + f"...<truncated, {len(text)} chars total>"
    return text


def get_call_logger() -> logging.Logger:
    """
    Returns the call logger. It has no handlers of its own -- it propagates
    up to the root logger's handlers (see setup.configure_logging), so every
    entry lands in the same single log file as everything else, tagged with
    its own "epbcs_mcp.calls" logger name and a CALL_* prefix so it's still
    easy to grep out on its own.
    """
    return logging.getLogger(_CALL_LOGGER_NAME)


def log_call_start(tool: str, kwargs: Dict[str, Any]) -> None:
    """Record every incoming tool call, with the arguments it was invoked with."""
    args_repr = ", ".join(f"{k}={_safe_repr(v)}" for k, v in kwargs.items() if k != "ctx")
    get_call_logger().info("CALL_START tool=%s args={%s}", tool, args_repr)


def log_call_end(
    tool: str,
    elapsed_ms: float,
    success: bool,
    result: Any = None,
    error: Optional[str] = None,
) -> None:
    """Record the outcome of every tool call: what it returned, or what failed."""
    if success:
        get_call_logger().info(
            "CALL_END tool=%s elapsed_ms=%.1f status=ok result=%s",
            tool, elapsed_ms, _safe_repr(result),
        )
    else:
        get_call_logger().warning(
            "CALL_END tool=%s elapsed_ms=%.1f status=error error=%s",
            tool, elapsed_ms, error,
        )
