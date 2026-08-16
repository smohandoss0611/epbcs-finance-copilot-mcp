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

    def _request(self, method: str, path: str, **kwargs) -> Dict[str, Any]:
        with self._client() as client:
            try:
                resp = client.request(method, path, **kwargs)
            except httpx.RequestError as exc:
                raise EpmApiError(f"Network error calling EPM REST API: {exc}") from exc

        if resp.status_code >= 400:
            try:
                payload = resp.json()
            except Exception:
                payload = resp.text
            raise EpmApiError(
                f"EPM REST API call failed [{resp.status_code}] {method} {path}: {payload}",
                status_code=resp.status_code,
                payload=payload,
            )

        if not resp.content:
            return {}

        content_type = resp.headers.get("content-type", "")
        if "application/json" not in content_type:
            # Oracle EPM sometimes returns a 200/302-followed-to-200 HTML page
            # (e.g. a login/SSO page) instead of JSON when auth didn't actually
            # succeed for this endpoint, or the URL/path is subtly wrong.
            snippet = resp.text[:300].replace("\n", " ")
            raise EpmApiError(
                f"EPM REST API returned non-JSON content (content-type={content_type!r}) "
                f"for {method} {resp.url}. This usually means the request was redirected "
                f"to a login page or the endpoint path is incorrect. Response preview: {snippet}",
                status_code=resp.status_code,
                payload=resp.text,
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
        """
        body = {
            "jobType": "RULES",
            "jobName": rule_name,
            "parameters": {
                "ruleName": rule_name,
                **({"runtimePrompts": runtime_prompts} if runtime_prompts else {}),
            },
        }
        return self._request("POST", "/jobs", json=body)

    def run_ruleset(self, ruleset_name: str, runtime_prompts: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        body = {
            "jobType": "RULESET",
            "jobName": ruleset_name,
            "parameters": {
                "rulesetName": ruleset_name,
                **({"runtimePrompts": runtime_prompts} if runtime_prompts else {}),
            },
        }
        return self._request("POST", "/jobs", json=body)

    def get_job_status(self, job_id: str) -> JobResult:
        data = self._request("GET", f"/jobs/{job_id}")
        status = str(data.get("status") or data.get("jobStatus") or "UNKNOWN").upper()
        return JobResult(job_id=str(job_id), status=status, details=data)

    def wait_for_job(
        self,
        job_id: str,
        poll_interval_seconds: Optional[int] = None,
        timeout_seconds: Optional[int] = None,
    ) -> JobResult:
        """
        Poll a job until it reaches a terminal state. Raises JobTimeoutError
        if the timeout elapses first. Never returns a "success" result for a
        non-terminal or failed job -- callers must check `.status` regardless.
        """
        interval = poll_interval_seconds or settings.job_poll_interval_seconds
        timeout = timeout_seconds or settings.job_poll_timeout_seconds
        start = time.monotonic()

        while True:
            result = self.get_job_status(job_id)
            if result.status in self.TERMINAL_SUCCESS or result.status in self.TERMINAL_FAILURE:
                return result

            if time.monotonic() - start > timeout:
                raise JobTimeoutError(
                    f"Job {job_id} did not reach a terminal state within {timeout}s "
                    f"(last status: {result.status})"
                )
            time.sleep(interval)
