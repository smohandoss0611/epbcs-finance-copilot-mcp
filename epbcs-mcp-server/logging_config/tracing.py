"""
logging_config/tracing.py
--------------------------
Ties log lines back to a specific MCP tool call, and to whatever user/session
identity the caller supplied, so a support/audit review can grep the log for
one trace_id, session_id, or user and see that call's/session's/user's full
path instead of hunting through interleaved output.

Three identifiers, because of what the pinned MCP SDK (mcp[cli]>=1.6.0,<2.0.0)
actually exposes to tool code:

  trace_id    One JSON-RPC tool call. Sourced from `ctx.request_id`, which
              FastMCP's `Context` genuinely provides -- unique per call,
              always available on any transport. Set automatically by the
              `traced` decorator below; nothing else needs to pass it.

  user        IMPORTANT -- this is caller-supplied, not verified by this
              server. This SDK version gives tool code no authenticated
              identity to read (no verified headers, bearer claims, etc. at
              the Context/RequestContext layer -- see auth.py's docstring
              for the corresponding point about Oracle credentials, which
              use one shared service account, not per-user auth). Real
              identity verification belongs in front of this server (Entra
              ID / APIM, per copilot_studio/mcp_connector_setup.md), which
              then passes the verified UPN into the `user` argument every
              tool now accepts. Treat `user` in these logs as "who the
              caller claimed to be," useful for correlation, not as a
              security control by itself.

  session_id  A user's broader session (e.g. one Copilot Studio
              conversation, potentially many tool calls). Same caveat as
              `user`: this SDK does NOT surface the streamable-HTTP
              transport's `mcp-session-id` header to tool handlers, so
              there's no reliable way to derive this automatically here.
              Callers that want calls grouped into one session pass an
              explicit `session_id`.

`traced` auto-extracts `user` and `session_id` from whatever kwargs the
tool was called with (every tool in server.py now accepts both, defaulting
to None) -- individual tool implementations don't need to call anything to
get them logged.

Usage in server.py:

    from logging_config.tracing import traced
    from mcp.server.fastmcp import Context

    @mcp.tool()
    @traced
    def get_application_summary(
        user: str | None = None, session_id: str | None = None, ctx: Context | None = None
    ) -> dict:
        return tools.get_application_summary()

`ctx: Context` is FastMCP's own auto-injected per-request context. Typing it
as `Context` with a default of `None` means FastMCP fills it in without
exposing it in the tool's JSON schema, so it stays invisible to Copilot
Studio / whatever MCP client is calling in.
"""

from __future__ import annotations

import functools
import logging
import time
from contextvars import ContextVar
from typing import Any, Callable, Optional
from uuid import uuid4

from .calls import log_call_end, log_call_start

_trace_id_var: ContextVar[Optional[str]] = ContextVar("trace_id", default=None)
_session_id_var: ContextVar[Optional[str]] = ContextVar("session_id", default=None)
_user_var: ContextVar[Optional[str]] = ContextVar("user", default=None)

_trace_logger = logging.getLogger("epbcs_mcp.trace")


def get_trace_id() -> Optional[str]:
    """The current tool call's trace id, if a `traced` call is in progress."""
    return _trace_id_var.get()


def get_session_id() -> Optional[str]:
    """The current caller-supplied session id, if the tool call included one."""
    return _session_id_var.get()


def get_user() -> Optional[str]:
    """The current caller-supplied user identity, if the tool call included one. Not verified -- see module docstring."""
    return _user_var.get()


def set_session_id(session_id: Optional[str]) -> None:
    """
    Manually attach a session id to the current call context. Normally
    unnecessary now -- `traced` already does this automatically for any
    tool that accepts a `session_id` kwarg -- kept for callers that want to
    set/override it mid-call.
    """
    _session_id_var.set(session_id)


def set_user(user: Optional[str]) -> None:
    """Manually attach a user identity to the current call context (see set_session_id)."""
    _user_var.set(user)


def traced(func: Callable[..., Any]) -> Callable[..., Any]:
    """
    Decorator for `@mcp.tool()`-registered functions in server.py.

    Extracts `ctx.request_id` (if a `ctx: Context` argument was supplied by
    FastMCP) plus any `user`/`session_id` kwargs the tool was called with,
    and stamps them into contextvars for the duration of the call so every
    log record -- app log, call log, transaction log, and audit log alike --
    carries them, and logs every call (arguments in, result or error out,
    elapsed time) to the log via calls.py.
    """

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        ctx = kwargs.get("ctx")
        trace_id = getattr(ctx, "request_id", None) if ctx is not None else None
        trace_token = _trace_id_var.set(str(trace_id) if trace_id else uuid4().hex[:12])
        session_token = _session_id_var.set(kwargs.get("session_id"))
        user_token = _user_var.set(kwargs.get("user"))

        log_call_start(func.__name__, kwargs)
        start = time.monotonic()
        try:
            result = func(*args, **kwargs)
            log_call_end(func.__name__, (time.monotonic() - start) * 1000, success=True, result=result)
            return result
        except Exception as exc:
            log_call_end(func.__name__, (time.monotonic() - start) * 1000, success=False, error=str(exc))
            _trace_logger.exception("tool_call_raised tool=%s", func.__name__)
            raise
        finally:
            _trace_id_var.reset(trace_token)
            _session_id_var.reset(session_token)
            _user_var.reset(user_token)

    return wrapper
