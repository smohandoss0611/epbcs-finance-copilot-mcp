"""
server.py
---------
MCP server entry point for the Oracle EPBCS Finance Planning & Forecasting
assistant. Exposes governed, business-oriented tools (see tools.py) over the
Model Context Protocol so that Microsoft Copilot Studio (via an MCP
connector / custom connector) can call them.

Run:
    python server.py                     # stdio transport (local dev, Claude/Copilot Desktop style)
    python server.py --http --port 8787  # streamable-HTTP transport (for Copilot Studio)

Environment variables: see config.py

This uses the official `mcp` Python SDK's FastMCP helper for concise tool
registration. Install with: pip install "mcp[cli]"
"""

from __future__ import annotations

import argparse
import logging

from mcp.server.fastmcp import Context, FastMCP

from logging_config import configure_logging
from logging_config.tracing import traced

# Configure logging (console + rotating file under logs/) before importing
# tools -> epm_client -> auth -> config, so their .env loading and any
# start-up warnings are captured too.
configure_logging()

import tools  # noqa: F401,E402  (importing tools -> epm_client -> auth -> config triggers .env loading)

logger = logging.getLogger("epbcs_mcp.server")

mcp = FastMCP(
    name="oracle-epbcs-finance-assistant",
    instructions=(
        "Tools for querying and controllably updating an Oracle EPBCS Finance "
        "Planning & Forecasting application. Read tools are safe to call freely. "
        "Write tools (set_scenario_assumptions, run_business_rule) are two-step: "
        "call once with confirmed=false to get a validated proposal, present it "
        "to the user verbatim, and only call again with confirmed=true after the "
        "user explicitly approves. Never invent financial values -- always call "
        "a tool to retrieve them from EPBCS."
    ),
)


# ---- Phase 1: Read Only -------------------------------------------------

@mcp.tool()
@traced
def get_application_summary(user: str | None = None, session_id: str | None = None, ctx: Context | None = None) -> dict:
    """Get the EPBCS application name, available plan types (cubes), and basic metadata."""
    return tools.get_application_summary()


@mcp.tool()
@traced
def get_plan_types(user: str | None = None, session_id: str | None = None, ctx: Context | None = None) -> dict:
    """List the plan types (cubes) available in the EPBCS application."""
    return tools.get_plan_types()


@mcp.tool()
@traced
def get_dimensions(plan_type: str, user: str | None = None, session_id: str | None = None, ctx: Context | None = None) -> dict:
    """List dimensions available for a given plan type (cube), e.g. 'Plan1'."""
    return tools.get_dimensions(plan_type)


@mcp.tool()
@traced
def get_dimension_hierarchy(
    plan_type: str,
    dimension: str,
    max_members: int = 200,
    user: str | None = None,
    session_id: str | None = None,
    ctx: Context | None = None,
) -> dict:
    """Get the member hierarchy for a dimension (e.g. 'Account', 'Entity') within a plan type. Result is capped at max_members (default 200) to stay within message size limits -- narrow with get_members(parent=...) for large dimensions."""
    return tools.get_dimension_hierarchy(plan_type, dimension, max_members=max_members)


@mcp.tool()
@traced
def get_members(
    dimension: str,
    parent: str | None = None,
    max_members: int = 200,
    user: str | None = None,
    session_id: str | None = None,
    ctx: Context | None = None,
) -> dict:
    """List members of a dimension, optionally scoped under a parent member, for validation and lookups. Result is capped at max_members (default 200); always pass parent when possible for large dimensions."""
    return tools.get_members(dimension, parent, max_members=max_members)


@mcp.tool()
@traced
def get_member(dimension: str, member: str, user: str | None = None, session_id: str | None = None, ctx: Context | None = None) -> dict:
    """Get a single member's record (aliases, parent, children, level, storage type) -- useful to confirm an exact member name before using it in a query."""
    return tools.get_member(dimension, member)


@mcp.tool()
@traced
def validate_member(dimension: str, member: str, user: str | None = None, session_id: str | None = None, ctx: Context | None = None) -> dict:
    """Check whether a member exists in a dimension before using it in a query or write operation."""
    return tools.validate_member(dimension, member)


