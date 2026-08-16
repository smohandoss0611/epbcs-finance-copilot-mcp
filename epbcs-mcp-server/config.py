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
    EPM_JOB_POLL_TIMEOUT_SECONDS    default 900 (15 minutes)

Governance:
    EPM_WRITABLE_SCENARIOS     comma-separated list, default "Downside,Upside,WhatIf"
    EPM_WRITABLE_VERSIONS      comma-separated list, default "Working"
    EPM_PROTECTED_SCENARIOS    comma-separated list, default "Actual"
    EPM_PROTECTED_VERSIONS     comma-separated list, default "Final,Approved"
    EPM_LOCKED_PERIODS         comma-separated list of locked period names (optional)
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
    verify_tls: bool = field(default_factory=lambda: _env("EPM_VERIFY_TLS", "true").lower() != "false")

    def uses_key_vault(self) -> bool:
        return bool(self.key_vault_url)


settings = Settings()
