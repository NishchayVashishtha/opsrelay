# Microsoft Azure & M365 Enterprise Migration Guide

OpsRelay is intentionally designed with clean provider, storage, and tool abstractions so the local portfolio stack maps 1-to-1 onto Microsoft Azure and Microsoft 365 enterprise services.

## Component Mapping

| OpsRelay Local Component | Azure / M365 Enterprise Equivalent | Migration Notes |
|---|---|---|
| `src/opsrelay/llm.py` (`mock` / `gemini`) | **Azure OpenAI Service / Azure AI Foundry** | Already implemented! Set `LLM_PROVIDER=azure_openai` and configure `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_DEPLOYMENT`, and `AZURE_OPENAI_EMBEDDING_DEPLOYMENT`. |
| `HybridRetriever` (ChromaDB + BM25 RRF) | **Azure AI Search** (Hybrid Vector + Keyword + Semantic Ranker) | Replace `HybridRetriever.search()` with Azure AI Search `SearchClient.search(..., vector_queries=..., query_type="semantic")` while keeping `department` and `access_level` OData security filters. |
| SQLite (`opsrelay.db` & `checkpoints.db`) | **Azure SQL Database** or **Azure Cosmos DB** | Swap `OpsRelayRepository` and LangGraph checkpointer to `langgraph-checkpoint-postgres` (Azure Database for PostgreSQL) or Cosmos DB for multi-replica horizontal scaling. |
| `requester_role` & `rbac.py` | **Microsoft Entra ID (Azure AD) + App Roles / Security Groups** | Validate JWT bearer tokens in FastAPI middleware, map Entra ID groups (`IT-Admins`, `HR-Ops`, `Contractors`) directly to `UserRole` and `access_level` filters. |
| `mcp_server/server.py` write tools | **Power Automate / Azure Logic Apps / Microsoft Graph API** | Point `assign_license` to Microsoft Graph `POST /users/{id}/assignLicense`, `create_ticket` to ServiceNow/Jira connectors, and `send_notification` to Teams/Outlook webhooks. |
| `plugins/sk_adapter.py` | **Microsoft Semantic Kernel + Copilot Studio** | Install `opsrelay[sk]` and register `OpsRelaySKPlugin` inside an Azure-hosted Semantic Kernel agent or expose the MCP server to **Microsoft Copilot Studio** as a custom connector. |
| `guardrails/pii.py` & `injection.py` | **Azure AI Content Safety (Prompt Shields) + Presidio** | Layer Azure AI Content Safety Prompt Shields and Microsoft Presidio on top of OpsRelay's deterministic regex pre-filter for defense in depth. |
| `services/telemetry.py` & `logging_config.py` | **Azure Monitor / Application Insights (OpenTelemetry)** | Export OpsRelay's structured JSON logs and token/latency telemetry to Application Insights for SLA alerting and FinOps chargeback dashboards. |
| `Dockerfile` & `docker-compose.yml` | **Azure Container Apps** | Deploy `api` and `ui` containers to Azure Container Apps with Managed Identity and **Azure Key Vault** for secret injection. |

## Zero-Code Provider Switch to Azure OpenAI

```bash
LLM_PROVIDER=azure_openai
AZURE_OPENAI_ENDPOINT=https://your-resource.openai.azure.com/
AZURE_OPENAI_API_KEY=<from-azure-key-vault>
AZURE_OPENAI_DEPLOYMENT=gpt-4o-mini
AZURE_OPENAI_API_VERSION=2024-08-01-preview
AZURE_OPENAI_EMBEDDING_DEPLOYMENT=text-embedding-3-small
```
