"""
epm_client.py
-------------
Thin, typed wrapper around Oracle EPM Cloud's Planning REST API (v3) for
EPBCS. This is the ONLY module that speaks HTTP to Oracle. Everything above
it (tools.py) works with structured Python objects.

Notes on Oracle endpoints:
- Oracle's Planning REST API v3 base path is typically:
      {EPM_URL}/HyperionPlanning/rest/v3/applications/{application}
- Long-running operations (business rules, rulesets, data slice import/export
  in some pod versions) are executed asynchronously and return a `jobId`.
  The caller must poll `/jobs/{jobId}` until status is COMPLETED/ERROR/FAILED.
- Exact payload shapes vary slightly by Oracle EPM release. The shapes below
  follow the documented v3 Planning REST API and are the integration point
  to adjust first if your pod's API version differs.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import httpx

from auth import AuthenticatedClientFactory
from config import settings
from logging_config.transactions import log_transaction

logger = logging.getLogger("epbcs_mcp.epm_client")


class EpmApiError(RuntimeError):
    """Raised on any non-success response from Oracle EPM REST APIs."""

    def __init__(self, message: str, status_code: Optional[int] = None, payload: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload


class JobTimeoutError(RuntimeError):
    pass


@dataclass
class JobResult:
    job_id: str
    status: str  # e.g. PENDING, PROCESSING, COMPLETED, ERROR, FAILED, CANCELLED
    details: Dict[str, Any]


class EpmClient:
    """Synchronous client for Oracle EPM Planning REST API v3 (EPBCS)."""

    TERMINAL_SUCCESS = {"COMPLETED", "SUCCESS", "SUCCEEDED"}
    TERMINAL_FAILURE = {"ERROR", "FAILED", "CANCELLED", "CANCELED"}

    def __init__(self, application: Optional[str] = None):
        self.application = application or settings.epm_application
        base = settings.epm_url.rstrip("/") + f"/HyperionPlanning/rest/v3/applications/{self.application}"
        self._factory = AuthenticatedClientFactory(base_url=base)

    # ---- low-level helpers -------------------------------------------------

    def _client(self) -> httpx.Client:
        return self._factory.build()

    def _request(self, method: str, path: str, timeout: Optional[float] = None, **kwargs) -> Dict[str, Any]:
        """
        Issue one HTTP request to Oracle EPM, with:
          - an optional per-call `timeout` override (read/write/pool timeout in
            seconds; connect timeout is always the shorter EPM_HTTP_CONNECT_TIMEOUT_SECONDS)
            -- used by run_business_rule/run_ruleset, which need longer than the
            default because Oracle validates/compiles the rule before returning a jobId.
          - automatic retry (with backoff) ONLY for GET requests that hit a timeout
            or connection error. POST/PUT/DELETE are never auto-retried here: if we
            never saw the response, we don't know whether Oracle already created the
            job / wrote the data, and retrying could double-submit a business rule or
            duplicate a write.
        """
        max_retries = settings.http_max_retries if method.upper() == "GET" else 0
        attempt = 0
        request_kwargs = dict(kwargs)
        if timeout is not None:
            request_kwargs["timeout"] = httpx.Timeout(
                connect=settings.request_connect_timeout_seconds,
                read=timeout, write=timeout, pool=timeout,
            )

        while True:
            attempt += 1
            start = time.monotonic()
            try:
                with self._client() as client:
                    resp = client.request(method, path, **request_kwargs)
                break
            except httpx.TimeoutException as exc:
                elapsed_ms = (time.monotonic() - start) * 1000
                if attempt <= max_retries:
                    log_transaction(
                        method, path, status_code=None, elapsed_ms=elapsed_ms,
                        success=False, error=f"Timeout (attempt {attempt}/{max_retries + 1}), retrying: {exc}",
                        application=self.application,
                    )
                    time.sleep(settings.http_retry_backoff_seconds * attempt)
                    continue
                log_transaction(
                    method, path, status_code=None, elapsed_ms=elapsed_ms,
                    success=False, error=f"Timeout after {attempt} attempt(s): {exc}", application=self.application,
                )
                write_hint = (
                    " This was a write request -- Oracle may have already received it even "
                    "though we never got a response. Check get_job_status (for a rule/job) or "
                    "the EPBCS Jobs console before resubmitting, to avoid duplicating the action."
                    if method.upper() != "GET" else ""
                )
                raise EpmApiError(
                    f"EPM REST API call timed out calling {method} {path} "
                    f"(after {attempt} attempt(s), ~{elapsed_ms:.0f}ms on the last one)."
                    f"{write_hint} If this happens consistently, increase EPM_HTTP_TIMEOUT_SECONDS "
                    f"(or EPM_JOB_SUBMIT_TIMEOUT_SECONDS for business rule submission)."
                ) from exc
            except httpx.RequestError as exc:
                log_transaction(
                    method, path, status_code=None, elapsed_ms=(time.monotonic() - start) * 1000,
                    success=False, error=f"Network error: {exc}", application=self.application,
                )
                raise EpmApiError(f"Network error calling EPM REST API: {exc}") from exc

        elapsed_ms = (time.monotonic() - start) * 1000

        if resp.status_code >= 400:
            try:
                payload = resp.json()
            except Exception:
                payload = resp.text
            log_transaction(
                method, path, status_code=resp.status_code, elapsed_ms=elapsed_ms,
                success=False, error=f"HTTP {resp.status_code}", application=self.application,
            )
            raise EpmApiError(
                f"EPM REST API call failed [{resp.status_code}] {method} {path}: {payload}",
                status_code=resp.status_code,
                payload=payload,
            )

        if not resp.content:
            log_transaction(
                method, path, status_code=resp.status_code, elapsed_ms=elapsed_ms,
                success=True, application=self.application,
            )
            return {}

        content_type = resp.headers.get("content-type", "")
        if "application/json" not in content_type:
            # Oracle EPM sometimes returns a 200/302-followed-to-200 HTML page
            # (e.g. a login/SSO page) instead of JSON when auth didn't actually
            # succeed for this endpoint, or the URL/path is subtly wrong.
            snippet = resp.text[:300].replace("\n", " ")
            log_transaction(
                method, path, status_code=resp.status_code, elapsed_ms=elapsed_ms,
                success=False, error=f"non-JSON content-type={content_type!r}", application=self.application,
            )
            raise EpmApiError(
                f"EPM REST API returned non-JSON content (content-type={content_type!r}) "
                f"for {method} {resp.url}. This usually means the request was redirected "
                f"to a login page or the endpoint path is incorrect. Response preview: {snippet}",
                status_code=resp.status_code,
                payload=resp.text,
            )

        log_transaction(
            method, path, status_code=resp.status_code, elapsed_ms=elapsed_ms,
            success=True, application=self.application,
        )

        try:
            return resp.json()
        except ValueError:
            return {"raw": resp.text}

    # ---- metadata ------------------------------------------------------

    def get_application_summary(self) -> Dict[str, Any]:
        return self._request("GET", "")

    def get_plan_types(self) -> Dict[str, Any]:
        return self._request("GET", "/plantypes")

    def get_dimensions(self, plan_type: str) -> Dict[str, Any]:
        return self._request("GET", f"/plantypes/{plan_type}/dimensions")

    def get_dimension_hierarchy(self, plan_type: str, dimension: str) -> Dict[str, Any]:
        return self._request(
            "GET", f"/plantypes/{plan_type}/dimensions/{dimension}/hierarchies"
        )

    def get_members(self, dimension: str, parent: Optional[str] = None) -> Dict[str, Any]:
        """
        List members of a dimension. Oracle's Planning REST API v3 does not
        expose a flat "list all members" collection endpoint -- instead you
        fetch a specific member's record, or that member's descendants:

            GET /dimensions/{dim}/members/{memberName}
            GET /dimensions/{dim}/members/{memberName}/descendants

        If `parent` is given, we fetch that member's descendants directly.
        If not, we assume the dimension's root/top member shares the
        dimension's own name (a common EPBCS convention, e.g. dimension
        "Entity" with top member "Entity") and try its descendants; if that
        specific member doesn't exist under that name, we fall back to
        fetching the member record for the dimension name itself, which at
        minimum returns the top member's own children.
        """
        anchor = parent or dimension
        try:
            return self._request("GET", f"/dimensions/{dimension}/members/{anchor}/descendants")
        except EpmApiError as exc:
            if exc.status_code != 404:
                raise
            # Fall back to the member's own record (includes immediate children)
            return self._request("GET", f"/dimensions/{dimension}/members/{anchor}")

    def get_member(self, dimension: str, member: str) -> Dict[str, Any]:
        """Get a single member's record: aliases, parent, children, level, storage type, etc."""
        return self._request("GET", f"/dimensions/{dimension}/members/{member}")

    def validate_member(self, dimension: str, member: str) -> bool:
        """Best-effort validation that a member exists in the given dimension."""
        try:
            self.get_member(dimension, member)
            return True
        except EpmApiError as exc:
            if exc.status_code == 404:
                return False
            raise

    # ---- data retrieval --------------------------------------------------

    def export_data_slice(self, plan_type: str, request_body: Dict[str, Any]) -> Dict[str, Any]:
        """
        Export a data slice. `request_body` must follow Oracle's documented
        Export Data Slice contract:
            {
              "exportPlanningData": false,
              "gridDefinition": {
                "suppressMissingBlocks": true,
                "suppressMissingRows": true,
                "suppressMissingColumns": true,
                "pov": {"dimensions": [...], "members": [[...], ...]},
                "columns": [{"dimensions": [...], "members": [[...]]}, ...],
                "rows": [{"dimensions": [...], "members": [[...]]}, ...]
              }
            }
        See tools.py:_build_grid_definition for how this is constructed from
        simple Scenario/Version/Year/Account/... parameters.
        """
        return self._request(
            "POST",
            f"/plantypes/{plan_type}/exportdataslice",
            json=request_body,
        )

    def get_form_data(self, form_name: str) -> Dict[str, Any]:
        return self._request("GET", f"/forms/{form_name}")

    def export_form_data(self, form_name: str, pov: Dict[str, Any]) -> Dict[str, Any]:
        return self._request("POST", f"/forms/{form_name}/exportdata", json={"pov": pov})

    # ---- controlled writes -------------------------------------------------

    def import_data_slice(self, plan_type: str, request_body: Dict[str, Any]) -> Dict[str, Any]:
        """
        Import (write) a data slice. Only ever called by tools.py AFTER
        governance validation + explicit user confirmation. `request_body`
        follows the same gridDefinition contract as export_data_slice, with
        a `data` value included per row entry to be written.
        """
        return self._request(
            "POST",
            f"/plantypes/{plan_type}/importdataslice",
            json=request_body,
        )

    # ---- business rules / jobs -----------------------------------------

    def run_business_rule(
        self, rule_name: str, runtime_prompts: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Submit a business rule / Groovy rule for execution. Oracle EPM runs
        this as an async job. Returns the initial job payload (contains jobId).

        Uses EPM_JOB_SUBMIT_TIMEOUT_SECONDS (longer than the default HTTP
        timeout) rather than the default -- Oracle validates/compiles the
        rule before returning a jobId, which routinely takes longer than a
        plain metadata GET and was the main cause of this call timing out.
        """
        body = {
            "jobType": "RULES",
            "jobName": rule_name,
            "parameters": {
                "ruleName": rule_name,
                **({"runtimePrompts": runtime_prompts} if runtime_prompts else {}),
            },
        }
        return self._request("POST", "/jobs", json=body, timeout=settings.job_submit_timeout_seconds)

    def run_ruleset(self, ruleset_name: str, runtime_prompts: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        body = {
            "jobType": "RULESET",
            "jobName": ruleset_name,
            "parameters": {
                "rulesetName": ruleset_name,
                **({"runtimePrompts": runtime_prompts} if runtime_prompts else {}),
            },
        }
        return self._request("POST", "/jobs", json=body, timeout=settings.job_submit_timeout_seconds)

    def get_job_status(self, job_id: str) -> JobResult:
        data = self._request("GET", f"/jobs/{job_id}")
        status = str(data.get("status") or data.get("jobStatus") or "UNKNOWN").upper()
        return JobResult(job_id=str(job_id), status=status, details=data)

    def wait_for_job(
        self,
        job_id: str,
        poll_interval_seconds: Optional[int] = None,
        max_wait_seconds: Optional[int] = None,
        timeout_seconds: Optional[int] = None,
    ) -> JobResult:
        """
        Poll a job, returning as soon as it reaches a terminal state OR
        `max_wait_seconds` elapses, whichever comes first.

        IMPORTANT: this deliberately does NOT block for the full
        EPM_JOB_POLL_TIMEOUT_SECONDS ceiling by default. A single MCP tool
        call blocking for minutes will get killed by whatever sits in front
        of this server (ngrok, an API gateway, Copilot Studio's own
        connector timeout) long before Oracle actually finishes -- which is
        what was previously surfacing as "run_business_rule times out."
        Instead, if the job is still running when `max_wait_seconds` is
        reached, this returns a non-terminal JobResult (status as reported
        by Oracle, e.g. PROCESSING) rather than raising -- callers should
        call again with the same job_id to keep checking.

        `timeout_seconds`, if explicitly passed, is an absolute ceiling
        across repeated internal polls within THIS call only (defaults to
        EPM_JOB_POLL_TIMEOUT_SECONDS) -- JobTimeoutError is only ever raised
        if that much time passes without a terminal state, which requires a
        caller to explicitly ask for a long single-call wait.
        """
        interval = poll_interval_seconds or settings.job_poll_interval_seconds
        hard_ceiling = timeout_seconds or settings.job_poll_timeout_seconds
        soft_ceiling = min(
            max_wait_seconds if max_wait_seconds is not None else settings.job_poll_max_wait_per_call_seconds,
            hard_ceiling,
        )
        start = time.monotonic()

        while True:
            result = self.get_job_status(job_id)
            if result.status in self.TERMINAL_SUCCESS or result.status in self.TERMINAL_FAILURE:
                return result

            elapsed = time.monotonic() - start
            if elapsed > hard_ceiling:
                raise JobTimeoutError(
                    f"Job {job_id} did not reach a terminal state within {hard_ceiling}s "
                    f"(last status: {result.status})"
                )
            if elapsed > soft_ceiling:
                # Not an error -- just hand control back so this doesn't block
                # a single MCP call/gateway connection indefinitely.
                return result

            time.sleep(min(interval, max(soft_ceiling - elapsed, 0.1)))