@mcp.tool()
@traced
def query_finance_data(
    plan_type: str,
    scenario: str,
    version: str,
    year: str,
    period: str | None = None,
    account: str | None = None,
    dimensions: dict | None = None,
    auto_fill_dimensions: bool = True,
    suppress_missing: bool = True,
    entity: str | None = None,
    department: str | None = None,
    product: str | None = None,
    project: str | None = None,
    site: str | None = None,
    user: str | None = None,
    session_id: str | None = None,
    ctx: Context | None = None,
) -> dict:
    """Query authoritative EPBCS financial data for a specific Scenario/Version/Year/Account/... intersection. Use `dimensions` (a dict of REAL dimension name -> member value, e.g. {"Business Unit": "GM_Plan", "Region": "NA"}) for any dimension beyond Account/Period/Scenario/Version/Year -- check get_dimensions() for this application's actual dimension names, since they vary by app (e.g. this app has no Entity/Department/Project/Site dimensions). Oracle requires every cube dimension to be represented in the query; by default (auto_fill_dimensions=True) any dimension you don't specify is filled in with its own aggregate/total root member automatically."""
    return tools.query_finance_data(
        plan_type=plan_type,
        scenario=scenario,
        version=version,
        year=year,
        period=period,
        account=account,
        dimensions=dimensions,
        auto_fill_dimensions=auto_fill_dimensions,
        suppress_missing=suppress_missing,
        entity=entity,
        department=department,
        product=product,
        project=project,
        site=site,
    )


@mcp.tool()
@traced
def get_form_data(form_name: str, user: str | None = None, session_id: str | None = None, ctx: Context | None = None) -> dict:
    """Retrieve current data for a named EPBCS form."""
    return tools.get_form_data(form_name)


# ---- Phase 2: Finance Intelligence --------------------------------------

@mcp.tool()
@traced
def compare_scenarios(
    base_scenario: str,
    comparison_scenario: str,
    year: str,
    account: str,
    plan_type: str = "Plan1",
    version: str = "Working",
    user: str | None = None,
    session_id: str | None = None,
    ctx: Context | None = None,
) -> dict:
    """Compare a base scenario (e.g. Base Forecast) to another scenario (e.g. Downside) for a year/account."""
    return tools.compare_scenarios(
        base_scenario=base_scenario,
        comparison_scenario=comparison_scenario,
        year=year,
        account=account,
        plan_type=plan_type,
        version=version,
    )


# ---- Phase 3: Controlled Write -------------------------------------------

@mcp.tool()
@traced
def set_scenario_assumptions(
    scenario: str,
    version: str,
    year: str,
    revenue_change_pct: float | None = None,
    hiring_freeze_month: str | None = None,
    discretionary_opex_change_pct: float | None = None,
    user: str | None = None,
    confirmed: bool = False,
    session_id: str | None = None,
    ctx: Context | None = None,
) -> dict:
    """
    Propose (confirmed=false) or write (confirmed=true, only after explicit user
    approval) scenario assumptions into an approved Scenario/Version intersection
    such as Downside/Working. Never writes to protected data (Actual, Approved
    Budget/Forecast, Final versions).

    Pass `user` (the calling end-user's identity -- e.g. their Entra ID UPN,
    resolved and verified upstream by Copilot Studio / your APIM auth layer,
    NOT by this server) and `session_id` (any stable identifier for their
    conversation) so this call's audit-log entry can be correlated with the
    rest of that session's tool calls -- the MCP transport's own session id
    isn't visible to tools, so this is the supported way to group them.
    """
    return tools.set_scenario_assumptions(
        scenario=scenario,
        version=version,
        year=year,
        revenue_change_pct=revenue_change_pct,
        hiring_freeze_month=hiring_freeze_month,
        discretionary_opex_change_pct=discretionary_opex_change_pct,
        user=user,
        confirmed=confirmed,
        session_id=session_id,
    )


# ---- Phase 4: Agentic Execution ------------------------------------------

@mcp.tool()
@traced
def run_business_rule(
    rule_name: str,
    runtime_prompts: dict | None = None,
    scenario: str | None = None,
    version: str | None = None,
    year: str | None = None,
    user: str | None = None,
    confirmed: bool = False,
    session_id: str | None = None,
    ctx: Context | None = None,
) -> dict:
    """
    Propose (confirmed=false) or execute (confirmed=true, only after explicit user
    approval) a named EPBCS business rule / Groovy rule with runtime prompts
    (e.g. Run_Downside_Forecast with Scenario/RevenueChange/HiringFreezeMonth/OpexChange).
    Returns a jobId on execution -- follow up with get_job_status or wait_for_job_completion.

    Pass `user` and `session_id` to correlate this call with the calling
    user's identity and session in the audit log (see set_scenario_assumptions).
    """
    return tools.run_business_rule(
        rule_name=rule_name,
        runtime_prompts=runtime_prompts,
        scenario=scenario,
        version=version,
        year=year,
        user=user,
        confirmed=confirmed,
        session_id=session_id,
    )


