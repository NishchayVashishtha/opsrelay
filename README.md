# OpsRelay — Enterprise Operations, Onboarding & IT Governance Multi-Agent Copilot

**OpsRelay** is a production-structured, portfolio-grade Agentic AI system modeling how enterprise IT consulting teams automate cross-department workflows (**HR Onboarding**, **IT Access & SaaS License Governance**, **Finance/Procurement Approvals**, and **Compliance-Grounded Policy Q&A**) for fictional company **Northbridge Systems**.

## Architecture

```mermaid
flowchart TD
    U["User / Operator (UI or API)"] --> G1["1. intake_guardrail (PII Redact + Injection Scan)"]
    G1 -->|"Blocked (HIGH Injection)"| A7["7. audit_and_telemetry"]
    G1 -->|"Safe (Masked Prompt)"| T2["2. triage_router (Structured Intent + RBAC Scope)"]
    T2 --> S3["3. department_specialists (HR, IT, Finance, Security)"]
    S3 --> V4["4. policy_rag_verifier (ChromaDB + BM25 RRF + Citation Check)"]
    V4 -->|"Invalid Citations (<= 2 loops)"| S3
    V4 -->|"Verified or Out-of-Scope"| H5["5. risk_and_hitl_gate (Risk Matrix + LangGraph interrupt)"]
    H5 -->|"Revise with Feedback"| S3
    H5 -->|"Rejected"| A7
    H5 -->|"Approved or LOW Risk"| E6["6. action_executor (MCP Write Tools + Rollback Metadata)"]
    E6 --> A7
    A7 --> END(["Persisted State + Audit Log"])
```

## Key Capabilities

- **Stateful Multi-Agent Orchestration (`LangGraph`):** 7-node `StateGraph` with parallel specialist fan-out, bounded citation-revision loops (`max_revisions=2`), and SQLite-backed `interrupt()` / `Command(resume=...)` Human-in-the-Loop (HITL) workflows.
- **Enterprise Guardrails & RBAC:** Deterministic PII/secret redaction (`[REDACTED_EMAIL]`, `[REDACTED_KEY]`, SSN, Luhn-checked cards) before any LLM call, prompt-injection & privilege-escalation blocking, and role-scoped tool allowlists.
- **Hybrid RAG & Anti-Hallucination:** Section-aware Markdown chunking indexed into **ChromaDB** (cosine similarity) + **BM25 (`rank_bm25`)** merged via **Reciprocal Rank Fusion (RRF)**, plus a deterministic Python citation verifier and out-of-scope abstention.
- **Standardized Tooling (`MCP` + `Semantic Kernel`):** Official Python `mcp` SDK server (`src/opsrelay/mcp_server/server.py`) backed by SQLite, plus an isolated Microsoft Semantic Kernel plugin adapter (`src/opsrelay/plugins/sk_adapter.py`).
- **SaaS FinOps & 1-Click Rollback:** Detects stale licenses unused for `> 30 days` for reclamation before purchasing new seats, and stores exact rollback metadata for every executed write action.
- **Provider-Agnostic LLM Factory:** Runs 100% offline in `LLM_PROVIDER=mock` mode for CI/tests, or switches cleanly via `.env` to **Google Gemini**, **Azure OpenAI**, or **OpenAI** with `tenacity` retry/backoff and token/cost telemetry.

## Quick Start (Local)

```bash
# 1. Create virtual environment & install
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"

# 2. Configure environment (defaults to offline mock mode)
cp .env.example .env

# 3. Seed enterprise SQLite database & index policy documents into ChromaDB
python -m opsrelay.db.seed --reset
python -m opsrelay.rag.retriever --index --force

# 4. Run FastAPI backend (Terminal 1)
uvicorn opsrelay.api.main:app --reload --port 8000

# 5. Run Streamlit dashboard (Terminal 2)
streamlit run src/opsrelay/ui/app.py --server.port 8501
```

## Quick Start (Docker Compose)

```bash
docker-compose up --build
```
- FastAPI Swagger UI: `http://localhost:8000/docs`
- Streamlit Dashboard: `http://localhost:8501`

## Live LLM Mode (Gemini / Azure OpenAI)

To run with a live LLM, set your credentials in `.env`:
```env
LLM_PROVIDER=gemini
LLM_MODEL=gemini-2.5-flash
GEMINI_API_KEY=your_gemini_api_key_here
```
For enterprise Azure OpenAI deployment, see [docs/azure_migration.md](docs/azure_migration.md).

## Testing, Linting & Evaluation

```bash
ruff check src tests eval
pytest -v
python eval/run_eval.py --mode mock
```

## Sample API Requests

```bash
# Submit an enterprise request
curl -X POST http://localhost:8000/api/requests \
  -H "Content-Type: application/json" \
  -d '{"prompt": "Provision M365 E5 license ($57/mo) for Liam OConnor (EMP-002).", "requester_role": "manager", "target_employee_id": "EMP-002"}'

# Approve a HITL-paused thread
curl -X POST http://localhost:8000/api/approvals/<thread_id>/decide \
  -H "Content-Type: application/json" \
  -d '{"decision": "approve", "operator": "victor.chen@northbridge.example", "note": "Approved for Q2 migration"}'
```

## Design Trade-offs & Production Hardening

- **Hallucination Control:** Relying solely on LLM self-critique is fragile; OpsRelay pairs hybrid RRF retrieval with a deterministic Python regex/set-membership verifier that rejects ungrounded `[doc_id:section:chunk_id]` tags and abstains on out-of-scope queries.
- **Prompt Injection Defense:** Regex/heuristic intake scanning is fast (<1 ms) and deterministic for known override/exfiltration patterns; in production, layer Azure AI Content Safety Prompt Shields for semantic jailbreak detection.
- **HITL Safety & Idempotency:** LangGraph `interrupt()` re-executes the interrupted node on resume, so `risk_and_hitl_gate` performs zero database writes before `interrupt()` and uses a deduplicating state reducer for `nodes_visited`.
- **Latency & Cost:** Parallelizing multi-department specialists via `ThreadPoolExecutor` cuts multi-dept latency, while deterministic PII redaction and `LOW`-risk auto-allowlisting avoid unnecessary human bottlenecks.
