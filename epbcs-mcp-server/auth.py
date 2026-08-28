"""
auth.py
-------
Resolves Oracle EPBCS credentials securely and builds an authenticated
HTTP session for the EPM REST client.

Two strategies are supported:

1. Azure Key Vault (recommended for TEST/PROD)
   - Uses azure-identity's DefaultAzureCredential (managed identity in Azure,
     or developer credentials locally) -- no secret ever lives in this repo
     or in plain environment variables.
   - Requires: AZURE_KEY_VAULT_URL, AZURE_KEY_VAULT_SECRET_USER, AZURE_KEY_VAULT_SECRET_PASS

2. Environment variables (DEV only)
   - EPM_USERNAME / EPM_PASSWORD
   - Intended for local development against a DEV pod. Do not use in PROD.

Credentials are cached in-process for a short TTL to avoid hammering Key
Vault, and are never logged.
"""

from __future__ import annotations

import time
import logging
from dataclasses import dataclass
from typing import Optional, Tuple

import httpx

from config import settings

logger = logging.getLogger("epbcs_mcp.auth")

_CACHE_TTL_SECONDS = 300
_cached_credentials: Optional[Tuple[str, str, float]] = None  # (user, pass, fetched_at)


class CredentialError(RuntimeError):
    pass


def _fetch_from_key_vault() -> Tuple[str, str]:
    try:
        from azure.identity import DefaultAzureCredential
        from azure.keyvault.secrets import SecretClient
    except ImportError as exc:  # pragma: no cover
        raise CredentialError(
            "azure-identity / azure-keyvault-secrets are not installed. "
            "Run: pip install azure-identity azure-keyvault-secrets"
        ) from exc

    credential = DefaultAzureCredential()
    client = SecretClient(vault_url=settings.key_vault_url, credential=credential)

    user = client.get_secret(settings.key_vault_secret_user).value
    password = client.get_secret(settings.key_vault_secret_pass).value

    if not user or not password:
        raise CredentialError("Key Vault returned an empty EPM username or password secret.")

    return user, password


def _fetch_from_env() -> Tuple[str, str]:
    if settings.env.upper() == "PROD":
        logger.warning(
            "PROD environment is using environment-variable credentials instead of "
            "Azure Key Vault. This is strongly discouraged."
        )
    if not settings.epm_username or not settings.epm_password:
        raise CredentialError(
            "No EPM credentials available. Set EPM_USERNAME/EPM_PASSWORD, or configure "
            "AZURE_KEY_VAULT_URL + AZURE_KEY_VAULT_SECRET_USER + AZURE_KEY_VAULT_SECRET_PASS."
        )
    return settings.epm_username, settings.epm_password


def get_epm_credentials(force_refresh: bool = False) -> Tuple[str, str]:
    """Return (username, password) for the target EPM pod, using cache."""
    global _cached_credentials

    now = time.time()
    if (
        not force_refresh
        and _cached_credentials is not None
        and now - _cached_credentials[2] < _CACHE_TTL_SECONDS
    ):
        return _cached_credentials[0], _cached_credentials[1]

    if settings.uses_key_vault():
        user, password = _fetch_from_key_vault()
    else:
        user, password = _fetch_from_env()

    _cached_credentials = (user, password, now)
    return user, password


@dataclass
class AuthenticatedClientFactory:
    """Builds httpx clients pre-configured with EPM basic auth.

    Oracle EPM Cloud REST APIs (Planning REST API v3) accept HTTP Basic Auth
    over TLS for service-account style integrations, which is what MCP tool
    calls use here. If your pod requires IDCS/OCI IAM OAuth2 instead, swap
    the `auth` construction below for a bearer-token flow (see README).
    """

    base_url: str

    def build(self) -> httpx.Client:
        user, password = get_epm_credentials()
        return httpx.Client(
            base_url=self.base_url,
            auth=(user, password),
            timeout=httpx.Timeout(
                connect=settings.request_connect_timeout_seconds,
                read=settings.request_timeout_seconds,
                write=settings.request_timeout_seconds,
                pool=settings.request_timeout_seconds,
            ),
            verify=settings.verify_tls,
            headers={"Accept": "application/json"},
            follow_redirects=True,
        )
