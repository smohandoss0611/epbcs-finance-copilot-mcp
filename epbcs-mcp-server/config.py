"""
config.py
---------
Environment-driven configuration for the Oracle EPBCS MCP Server.

No credentials are ever hard-coded. Configuration is loaded from environment
variables, optionally backed by Azure Key Vault for production secrets.

Required environment variables:

    EPM_ENV               DEV | TEST | PROD          (default: DEV)
    EPM_URL                Base URL of the Oracle EPM Cloud instance
                            e.g. https://<pod>.epm.oraclecloud.com
    EPM_APPLICATION         Oracle EPBCS application name
    EPM_IDENTITY_DOMAIN     Oracle Identity Domain (if applicable, older pods)

Authentication (choose ONE strategy):

    Basic auth (dev/test only, discouraged for PROD):
        EPM_USERNAME
        EPM_PASSWORD

    Azure Key Vault (recommended for PROD):
        AZURE_KEY_VAULT_URL          e.g. https://myvault.vault.azure.net/
        AZURE_KEY_VAULT_SECRET_USER  name of secret holding EPM username
        AZURE_KEY_VAULT_SECRET_PASS  name of secret holding EPM password
        (Azure auth itself uses DefaultAzureCredential -- managed identity,
         environment credentials, or az-cli login. No secret is stored here.)

Job polling:
    EPM_JOB_POLL_INTERVAL_SECONDS   default 5
    EPM_JOB_POLL_TIMEOUT_SECONDS    default 900 (15 minutes) -- absolute ceiling if a
                                     caller explicitly asks wait_for_job_completion to
                                     wait that long via max_wait_seconds
    EPM_JOB_POLL_MAX_WAIT_PER_CALL_SECONDS   default 90 -- how long a single
                                     wait_for_job_completion tool call blocks before
                                     returning control, even if the job isn't done yet.
                                     Kept well under typical gateway/reverse-proxy/MCP
                                     client timeouts (ngrok, APIM, Copilot Studio) so a
                                     long-running business rule doesn't look like a
                                     hung/timed-out tool call -- the tool instead returns
                                     a "still processing" result and the caller polls
                                     again with the same job_id.

HTTP timeouts (see epm_client.py):
    EPM_HTTP_TIMEOUT_SECONDS        default 60  -- read/write timeout for ordinary
                                     metadata/data calls (GETs, data slice import/export)
    EPM_HTTP_CONNECT_TIMEOUT_SECONDS default 10 -- separate, shorter connect timeout
    EPM_JOB_SUBMIT_TIMEOUT_SECONDS  default 120 -- read timeout specifically for
                                     submitting a business rule/ruleset job (POST /jobs).
                                     Oracle validates/compiles the rule before returning
                                     a jobId, which can take longer than a plain metadata
                                     GET -- this was the main cause of run_business_rule
                                     timing out under the old single 60s timeout.
    EPM_HTTP_MAX_RETRIES            default 2   -- retries ONLY for idempotent GET
                                     requests on timeout/connection error, with backoff.
                                     Never applied to POST/write calls (import_data_slice,
                                     run_business_rule, run_ruleset) -- retrying a POST
                                     whose response we never saw risks double-submitting
                                     a write or re-running a business rule.
    EPM_HTTP_RETRY_BACKOFF_SECONDS  default 2   -- base backoff between GET retries

Governance:
    EPM_WRITABLE_SCENARIOS     comma-separated list, default "Downside,Upside,WhatIf"
    EPM_WRITABLE_VERSIONS      comma-separated list, default "Working"
    EPM_PROTECTED_SCENARIOS    comma-separated list, default "Actual"
    EPM_PROTECTED_VERSIONS     comma-separated list, default "Final,Approved"
    EPM_LOCKED_PERIODS         comma-separated list of locked period names (optional)

Logging -- one file, logs/epbcs_mcp.log by default (see logging_config/
package for the implementation). Every tool call, every Oracle transaction,
and every write-governance decision lands in this same file, each tagged
with its own logger name (epbcs_mcp.calls / .transactions / .audit / ...)
and an event prefix (CALL_*, TXN_*, WRITE_*) so they're easy to grep out
individually, plus a shared trace_id/session_id to correlate everything
that happened during one call or one user session:
    EPM_LOG_LEVEL           DEBUG | INFO | WARNING | ERROR      (default: INFO)
    EPM_LOG_DIR             Directory for the log file          (default: ./logs)
    EPM_LOG_FILE            Log file name                       (default: epbcs_mcp.log)
    EPM_LOG_MAX_BYTES       Max size before rotation             (default: 5_000_000)
    EPM_LOG_BACKUP_COUNT    Number of rotated files to keep      (default: 5)
    EPM_LOG_TO_CONSOLE      "true" | "false"                     (default: true)
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import List

# Load a .env file automatically so EPM_URL/EPM_APPLICATION/etc. are available
# regardless of how this module ends up being imported (direct script, MCP
# Inspector subprocess, Copilot Studio process spawn, etc.) without relying
# on the parent shell having exported variables first.
#
# Resolution order:
#   1. EPBCS_ENV_FILE, if explicitly set (e.g. EPBCS_ENV_FILE=.env.prod)
#   2. .env.<EPM_ENV lowercased>, if EPM_ENV is already set (e.g. .env.test)
#   3. .env in the current directory
#   4. .env.dev as a final default for local development
try:
    from dotenv import load_dotenv

    _env_file = os.environ.get("EPBCS_ENV_FILE") or (
        f".env.{os.environ.get('EPM_ENV', '').lower()}" if os.environ.get("EPM_ENV") else None
    )
    for _candidate in filter(None, [_env_file, ".env", ".env.dev"]):
        if os.path.exists(_candidate):
            load_dotenv(_candidate, override=False)
            break
except ImportError:  # python-dotenv not installed -- fall back to shell env only
    pass


def _split_csv(value: str) -> List[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


def _parse_json_map(value: str) -> dict:
    if not value:
        return {}
    import json

    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, dict) else {}
    except ValueError:
        return {}


def _env(name: str, default: str | None = None, required: bool = False) -> str:
    val = os.environ.get(name, default)
    if required and not val:
        raise RuntimeError(
            f"Missing required environment variable: {name}. "
            "See config.py module docstring for the full list of required settings."
        )
    return val or ""


@dataclass(frozen=True)
class Settings:
    env: str = field(default_factory=lambda: _env("EPM_ENV", "DEV"))

    epm_url: str = field(default_factory=lambda: _env("EPM_URL", required=True))
    epm_application: str = field(default_factory=lambda: _env("EPM_APPLICATION", required=True))
    epm_identity_domain: str = field(default_factory=lambda: _env("EPM_IDENTITY_DOMAIN", ""))

    # Basic auth (dev/test)
    epm_username: str = field(default_factory=lambda: _env("EPM_USERNAME", ""))
    epm_password: str = field(default_factory=lambda: _env("EPM_PASSWORD", ""))

    # Azure Key Vault (prod)
    key_vault_url: str = field(default_factory=lambda: _env("AZURE_KEY_VAULT_URL", ""))
    key_vault_secret_user: str = field(default_factory=lambda: _env("AZURE_KEY_VAULT_SECRET_USER", "epm-username"))
    key_vault_secret_pass: str = field(default_factory=lambda: _env("AZURE_KEY_VAULT_SECRET_PASS", "epm-password"))

    job_poll_interval_seconds: int = field(default_factory=lambda: int(_env("EPM_JOB_POLL_INTERVAL_SECONDS", "5")))
    job_poll_timeout_seconds: int = field(default_factory=lambda: int(_env("EPM_JOB_POLL_TIMEOUT_SECONDS", "900")))
    job_poll_max_wait_per_call_seconds: int = field(
        default_factory=lambda: int(_env("EPM_JOB_POLL_MAX_WAIT_PER_CALL_SECONDS", "90"))
    )

    writable_scenarios: List[str] = field(
        default_factory=lambda: _split_csv(_env("EPM_WRITABLE_SCENARIOS", "Downside,Upside,WhatIf"))
    )
    writable_versions: List[str] = field(
        default_factory=lambda: _split_csv(_env("EPM_WRITABLE_VERSIONS", "Working"))
    )
    protected_scenarios: List[str] = field(
        default_factory=lambda: _split_csv(_env("EPM_PROTECTED_SCENARIOS", "Actual"))
    )
    protected_versions: List[str] = field(
        default_factory=lambda: _split_csv(_env("EPM_PROTECTED_VERSIONS", "Final,Approved"))
    )
    locked_periods: List[str] = field(
        default_factory=lambda: _split_csv(_env("EPM_LOCKED_PERIODS", ""))
    )

    # Maps the generic scenario-assumption names Copilot uses to the REAL
    # Account dimension member names in your EPBCS application. See above.
    assumption_account_map: dict = field(
        default_factory=lambda: _parse_json_map(_env("EPM_ASSUMPTION_ACCOUNT_MAP", ""))
    )

    # The real name of the "fiscal year" dimension in your application.
    # Oracle EPBCS apps commonly use "Year" or "Years" -- this varies by
    # build (e.g. GM_Plan uses "Years"). Confirm with get_dimensions() and
    # override here if different.
    year_dimension_name: str = field(default_factory=lambda: _env("EPM_YEAR_DIMENSION_NAME", "Years"))

    request_timeout_seconds: int = field(default_factory=lambda: int(_env("EPM_HTTP_TIMEOUT_SECONDS", "60")))
    request_connect_timeout_seconds: int = field(
        default_factory=lambda: int(_env("EPM_HTTP_CONNECT_TIMEOUT_SECONDS", "10"))
    )
    job_submit_timeout_seconds: int = field(
        default_factory=lambda: int(_env("EPM_JOB_SUBMIT_TIMEOUT_SECONDS", "120"))
    )
    http_max_retries: int = field(default_factory=lambda: int(_env("EPM_HTTP_MAX_RETRIES", "2")))
    http_retry_backoff_seconds: float = field(
        default_factory=lambda: float(_env("EPM_HTTP_RETRY_BACKOFF_SECONDS", "2"))
    )
    verify_tls: bool = field(default_factory=lambda: _env("EPM_VERIFY_TLS", "true").lower() != "false")

    def uses_key_vault(self) -> bool:
        return bool(self.key_vault_url)


settings = Settings()
