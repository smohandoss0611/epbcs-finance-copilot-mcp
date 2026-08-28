"""
tools.py
--------
Business-oriented, governed tool implementations. This is what server.py
registers with the MCP SDK. Each function:

  1. Accepts simple, named Finance parameters (never raw REST payloads).
  2. Validates members / governance where relevant.
  3. Calls EpmClient.
  4. Returns a structured Pydantic model as a dict, so Copilot Studio gets
     reliable JSON instead of free text.

Deliberately NOT implemented (per spec): generic `write_any_cell()` /
`execute_any_rule()` style escape hatches. Every write path here is scoped
to a named business rule or a validated scenario/version intersection.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from epm_client import EpmClient, EpmApiError, JobTimeoutError
from governance import GovernanceViolation, WriteRequest, validate_write_request, describe_policy
from config import settings
from logging_config import log_write_attempt, log_write_result
import models

logger = logging.getLogger("epbcs_mcp.tools")

_client = EpmClient()


def _err(exc: Exception) -> Dict[str, Any]:
    logger.exception("Tool call failed: %s", exc)
    if isinstance(exc, GovernanceViolation):
        return models.ToolError(error=str(exc), error_type="GovernanceViolation").model_dump()
    if isinstance(exc, JobTimeoutError):
        return models.ToolError(error=str(exc), error_type="JobTimeoutError").model_dump()
    if isinstance(exc, EpmApiError):
        return models.ToolError(error=str(exc), error_type="EpmApiError", detail=exc.payload).model_dump()
    return models.ToolError(error=str(exc), error_type=type(exc).__name__).model_dump()


# ----------------------------------------------------------------------
# Phase 1 -- Read Only
# ----------------------------------------------------------------------

def _extract_name(item: Dict[str, Any]) -> Optional[str]:
    """Best-effort extraction of a display name from an Oracle EPM metadata item.
    Oracle's exact key name varies by endpoint/pod version, so try the common ones."""
    for key in ("name", "planType", "planTypeName", "id", "memberName", "dimensionName"):
        val = item.get(key)
        if isinstance(val, str) and val:
            return val
    return None


def get_application_summary() -> Dict[str, Any]:
    """Return application name, available plan types, and basic metadata."""
    try:
        raw = _client.get_application_summary()
        plan_types_raw = _client.get_plan_types()
        items = plan_types_raw.get("items", [])
        plan_types = [n for n in (_extract_name(p) for p in items if isinstance(p, dict)) if n]
        # Keep only small, non-hierarchical metadata fields from the raw
        # application payload -- this endpoint is small in practice, but we
        # still avoid blindly echoing everything back.
        safe_raw = {
            k: v
            for k, v in raw.items()
            if k in ("name", "type", "appStorage", "appType", "unicode", "hybrid")
        }
        return models.ApplicationSummary(
            application=_client.application, plan_types=plan_types, raw=safe_raw
        ).model_dump()
    except Exception as exc:
        return _err(exc)


def get_plan_types() -> Dict[str, Any]:
    """List available plan types (cubes) in the EPBCS application."""
    try:
        raw = _client.get_plan_types()
        items = raw.get("items", [])
        plan_types = [n for n in (_extract_name(p) for p in items if isinstance(p, dict)) if n]
        return models.DimensionList(plan_type="*", dimensions=plan_types).model_dump()
    except Exception as exc:
        return _err(exc)


def get_dimensions(plan_type: str) -> Dict[str, Any]:
    """List dimensions available for a given plan type (cube)."""
    try:
        raw = _client.get_dimensions(plan_type)
        items = raw.get("items", [])
        dims = [n for n in (_extract_name(d) for d in items if isinstance(d, dict)) if n]
        # Deliberately do NOT echo the full raw Oracle payload here: for large
        # cubes (many dimensions / large member hierarchies embedded in the
        # response) this can exceed the MCP stdio transport's per-message
        # size limit and disconnect the client. Only the extracted dimension
        # names are returned; use get_dimension_hierarchy / get_members for
        # detail on a specific dimension.
        return models.DimensionList(plan_type=plan_type, dimensions=dims).model_dump()
    except Exception as exc:
        return _err(exc)