@mcp.tool()
@traced
def get_job_status(job_id: str, user: str | None = None, session_id: str | None = None, ctx: Context | None = None) -> dict:
    """Check the status of an asynchronous EPBCS job. Never report success before status is COMPLETED."""
    return tools.get_job_status(job_id)


@mcp.tool()
@traced
def wait_for_job_completion(
    job_id: str,
    max_wait_seconds: int | None = None,
    user: str | None = None,
    session_id: str | None = None,
    ctx: Context | None = None,
) -> dict:
    """Poll an EPBCS job, returning as soon as it reaches a terminal state (COMPLETED/ERROR/FAILED/CANCELLED) OR max_wait_seconds elapses (default ~90s), whichever comes first. If still running when the bound is hit, returns a non-error result with is_terminal=false -- call this again with the same job_id rather than treating that as failure or success."""
    return tools.wait_for_job_completion(job_id, max_wait_seconds=max_wait_seconds)


@mcp.tool()
@traced
def get_write_governance_policy(user: str | None = None, session_id: str | None = None, ctx: Context | None = None) -> dict:
    """Return the current write governance policy: which Scenario/Version intersections are writable vs protected."""
    return tools.get_write_governance_policy()


def main() -> None:
    parser = argparse.ArgumentParser(description="Oracle EPBCS MCP server")
    parser.add_argument("--http", action="store_true", help="Serve over streamable HTTP instead of stdio")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument(
        "--allowed-host",
        action="append",
        default=None,
        help="Additional Host header value to allow (repeatable), e.g. an ngrok domain "
        "like abc123.ngrok-free.app. Can also be set via EPM_MCP_ALLOWED_HOSTS "
        "(comma-separated). Required for --http when accessed through a tunnel or "
        "reverse proxy with a hostname other than localhost.",
    )
    parser.add_argument(
        "--allow-any-host",
        action="store_true",
        help="DANGEROUS, TESTING ONLY: disable Host/Origin header validation (DNS "
        "rebinding protection) entirely. Never use this for anything but throwaway "
        "local testing behind a tunnel you control.",
    )
    args = parser.parse_args()

    if args.http:
        from mcp.server.transport_security import TransportSecuritySettings

        # FastMCP auto-enables DNS rebinding protection (restricting the Host
        # header to localhost) at construction time, based on the default
        # host ("127.0.0.1") used when `mcp = FastMCP(...)` was created above
        # -- before we know the real --host/--port from argparse. We must
        # explicitly rebuild transport_security here, after parsing args, or
        # every request through a tunnel/reverse proxy (e.g. ngrok) will be
        # rejected with "Invalid Host header" even though --host was set.
        extra_hosts = list(args.allowed_host or [])
        import os as _os

        extra_hosts += [h.strip() for h in _os.environ.get("EPM_MCP_ALLOWED_HOSTS", "").split(",") if h.strip()]

        if args.allow_any_host:
            logger.warning(
                "Starting with --allow-any-host: Host/Origin validation is DISABLED. "
                "Do not use this outside throwaway local testing."
            )
            transport_security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
        else:
            allowed_hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*"] + extra_hosts
            allowed_origins = ["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"] + [
                f"https://{h}" for h in extra_hosts
            ] + [f"http://{h}" for h in extra_hosts]
            transport_security = TransportSecuritySettings(
                enable_dns_rebinding_protection=True,
                allowed_hosts=allowed_hosts,
                allowed_origins=allowed_origins,
            )
            if extra_hosts:
                logger.info("Allowing additional hosts: %s", extra_hosts)
            else:
                logger.warning(
                    "Serving over --http with only localhost in allowed_hosts. If you're "
                    "accessing this through a tunnel or reverse proxy (ngrok, Copilot "
                    "Studio, etc.), requests will be rejected with 'Invalid Host header' "
                    "until you pass --allowed-host <your-domain> or set EPM_MCP_ALLOWED_HOSTS."
                )

        mcp.settings.host = args.host
        mcp.settings.port = args.port
        mcp.settings.transport_security = transport_security

        logger.info("Starting EPBCS MCP server on streamable-HTTP %s:%s", args.host, args.port)
        mcp.run(transport="streamable-http")
    else:
        logger.info("Starting EPBCS MCP server on stdio")
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
