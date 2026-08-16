# Connecting Microsoft Copilot Studio to the EPBCS MCP Server

Copilot Studio agents call external MCP servers via a **Model Context
Protocol (MCP) connector** (Power Platform "MCP server" connector/tool
registration). Steps below reflect the standard Copilot Studio + Power
Platform pattern as of mid-2026 — check Microsoft's current docs for any UI
changes before you build.

## 1. Deploy the MCP server with an HTTP transport

Copilot Studio needs a reachable HTTPS endpoint, not stdio. Run:

```bash
python server.py --http --host 0.0.0.0 --port 8787
```

Deploy this behind your normal App Service / AKS / Container Apps setup with
TLS termination, and put it on the same network segment / VNET that can
reach your Oracle EPM pod (or reach it via an authenticated egress path).

Recommended production layout:

```
Azure Front Door / APIM  →  Container App (this MCP server)  →  Oracle EPM Cloud REST API
                                    │
                                    └── Azure Key Vault (Managed Identity) for EPM credentials
```

Put the MCP server behind Azure API Management or Entra ID App Proxy so
Copilot Studio authenticates to *it* (separately from the server's own
downstream auth to Oracle EPM).

## 2. Register the MCP server as a tool in Copilot Studio

In Copilot Studio (or the underlying Power Platform connector):

1. Go to your Agent → **Tools** → **Add a tool** → **New tool** → **Model
   Context Protocol**.
2. Provide:
   - **Server URL**: `https://<your-deployment>/mcp` (the streamable-HTTP
     endpoint exposed by `mcp.run(transport="streamable-http")`)
   - **Authentication**: configure Entra ID / API key / OAuth as required by
     your APIM layer in front of the server. Do not expose the MCP server
     directly to the internet without an auth layer.
3. Copilot Studio will introspect the server and list the available tools
   (`get_application_summary`, `query_finance_data`, `set_scenario_assumptions`,
   `run_business_rule`, etc.) with their parameter schemas, pulled directly
   from the `@mcp.tool()` docstrings/signatures in `server.py`.
4. Enable all Phase 1–2 (read) tools immediately. Enable Phase 3–4 (write)
   tools only after you've validated governance rules in DEV/TEST.

## 3. Configure the agent

1. Create a new Copilot Studio agent: **Oracle EPBCS Finance Planning
   Assistant**.
2. Paste the contents of `agent_instructions.md` into the agent's
   **Instructions**.
3. Attach the MCP tool registered in step 2 as the agent's action source.
4. Turn ON **"Require user confirmation before taking generative actions"**
   (Copilot Studio's built-in confirmation setting) for the write-capable
   tools (`set_scenario_assumptions`, `run_business_rule`) as a second,
   platform-level safety net on top of the `confirmed` parameter pattern
   already enforced inside the tools themselves.
5. Pass the signed-in user's identity (Entra ID UPN) into the `user`
   parameter of write tools via Copilot Studio's user-context variables, so
   every write is attributable for audit.

## 4. Test per the phased plan

Use the phase test questions from the main README, starting with Phase 1
(read-only) before enabling Phase 3/4 write and execution tools in the
Copilot Studio topic/tool configuration.

## 5. Smart View

No changes needed — Smart View continues to connect directly to Oracle EPM
as today. This agent is an additional, governed conversational interface; it
does not replace or intermediate Smart View's Excel-based workflows.