def get_member(dimension: str, member: str) -> Dict[str, Any]:
    """Get a single member's record: aliases, parent, children, level, storage type."""
    try:
        raw = _client.get_member(dimension, member)
        return {"ok": True, "dimension": dimension, "member": member, "detail": raw}
    except Exception as exc:
        return _err(exc)


def validate_member(dimension: str, member: str) -> Dict[str, Any]:
    """Best-effort validation that a member exists in the given dimension."""
    try:
        exists = _client.validate_member(dimension, member)
        return {"ok": True, "dimension": dimension, "member": member, "exists": exists}
    except Exception as exc:
        return _err(exc)


def get_dimension_hierarchy(plan_type: str, dimension: str, max_members: int = 200) -> Dict[str, Any]:
    """
    Retrieve the member hierarchy for a dimension within a plan type.
    Capped at `max_members` entries (default 200) to avoid exceeding MCP
    message size limits on large dimensions (e.g. Account, Entity can have
    thousands of members). Narrow with get_members(dimension, parent=...)
    for a specific branch instead of pulling the whole tree.
    """
    try:
        raw = _client.get_dimension_hierarchy(plan_type, dimension)
        hierarchy = raw.get("items", raw.get("hierarchies", []))
        truncated = len(hierarchy) > max_members
        return models.HierarchyResponse(
            plan_type=plan_type,
            dimension=dimension,
            hierarchy=hierarchy[:max_members],
        ).model_dump() | ({"truncated": True, "total_count": len(hierarchy)} if truncated else {})
    except Exception as exc:
        return _err(exc)


def get_members(dimension: str, parent: Optional[str] = None, max_members: int = 200) -> Dict[str, Any]:
    """
    List members of a dimension, optionally scoped to a parent member.
    Capped at `max_members` entries (default 200) to avoid exceeding MCP
    message size limits. Always pass `parent` when possible to narrow the
    result instead of listing an entire large dimension.
    """
    try:
        raw = _client.get_members(dimension, parent)
        # Response may be a descendants list ({"items": [...]})  or a single
        # member record with a "children" array -- handle both.
        if isinstance(raw.get("items"), list):
            members = raw["items"]
        elif isinstance(raw.get("children"), list):
            members = raw["children"]
        elif raw.get("name"):
            # A single member record with no children listed -- return it as
            # the sole result rather than an empty list.
            members = [raw]
        else:
            members = []

        truncated = len(members) > max_members
        result = models.MemberList(
            dimension=dimension, parent=parent, members=members[:max_members]
        ).model_dump()
        if truncated:
            result["truncated"] = True
            result["total_count"] = len(members)
        return result
    except Exception as exc:
        return _err(exc)


def _build_grid_definition(
    scenario: str,
    version: str,
    year: str,
    period: Optional[str] = None,
    account: Optional[str] = None,
    dimensions: Optional[Dict[str, str]] = None,
    suppress_missing: bool = True,
) -> Dict[str, Any]:
    """
    Build an Oracle EPM Export/Import Data Slice request body from simple
    named parameters, following Oracle's documented gridDefinition contract
    (pov / columns / rows, each with parallel `dimensions` + `members`
    arrays). See: https://docs.oracle.com/en/cloud/saas/enterprise-performance-management-common/prest/export_dataslices.html

    Layout convention used here:
      - Period becomes the single column axis, when provided.
      - Account becomes the single row axis, when provided.
      - Scenario, Version, and Year always go into the POV, alongside the
        standard HSP_View="BaseData" member Oracle expects.
      - Any other dimension/member pairs (e.g. {"Business Unit": "GM_Plan",
        "Product": "Truck", "Region": "NA"}) also go into the POV via the
        `dimensions` dict -- pass the REAL dimension names for your
        application (confirm with get_dimensions()/get_members()), since
        these vary a lot between EPBCS builds.

    The Year dimension's real name (e.g. "Year" vs "Years") is configurable
    via settings.year_dimension_name / EPM_YEAR_DIMENSION_NAME.
    """
    pov_dims: List[str] = ["HSP_View", "Scenario", "Version", settings.year_dimension_name]
    pov_members: List[List[str]] = [["BaseData"], [scenario], [version], [year]]

    for dim_name, value in (dimensions or {}).items():
        pov_dims.append(dim_name)
        pov_members.append([value])

    columns = [{"dimensions": ["Period"], "members": [[period or "Period"]]}]
    rows = [{"dimensions": ["Account"], "members": [[account or "Account"]]}]

    return {
        "exportPlanningData": False,
        "gridDefinition": {
            "suppressMissingBlocks": suppress_missing,
            "suppressMissingRows": suppress_missing,
            "suppressMissingColumns": suppress_missing,
            "pov": {"dimensions": pov_dims, "members": pov_members},
            "columns": columns,
            "rows": rows,
        },
    }


