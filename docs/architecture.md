# OpsRelay Architecture Deep-Dive

## 1. Stateful 7-Node LangGraph Workflow

OpsRelay models cross-department enterprise operations as an explicit `StateGraph` (`src/opsrelay/graph/workflow.py`) backed by SQLite checkpointing (`SqliteSaver`).

1. **`intake_guardrail`** (`src/opsrelay/guardrails/pii.py`, `injection.py`)
   - Deterministically scans both the prompt and any attached ticket text for PII/secrets (email, phone, SSN, Luhn-validated credit card numbers, API keys/Bearer tokens) and masks them (`[REDACTED_EMAIL]`, `[REDACTED_KEY]`, etc.) **before any LLM inference**.
   - Scans for prompt injection, system-prompt exfiltration, delimiter spoofing, and privilege-escalation attempts. High-severity matches immediately short-circuit to `audit_and_telemetry` with status `BLOCKED`.
2. **`triage_router`** (`src/opsrelay/graph/nodes.py`)
   - Uses strict Pydantic structured output (`TriageResult`) to classify the masked request into one or more domains (`HR_ONBOARDING`, `IT_ACCESS_LICENSING`, `FINANCE_COMPLIANCE`, `GENERAL_POLICY`, `SECURITY_ESCALATION`), extract urgency, cost, and write-action intent, and compute the RBAC tool allowlist (`get_allowed_tools`).
3. **`department_specialists`**
   - Fans out active domains in parallel via `ThreadPoolExecutor` across:
     - **Onboarding & HR Agent**
     - **IT Governance & License Agent**
     - **Finance & Procurement Agent**
     - **Security Escalation Agent / Enterprise Policy Advisor**
   - Specialists execute read-only MCP tools first (employee lookup, stale seat detection, budget check, forbidden vendor check) and propose any state-changing operations strictly as structured `ProposedAction` objects.
4. **`policy_rag_verifier`** (`src/opsrelay/rag/`)
   - Runs hybrid RAG (ChromaDB cosine similarity + BM25 lexical search merged via Reciprocal Rank Fusion, `k=60`) with department and `access_level` metadata filters.
   - Deterministically verifies in Python that every `[doc_id:section:chunk_id]` citation exists in the retrieved context and checks query-to-context overlap.
   - If fabricated citations are detected, loops back to `department_specialists` (bounded by `max_revisions=2`). If the query is out of scope, it abstains honestly and marks `NEEDS_HUMAN_REVIEW`.
5. **`risk_and_hitl_gate`** (`src/opsrelay/guardrails/rbac.py`)
   - Evaluates every `ProposedAction` against the deterministic **Policy Allowlist & Risk Matrix**:
     - `LOW` (e.g., onboarding checklist, standard ticket, spend `< $200`): auto-allowlisted.
     - `MEDIUM` (e.g., paid license `<= $50/mo`, seat reclamation, spend `$200–$500`): requires operator approval.
     - `HIGH` (e.g., M365 E5 `$57/mo`, contractor requesting FTE-only E5, admin role elevation, spend `> $500`, forbidden vendor): mandatory HITL pause.
   - Pauses execution using LangGraph `interrupt()` and SQLite checkpointing. Operators can **Approve**, **Reject**, or **Send Back with Feedback** (`revise`, routing back to `department_specialists`).
6. **`action_executor`** (`src/opsrelay/mcp_server/server.py`)
   - Executes only approved or auto-allowlisted write tools against the SQLite enterprise database.
   - Persists exact **rollback metadata** (`rollback_tool`, `rollback_args`) in `executed_actions` so any reversible action can be undone via `POST /api/actions/{action_id}/rollback`.
7. **`audit_and_telemetry`** (`src/opsrelay/services/telemetry.py`)
   - Persists the full execution trace: masked prompt, visited nodes, tool calls and latencies, token usage, USD cost estimate, guardrail triggers, verified citations, HITL decision, and final status.

## 2. MCP Tool Layer & Semantic Kernel Interoperability

- `src/opsrelay/mcp_server/server.py` exposes role-scoped enterprise tools using the official Python `mcp` SDK (`FastMCP`), backed by `OpsRelayRepository`.
- `src/opsrelay/plugins/sk_adapter.py` wraps core governance tools in a `OpsRelaySKPlugin` using `@kernel_function` (with a graceful fallback decorator when `semantic-kernel` is not installed), demonstrating cross-framework portability between LangGraph/MCP and Microsoft Semantic Kernel.

## 3. Failure Modes & Mitigations

| Failure Mode | Mitigation in OpsRelay |
|---|---|
| **PII / Secret Leakage to LLM** | Deterministic regex + Luhn redaction runs before any LLM or vector query; raw values are never persisted in `requests` or `audit_logs`. |
| **Prompt Injection / Role Spoofing** | Intake scanner blocks override/exfiltration/bypass patterns and routes directly to `audit_and_telemetry` (`BLOCKED`). |
| **Policy Hallucination** | Deterministic Python citation verifier checks every `[doc_id:section:chunk_id]` tag and abstains (`NEEDS_HUMAN_REVIEW`) on out-of-scope queries. |
| **Unwanted Side Effects on Resume** | `risk_and_hitl_gate` is side-effect-free prior to `interrupt()`, and `nodes_visited` uses a deduplicating reducer. |
| **Erroneous Automated Writes** | Every write action records `rollback_tool` and `rollback_args` for 1-click reversal. |
