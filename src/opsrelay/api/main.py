"""FastAPI backend exposing OpsRelay orchestration, HITL, RAG, and observability endpoints."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Query

from opsrelay import __version__
from opsrelay.config import Settings, get_settings
from opsrelay.db.database import OpsRelayRepository, init_db
from opsrelay.db.seed import seed_database
from opsrelay.graph.workflow import OpsRelayEngine, ThreadNotPausedError
from opsrelay.logging_config import configure_logging
from opsrelay.rag.verifier import verify_response
from opsrelay.schemas import (
    ApprovalDecisionBody,
    ExecutedAction,
    HealthResponse,
    LicenseUtilizationResponse,
    MetricsSummaryResponse,
    PendingApprovalItem,
    RAGQueryBody,
    RAGQueryResponse,
    RequestDetailResponse,
    RequestResponse,
    SubmitRequestBody,
)
from opsrelay.services.rollback import rollback_action
from opsrelay.services.telemetry import get_audit_logs, get_metrics_summary


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the OpsRelay FastAPI application."""
    cfg = settings or get_settings()
    configure_logging(cfg.log_level)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        init_db(cfg.db_path)
        seed_database(cfg.db_path, reset=False)
        engine = OpsRelayEngine(settings=cfg)
        application.state.settings = cfg
        application.state.engine = engine
        application.state.repo = engine.repo
        try:
            yield
        finally:
            engine.close()

    application = FastAPI(
        title="OpsRelay API",
        description="Enterprise Operations, Onboarding & IT Governance Multi-Agent Copilot",
        version=__version__,
        lifespan=lifespan,
    )

    @application.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        engine: OpsRelayEngine = application.state.engine
        return HealthResponse(
            status="ok",
            version=__version__,
            llm_provider=engine.llm.provider,
            llm_model=engine.llm.model,
            indexed_chunks=engine.retriever.indexed_count(),
            db_ready=engine.repo.employee_count() >= 0,
        )

    @application.post("/api/requests", response_model=RequestResponse)
    def submit_request(body: SubmitRequestBody) -> RequestResponse:
        engine: OpsRelayEngine = application.state.engine
        return engine.submit_request(body)

    @application.get("/api/requests/{thread_id}", response_model=RequestDetailResponse)
    def get_request(thread_id: str) -> RequestDetailResponse:
        engine: OpsRelayEngine = application.state.engine
        detail = engine.get_request_detail(thread_id)
        if not detail:
            raise HTTPException(status_code=404, detail=f"Thread '{thread_id}' not found.")
        return detail

    @application.get("/api/approvals/pending", response_model=list[PendingApprovalItem])
    def list_pending_approvals() -> list[PendingApprovalItem]:
        repo: OpsRelayRepository = application.state.repo
        return repo.list_pending_approvals()

    @application.post("/api/approvals/{thread_id}/decide", response_model=RequestResponse)
    def decide_approval(thread_id: str, body: ApprovalDecisionBody) -> RequestResponse:
        engine: OpsRelayEngine = application.state.engine
        try:
            return engine.decide_approval(thread_id, body)
        except ThreadNotPausedError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @application.get("/api/actions/recent", response_model=list[ExecutedAction])
    def list_recent_actions(limit: int = Query(default=25, ge=1, le=100)) -> list[ExecutedAction]:
        repo: OpsRelayRepository = application.state.repo
        return repo.list_recent_executed_actions(limit=limit)

    @application.post("/api/actions/{action_id}/rollback", response_model=ExecutedAction)
    def rollback_executed_action(
        action_id: str,
        operator: str = Query(default="operator"),
    ) -> ExecutedAction:
        try:
            return rollback_action(cfg.db_path, action_id=action_id, operator=operator)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @application.post("/api/rag/query", response_model=RAGQueryResponse)
    def rag_query(body: RAGQueryBody) -> RAGQueryResponse:
        engine: OpsRelayEngine = application.state.engine
        chunks = engine.retriever.search(
            body.query,
            top_k=body.top_k,
            departments=body.departments,
        )
        cit_ctx = "\n".join(f"{c.citation_tag}: {c.content[:400]}" for c in chunks)
        llm_resp = engine.llm.generate(
            "Answer the Northbridge Systems policy question concisely using ONLY the provided "
            "policy chunks. Cite every rule with exact [doc_id:section:chunk_id] tags.",
            f"Question: {body.query}\n\nPolicy Context:\n{cit_ctx or 'NO_RELEVANT_CHUNKS'}",
        )
        verification = verify_response(body.query, llm_resp.content, chunks)
        answer = llm_resp.content
        if verification.out_of_scope:
            answer = (
                "Insufficient policy evidence was found in Northbridge Systems internal "
                "documentation to answer this question reliably."
            )
        return RAGQueryResponse(
            query=body.query,
            answer=answer,
            chunks=chunks,
            verification=verification,
        )

    @application.get("/api/licenses/utilization", response_model=LicenseUtilizationResponse)
    def license_utilization(
        days_threshold: int = Query(default=30, ge=1),
    ) -> LicenseUtilizationResponse:
        repo: OpsRelayRepository = application.state.repo
        return repo.get_license_utilization(days_threshold=days_threshold)

    @application.get("/api/audit/logs")
    def audit_logs(
        limit: int = Query(default=50, ge=1, le=200),
        search: str | None = Query(default=None),
        status: str | None = Query(default=None),
    ) -> list[dict[str, Any]]:
        return get_audit_logs(cfg.db_path, limit=limit, search=search, status=status)

    @application.get("/api/metrics/summary", response_model=MetricsSummaryResponse)
    def metrics_summary() -> MetricsSummaryResponse:
        return get_metrics_summary(cfg.db_path)

    return application


app = create_app()