def query_finance_data(
    plan_type: str,
    scenario: str,
    version: str,
    year: str,
    period: Optional[str] = None,
    account: Optional[str] = None,
    dimensions: Optional[Dict[str, str]] = None,
    auto_fill_dimensions: bool = True,
    suppress_missing: bool = True,
    # Legacy generic parameters kept for backward compatibility with the
    # original spec. Most EPBCS apps do NOT literally have dimensions named
    # Entity/Department/Project/Site -- check get_dimensions() for your
    # app's real dimension names and prefer the `dimensions` dict above.
    entity: Optional[str] = None,
    department: Optional[str] = None,
    product: Optional[str] = None,
    project: Optional[str] = None,
    site: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Query EPBCS financial data for a fully-specified intersection (POV).
    Returns actual numeric results from Oracle -- never AI-estimated values.

    Oracle requires EVERY dimension in the cube to be represented somewhere
    in the query grid, AND requires at least one dimension on the rows axis
    and at least one on the columns axis. When `auto_fill_dimensions=True`
    (default), any dimension not explicitly covered by
    scenario/version/year/period/account/dimensions is automatically filled
    in with that dimension's own top/root member -- which is this
    application's convention for "total/aggregate" (confirmed empirically:
    e.g. the "Years" dimension's own root member is "Years", with fiscal
    years as descendants). Period and Account default to their own root
    member (e.g. "Period", "Account") if not given, satisfying Oracle's
    rows/columns requirement with an aggregate total. Set
    auto_fill_dimensions=False and supply every dimension explicitly via
    `dimensions` if you need a specific (non-aggregate) intersection on
    every axis.
    """
    try:
        merged_dims: Dict[str, str] = dict(dimensions or {})
        # Fold legacy named params in under their literal names -- only
        # correct if your app actually has dimensions with these exact
        # names. Prefer the `dimensions` dict for apps that don't.
        for dim_name, value in (
            ("Entity", entity),
            ("Department", department),
            ("Product", product),
            ("Project", project),
            ("Site", site),
        ):
            if value:
                merged_dims.setdefault(dim_name, value)

        if auto_fill_dimensions:
            all_dims_result = get_dimensions(plan_type)
            if all_dims_result.get("ok"):
                # Period and Account are always placed on columns/rows (with
                # a default aggregate member if not given), so they're never
                # auto-filled into the POV.
                covered = {"HSP_View", "Scenario", "Version", settings.year_dimension_name, "Period", "Account"}
                covered.update(merged_dims.keys())
                for dim_name in all_dims_result.get("dimensions", []):
                    if dim_name not in covered:
                        # Assume the dimension's own root member name doubles
                        # as its "total/aggregate" member -- confirmed pattern
                        # for this app's Scenario/Version/Account/Years dims.
                        merged_dims[dim_name] = dim_name

        grid_request = _build_grid_definition(
            scenario=scenario,
            version=version,
            year=year,
            period=period,
            account=account,
            dimensions=merged_dims,
            suppress_missing=suppress_missing,
        )
        raw = _client.export_data_slice(plan_type, grid_request)

        # Oracle's real Export Data Slice response shape:
        #   {"pov": [...], "columns": [[<period label>], ...], "rows": [{"headers": [...], "data": ["", "1234.5", ...]}]}
        # Each row's "data" list has one entry per column, aligned by index.
        # An empty string "" means Oracle explicitly returned #Missing (no
        # data stored/calculated at that intersection) -- this is NOT a
        # parsing error, it's a real answer meaning "nothing here yet".
        data_points: List[models.FinanceDataPoint] = []
        raw_rows = raw.get("rows", [])
        raw_columns = raw.get("columns", [])
        any_missing = False
        if isinstance(raw_rows, list):
            for row in raw_rows:
                if not isinstance(row, dict):
                    continue
                headers = row.get("headers", [])
                row_label = headers[-1] if headers else account
                values = row.get("data", [])
                for i, cell in enumerate(values):
                    col_label = None
                    if i < len(raw_columns) and isinstance(raw_columns[i], list) and raw_columns[i]:
                        col_label = raw_columns[i][-1]
                    numeric_value: Optional[float] = None
                    if cell in (None, ""):
                        any_missing = True
                    else:
                        try:
                            numeric_value = float(cell)
                        except (TypeError, ValueError):
                            pass
                    data_points.append(
                        models.FinanceDataPoint(
                            account=row_label,
                            entity=merged_dims.get("Entity"),
                            department=merged_dims.get("Department"),
                            product=merged_dims.get("Product"),
                            project=merged_dims.get("Project"),
                            site=merged_dims.get("Site"),
                            period=col_label or period,
                            year=year,
                            scenario=scenario,
                            version=version,
                            value=numeric_value,
                        )
                    )

        result = models.QueryFinanceDataResponse(
            plan_type=plan_type,
            scenario=scenario,
            version=version,
            year=year,
            period=period,
            data=data_points,
        ).model_dump()
        if not data_points:
            # Nothing parsed at all -- include the raw grid so it's
            # inspectable while parsing is refined further.
            result["raw_grid"] = raw
        elif any_missing:
            result["note"] = (
                "One or more cells returned #Missing (no data stored/calculated at that "
                "exact intersection). This is common when several dimensions are left at "
                "their aggregate/total member -- try narrowing `dimensions` to specific "
                "real members (e.g. an actual Business Unit or Product instead of the "
                "dimension's own root) if you expected a non-empty value."
            )
        return result
    except Exception as exc:
        return _err(exc)


def get_form_data(form_name: str) -> Dict[str, Any]:
    """Retrieve the current data for a named EPBCS form."""
    try:
        raw = _client.get_form_data(form_name)
        return models.FormDataResponse(form_name=form_name, data=raw).model_dump()
    except Exception as exc:
        return _err(exc)


# ----------------------------------------------------------------------
# Phase 2 -- Finance Intelligence (built on top of query_finance_data)
# ----------------------------------------------------------------------

def compare_scenarios(
    base_scenario: str,
    comparison_scenario: str,
    year: str,
    account: str,
    plan_type: str = "Plan1",
    version: str = "Working",
) -> Dict[str, Any]:
    """
    Compare a base scenario (e.g. Base Forecast) against a comparison scenario
    (e.g. Downside) for a given year/account. Values are retrieved from EPBCS,
    never calculated by the LLM.
    """
    try:
        base = query_finance_data(
            plan_type=plan_type, scenario=base_scenario, version=version, year=year, account=account
        )
        comp = query_finance_data(
            plan_type=plan_type, scenario=comparison_scenario, version=version, year=year, account=account
        )
        if not base.get("ok") or not comp.get("ok"):
            return models.ToolError(
                error="Failed to retrieve one or both scenarios for comparison.",
                detail={"base": base, "comparison": comp},
            ).model_dump()

        base_val = sum(d["value"] for d in base["data"] if d.get("value") is not None)
        comp_val = sum(d["value"] for d in comp["data"] if d.get("value") is not None)
        variance = comp_val - base_val
        variance_pct = (variance / base_val * 100) if base_val else None

        top_contributors = [
            models.VarianceLineItem(
                dimension="Account",
                member=account,
                base_value=base_val,
                compare_value=comp_val,
                variance=variance,
                variance_pct=variance_pct,
            )
        ]

        return models.CompareScenariosResponse(
            base_scenario=base_scenario,
            comparison_scenario=comparison_scenario,
            year=year,
            account=account,
            base_value=base_val,
            comparison_value=comp_val,
            variance=variance,
            variance_pct=variance_pct,
            top_contributors=top_contributors,
        ).model_dump()
    except Exception as exc:
        return _err(exc)


# ----------------------------------------------------------------------
# Phase 3 -- Controlled Write
# ----------------------------------------------------------------------

def set_scenario_assumptions(
    scenario: str,
    version: str,
    year: str,
    revenue_change_pct: Optional[float] = None,
    hiring_freeze_month: Optional[str] = None,
    discretionary_opex_change_pct: Optional[float] = None,
    user: Optional[str] = None,
    confirmed: bool = False,
    session_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Write approved scenario assumptions into EPBCS.

    IMPORTANT: This is a two-step, confirmation-gated tool.
      - confirmed=False (default): validates the request and governance,
        and returns a proposal for the Copilot agent to present to the user.
        NOTHING is written to EPBCS yet.
      - confirmed=True: the Copilot agent must only pass this after the user
        has explicitly approved the exact proposal returned above. Only then
        is data written.

    `user` and `session_id`, if supplied, are already stamped onto every
    log line (app + audit) for this call by the `traced` decorator in
    server.py -- see logging_config/tracing.py.
    """
    try:
        log_write_attempt(
            tool="set_scenario_assumptions",
            user=user,
            scenario=scenario,
            version=version,
            confirmed=confirmed,
            detail={
                "year": year,
                "revenue_change_pct": revenue_change_pct,
                "hiring_freeze_month": hiring_freeze_month,
                "discretionary_opex_change_pct": discretionary_opex_change_pct,
            },
        )

        write_req = WriteRequest(scenario=scenario, version=version, year=year, user=user)
        validate_write_request(write_req)

        if not confirmed:
            return models.ScenarioAssumptionsProposal(
                requires_confirmation=True,
                scenario=scenario,
                version=version,
                year=year,
                revenue_change_pct=revenue_change_pct,
                hiring_freeze_month=hiring_freeze_month,
                discretionary_opex_change_pct=discretionary_opex_change_pct,
                validated=True,
                message=(
                    f"Proposed assumptions validated against governance policy. "
                    f"Present this to the user for approval before calling again with confirmed=true."
                ),
            ).model_dump()

        # confirmed == True: perform the actual write.
        #
        # IMPORTANT: Oracle EPBCS writes data to real Account dimension
        # members (driver accounts), not arbitrary field names. The mapping
        # below from generic assumption names to real Account member names
        # is APPLICATION-SPECIFIC and must be filled in for GM_Plan before
        # this will work -- these are placeholders. Find the real driver
        # account names (e.g. via get_members('Account') or your Finance
        # team) and set them via EPM_ASSUMPTION_ACCOUNT_MAP, or edit the
        # mapping dict directly below.
        account_map = settings.assumption_account_map or {
            "revenue_change_pct": "Revenue_Change_Pct",  # placeholder -- replace with real Account member
            "hiring_freeze_month": "Hiring_Freeze_Month",  # placeholder -- replace with real Account member
            "discretionary_opex_change_pct": "Discretionary_Opex_Change_Pct",  # placeholder
        }

        assumptions = {
            "revenue_change_pct": revenue_change_pct,
            "hiring_freeze_month": hiring_freeze_month,
            "discretionary_opex_change_pct": discretionary_opex_change_pct,
        }

        rows = []
        for key, value in assumptions.items():
            if value is None:
                continue
            account_member = account_map.get(key)
            if not account_member:
                continue
            rows.append({"dimensions": ["Account"], "members": [[account_member]], "data": [value]})

        grid_request = {
            "gridDefinition": {
                "suppressMissingBlocks": True,
                "pov": {
                    "dimensions": ["HSP_View", "Scenario", "Version", settings.year_dimension_name],
                    "members": [["BaseData"], [scenario], [version], [year]],
                },
                "columns": [],
                "rows": rows,
            }
        }
        raw = _client.import_data_slice(plan_type="Plan1", request_body=grid_request)
        job_id = raw.get("jobId")
        log_write_result(
            tool="set_scenario_assumptions", user=user, scenario=scenario, version=version,
            success=True, job_id=str(job_id) if job_id else None,
        )
        return models.WriteConfirmationResult(
            scenario=scenario, version=version, written=True, job_id=str(job_id) if job_id else None, detail=raw
        ).model_dump()
    except Exception as exc:
        log_write_result(
            tool="set_scenario_assumptions", user=user, scenario=scenario, version=version,
            success=False, error=str(exc),
        )
        return _err(exc)


