# Oracle EPBCS Finance Planning Assistant — MCP Server + Copilot Studio Agent

An MCP server that wraps Oracle EPM (EPBCS) REST APIs with **governed,
business-oriented tools**, designed to sit behind a Microsoft Copilot Studio
agent so Finance users can query, analyze, and (with approval) update EPBCS
scenarios through natural language.

```
Finance User
     │
     v
Microsoft Copilot Studio Agent  (copilot_studio/agent_instructions.md)
     │  MCP (streamable-HTTP)
     v
MCP Server  (server.py → tools.py → governance.py → epm_client.py)
     │  Oracle EPM REST API v3
     v
Oracle EPBCS
     ├─ Planning Cubes
     ├─ Forms
     ├─ Dimensions
     ├─ Business Rules
     └─ Forecast Data
```

Smart View continues to work independently as the detailed Excel planning
interface — this agent is an additional, governed conversational layer, not
a replacement.

## Project layout

```
config.py       Environment configuration (DEV/TEST/PROD), no hard-coded secrets
auth.py         Credential resolution: env vars (DEV) or Azure Key Vault (TEST/PROD)
epm_client.py   Low-level Oracle EPM REST API v3 client (metadata, data, jobs)
governance.py   Write governance: protected vs. writable Scenario/Version policy
models.py       Pydantic response models -> structured JSON for Copilot
tools.py        Business-oriented governed tool implementations
server.py       MCP server entry point; registers all tools via FastMCP
copilot_studio/
  agent_instructions.md      System instructions to paste into the Copilot Studio agent
  mcp_connector_setup.md     How to wire Copilot Studio to this MCP server
requirements.txt
.env.example
```

## Why not `write_any_cell()` / `execute_any_rule()`

Per design, this server exposes only named, business-scoped tools
(`set_scenario_assumptions`, `run_business_rule` with governance checks).
There is no generic "write anywhere" or "run any rule" tool — every write
path is validated against `governance.py` before it can touch Oracle EPM,
and every write requires a two-step confirm flow (see below).

## Write safety model

1. **Governance (`governance.py`)** — default-deny. Writes are only allowed
   where `Scenario` is in `EPM_WRITABLE_SCENARIOS` (default: Downside,
   Upside, WhatIf) AND `Version` is in `EPM_WRITABLE_VERSIONS` (default:
   Working), and neither is in the protected lists
   (`Actual`, `Final`, `Approved`, locked periods).
2. **Confirmation gate** — `set_scenario_assumptions` and `run_business_rule`
   both take a `confirmed: bool = False` parameter. The first call only
   validates and returns a proposal; nothing is written. The Copilot agent
   must present that proposal to the user verbatim and only call again with
   `confirmed=true` after explicit approval.
3. **Job monitoring** — business rules run as asynchronous Oracle jobs.
   `get_job_status` / `wait_for_job_completion` must return a terminal
   `COMPLETED` status before results are reported as final; `ERROR` /
   `FAILED` / `CANCELLED` are surfaced to the user, never silently retried
   or hidden.
4. **Result validation** — after a rule completes, the agent re-queries
   EPBCS (`query_finance_data` / `compare_scenarios`) for the actual
   calculated values. The LLM never performs the forecast calculation
   itself; Oracle EPBCS remains the sole calculation engine.

## Setup

```bash
cd epbcs-mcp-server
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env.dev   # fill in EPM_URL / EPM_APPLICATION / credentials
export $(grep -v '^#' .env.dev | xargs)   # or use python-dotenv / your process manager
```

Run locally over stdio (for MCP Inspector / local testing):

```bash
python server.py
```

Run over streamable-HTTP (for Copilot Studio):

```bash
python server.py --http --host 0.0.0.0 --port 8787
```

See `copilot_studio/mcp_connector_setup.md` for wiring this into Copilot
Studio, and `copilot_studio/agent_instructions.md` for the agent's system
prompt.

## Authentication

No credentials are hard-coded anywhere in this repo. `auth.py` resolves
Oracle EPM credentials from either:

- `EPM_USERNAME` / `EPM_PASSWORD` environment variables (DEV only), or
- Azure Key Vault, via `AZURE_KEY_VAULT_URL` + secret names, using
  `DefaultAzureCredential` (managed identity in Azure — no secret ever
  touches this codebase or a `.env` file in TEST/PROD).

Maintain separate `.env.dev`, `.env.test`, `.env.prod` files (or equivalent
secret-store configuration per environment) — never share credentials
across environments.

> **Note on Oracle auth:** the client uses HTTP Basic Auth over TLS against
> the Planning REST API v3, which is standard for EPM Cloud service-account
> integrations. If your pod is configured for IDCS/OCI IAM OAuth2 token
> auth instead, replace `AuthenticatedClientFactory.build()` in `auth.py`
> with a bearer-token acquisition flow — that's the only place this would
> need to change.

## MCP tools

| Tool | Phase | Purpose |
|---|---|---|
| `get_application_summary` | 1 | App name, available plan types |
| `get_plan_types` | 1 | List cubes |
| `get_dimensions` | 1 | Dimensions for a plan type |
| `get_dimension_hierarchy` | 1 | Member hierarchy for a dimension |
| `get_members` | 1 | Members / member validation |
| `query_finance_data` | 1 | Retrieve Actual/Budget/Forecast/scenario data |
| `get_form_data` | 1 | Read a named EPBCS form |
| `compare_scenarios` | 2 | Variance between two scenarios for a year/account |
| `set_scenario_assumptions` | 3 | Propose then (confirmed) write scenario assumptions |
| `run_business_rule` | 4 | Propose then (confirmed) execute a business/Groovy rule |
| `get_job_status` | 4 | Poll a single job status check |
| `wait_for_job_completion` | 4 | Poll until terminal status, return final result |
| `get_write_governance_policy` | all | Introspect current writable/protected policy |

Every read tool returns Oracle-sourced JSON only. Every write tool enforces
governance + explicit confirmation before touching EPBCS, as described
above.

## Development phases

- **Phase 1 — Read only**: `get_application_summary`, `get_plan_types`,
  `get_dimensions`, `get_members`, `query_finance_data`. Test with: "What
  cubes are available?", "Show FY27 OPEX Forecast.", "Show Department 54057
  expenses.", "Compare FY27 Forecast with FY26 Actual."
- **Phase 2 — Finance intelligence**: `compare_scenarios` plus
  agent-side variance/trend analysis and commentary built on Phase 1 tools.
- **Phase 3 — Controlled write**: `set_scenario_assumptions`, gated to
  approved scenario/version intersections only.
- **Phase 4 — Agentic execution**: `run_business_rule`, `get_job_status`,
  `wait_for_job_completion`, `compare_scenarios` chained into the full
  Ask → Analyze → Recommend → Confirm → Update EPBCS → Calculate → Validate
  → Explain workflow.

Enable tools in Copilot Studio incrementally by phase so you can validate
governance behavior in DEV/TEST before turning on write/execute tools in
PROD.

## Adjusting to your Oracle EPM REST API version

`epm_client.py` targets the documented Planning REST API v3 endpoint shapes
(`/HyperionPlanning/rest/v3/applications/{app}/...`, async `/jobs`
endpoint for business rules). Oracle's exact request/response shapes can
vary slightly by EPM Cloud release — if your pod differs, this file is the
only place that needs adjustment; `tools.py`, `governance.py`, and
`server.py` are all written against the client's Python-level interface,
not raw REST payloads.
