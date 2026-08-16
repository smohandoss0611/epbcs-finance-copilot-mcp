"""
governance.py
-------------
Write governance rules for the EPBCS MCP server.

The agent must NEVER modify protected Finance data. This module is the single
choke point every write-capable tool must pass through before touching
Oracle EPM. It is intentionally conservative: default-deny, explicit-allow.

Protected by default:
    - Scenario = Actual
    - Version in {Final, Approved}
    - Any period listed in EPM_LOCKED_PERIODS

Writable by default (must match ALL of):
    - Scenario in {Downside, Upside, WhatIf}
    - Version in {Working}
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from config import settings


class GovernanceViolation(RuntimeError):
    """Raised when a requested write does not satisfy governance policy."""


@dataclass
class WriteRequest:
    scenario: str
    version: str
    year: Optional[str] = None
    period: Optional[str] = None
    entity: Optional[str] = None
    department: Optional[str] = None
    account: Optional[str] = None
    user: Optional[str] = None  # authenticated Copilot/end-user identity, if available


def validate_write_request(req: WriteRequest) -> None:
    """
    Raises GovernanceViolation if the write is not permitted. Callers
    (tools.py) MUST call this before invoking any EpmClient write method,
    and MUST have already obtained explicit user confirmation of the exact
    same intersection being validated here.
    """
    if req.scenario in settings.protected_scenarios:
        raise GovernanceViolation(
            f"Scenario '{req.scenario}' is protected and cannot be written to via this agent."
        )

    if req.version in settings.protected_versions:
        raise GovernanceViolation(
            f"Version '{req.version}' is protected and cannot be written to via this agent."
        )

    if req.scenario not in settings.writable_scenarios:
        raise GovernanceViolation(
            f"Scenario '{req.scenario}' is not in the approved writable scenario list "
            f"({', '.join(settings.writable_scenarios)})."
        )

    if req.version not in settings.writable_versions:
        raise GovernanceViolation(
            f"Version '{req.version}' is not in the approved writable version list "
            f"({', '.join(settings.writable_versions)})."
        )

    if req.period and settings.locked_periods and req.period in settings.locked_periods:
        raise GovernanceViolation(f"Period '{req.period}' is locked and cannot be written to.")

    if not req.user:
        # Not fatal by itself in DEV, but flagged -- Copilot Studio should always
        # pass the authenticated user's identity through for audit purposes.
        raise GovernanceViolation(
            "No authenticated user identity was supplied with this write request. "
            "Write operations require an identified, authorized user."
        )


def describe_policy() -> dict:
    """Returns the current governance policy, useful for a Copilot 'what can you write' query."""
    return {
        "writable_scenarios": settings.writable_scenarios,
        "writable_versions": settings.writable_versions,
        "protected_scenarios": settings.protected_scenarios,
        "protected_versions": settings.protected_versions,
        "locked_periods": settings.locked_periods,
        "policy": (
            "Writes are only permitted where scenario is in writable_scenarios AND "
            "version is in writable_versions, and neither is in the protected lists. "
            "Actual, Approved Budget/Forecast, and Final reporting versions are always protected."
        ),
    }