# ----------------------------------------------------------------------
# Phase 4 -- Agentic Execution
# ----------------------------------------------------------------------

def run_business_rule(
    rule_name: str,
    runtime_prompts: Optional[Dict[str, Any]] = None,
    scenario: Optional[str] = None,
    version: Optional[str] = None,
    year: Optional[str] = None,
    user: Optional[str] = None,
    confirmed: bool = False,
    session_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Execute a named EPBCS business rule / Groovy rule (e.g. Run_Downside_Forecast)
    with runtime prompts. Governance is enforced on the scenario/version the
    rule will calculate into, when provided. Requires confirmed=True, which
    the Copilot agent only sets after explicit user approval.

    `user` and `session_id`, if supplied, are already stamped onto every
    log line for this call by the `traced` decorator in server.py.
    """
    try:
        log_write_attempt(
            tool="run_business_rule",
            user=user,
            scenario=scenario,
            version=version,
            confirmed=confirmed,
            detail={"rule_name": rule_name, "runtime_prompts": runtime_prompts or {}},
        )

        if scenario and version:
            validate_write_request(WriteRequest(scenario=scenario, version=version, year=year, user=user))

        if not confirmed:
            return models.RunRuleResponse(
                rule_name=rule_name,
                detail={
                    "requires_confirmation": True,
                    "runtime_prompts": runtime_prompts or {},
                    "message": "Present this rule execution plan to the user before calling again with confirmed=true.",
                },
            ).model_dump()

        raw = _client.run_business_rule(rule_name, runtime_prompts)
        job_id = raw.get("jobId")
        log_write_result(
            tool="run_business_rule", user=user, scenario=scenario, version=version,
            success=True, job_id=str(job_id) if job_id else None,
        )
        return models.RunRuleResponse(
            rule_name=rule_name,
            job_id=str(job_id) if job_id else None,
            initial_status=str(raw.get("status", "SUBMITTED")),
            detail=raw,
        ).model_dump()
    except Exception as exc:
        log_write_result(
            tool="run_business_rule", user=user, scenario=scenario, version=version,
            success=False, error=str(exc),
        )
        return _err(exc)


def get_job_status(job_id: str) -> Dict[str, Any]:
    """
    Check the status of an asynchronous EPBCS job (business rule, ruleset,
    or data import/export). The agent must call this until status is
    terminal, and must never report success before COMPLETED.
    """
    try:
        result = _client.get_job_status(job_id)
        is_terminal = result.status in EpmClient.TERMINAL_SUCCESS | EpmClient.TERMINAL_FAILURE
        is_success = result.status in EpmClient.TERMINAL_SUCCESS
        return models.JobStatusResponse(
            job_id=result.job_id,
            status=result.status,
            is_terminal=is_terminal,
            is_success=is_success,
            detail=result.details,
        ).model_dump()
    except Exception as exc:
        return _err(exc)


def wait_for_job_completion(job_id: str, max_wait_seconds: Optional[int] = None) -> Dict[str, Any]:
    """
    Poll a job until it reaches a terminal state OR `max_wait_seconds`
    elapses, whichever comes first (default: EPM_JOB_POLL_MAX_WAIT_PER_CALL_SECONDS,
    90s) -- deliberately bounded well under typical gateway/reverse-proxy/MCP
    client timeouts so a long-running business rule doesn't look like a
    hung tool call.

    If the job is still running when the bound is reached, this returns a
    non-error, non-terminal result (is_terminal=False) with a message
    telling the caller to call this tool again with the same job_id --
    it does NOT raise. Never report success to the end user before
    is_terminal AND is_success are both true.
    """
    try:
        result = _client.wait_for_job(job_id, max_wait_seconds=max_wait_seconds)
        is_terminal = result.status in EpmClient.TERMINAL_SUCCESS | EpmClient.TERMINAL_FAILURE
        is_success = result.status in EpmClient.TERMINAL_SUCCESS
        detail = dict(result.details)
        if not is_terminal:
            detail["message"] = (
                f"Job {job_id} is still {result.status} after waiting. Call "
                "wait_for_job_completion again with the same job_id to keep checking "
                "-- do not report this as failed or as complete."
            )
        return models.JobStatusResponse(
            job_id=result.job_id,
            status=result.status,
            is_terminal=is_terminal,
            is_success=is_success,
            detail=detail,
        ).model_dump()
    except Exception as exc:
        return _err(exc)


def get_write_governance_policy() -> Dict[str, Any]:
    """Return the current write governance policy (writable/protected scenarios & versions)."""
    return {"ok": True, **describe_policy()}
