"""Strict Pydantic v2 schemas shared across OpsRelay modules and APIs."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field


class Domain(StrEnum):
    HR_ONBOARDING = "HR_ONBOARDING"
    IT_ACCESS_LICENSING = "IT_ACCESS_LICENSING"
    FINANCE_COMPLIANCE = "FINANCE_COMPLIANCE"
    GENERAL_POLICY = "GENERAL_POLICY"
    SECURITY_ESCALATION = "SECURITY_ESCALATION"


class RiskLevel(StrEnum):
    NONE = "NONE"
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class RequestStatus(StrEnum):
    COMPLETED = "COMPLETED"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    BLOCKED = "BLOCKED"
    REJECTED = "REJECTED"
    NEEDS_HUMAN_REVIEW = "NEEDS_HUMAN_REVIEW"


class HITLDecision(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"
    REVISE = "revise"


class UserRole(StrEnum):
    EMPLOYEE = "employee"
    CONTRACTOR = "contractor"
    MANAGER = "manager"
    HR_SPECIALIST = "hr_specialist"
    IT_ADMIN = "it_admin"
    FINANCE_ANALYST = "finance_analyst"
    DIRECTOR = "director"


class PIIMatch(BaseModel):
    pii_type: str
    masked_token: str
    start: int
    end: int


class PIIRedactionResult(BaseModel):
    redacted_text: str
    matches: list[PIIMatch] = Field(default_factory=list)
    counts_by_type: dict[str, int] = Field(default_factory=dict)
    has_pii: bool = False


class InjectionFinding(BaseModel):
    category: str
    pattern_name: str
    severity: Literal["LOW", "MEDIUM", "HIGH"]
    snippet: str


class InjectionScanResult(BaseModel):
    is_suspicious: bool = False
    should_block: bool = False
    severity: Literal["NONE", "LOW", "MEDIUM", "HIGH"] = "NONE"
    findings: list[InjectionFinding] = Field(default_factory=list)
    reason: str = ""


class TriageResult(BaseModel):
    domains: list[Domain] = Field(default_factory=lambda: [Domain.GENERAL_POLICY])
    request_type: str = "policy_inquiry"
    urgency: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] = "MEDIUM"
    requester_role: UserRole = UserRole.EMPLOYEE
    estimated_cost_usd: float = 0.0
    requires_write_action: bool = False
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)
    reasoning: str = ""


class RetrievedChunk(BaseModel):
    chunk_id: str
    doc_id: str
    department: str
    section: str
    access_level: str = "internal"
    content: str
    vector_score: float = 0.0
    bm25_score: float = 0.0
    rrf_score: float = 0.0
    citation_tag: str


class Citation(BaseModel):
    tag: str
    doc_id: str
    section: str
    chunk_id: str
    verified: bool = False
    excerpt: str = ""


class VerificationResult(BaseModel):
    passed: bool
    verified_citations: list[Citation] = Field(default_factory=list)
    invalid_citations: list[str] = Field(default_factory=list)
    groundedness_score: float = Field(default=0.0, ge=0.0, le=1.0)
    out_of_scope: bool = False
    issues: list[str] = Field(default_factory=list)
    feedback: str = ""


class ProposedAction(BaseModel):
    action_id: str
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    rationale: str
    risk_level: RiskLevel = RiskLevel.LOW
    estimated_monthly_cost_usd: float = 0.0
    estimated_one_time_cost_usd: float = 0.0
    department: str = "IT"
    requires_approval: bool = False
    policy_reasons: list[str] = Field(default_factory=list)


class ExecutedAction(BaseModel):
    action_id: str
    thread_id: str
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    status: str = "EXECUTED"
    result: dict[str, Any] = Field(default_factory=dict)
    rollback_tool: str | None = None
    rollback_args: dict[str, Any] = Field(default_factory=dict)
    executed_by: str = "system"
    executed_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    rolled_back: bool = False
    rolled_back_at: str | None = None


class ToolCallRecord(BaseModel):
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    success: bool = True
    latency_ms: float = 0.0
    summary: str = ""
    timestamp: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())


class SpecialistOutput(BaseModel):
    specialist: str
    domain: Domain
    summary: str
    findings: list[str] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)
    proposed_actions: list[ProposedAction] = Field(default_factory=list)
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)


class TelemetrySummary(BaseModel):
    total_latency_ms: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_usd: float = 0.0
    guardrail_triggers: list[str] = Field(default_factory=list)
    citations_verified: int = 0
    citations_total: int = 0
    nodes_visited: list[str] = Field(default_factory=list)
    revision_count: int = 0


# --- API Models ---


class SubmitRequestBody(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=10000)
    requester_id: str = Field(default="EMP-002")
    requester_role: UserRole = Field(default=UserRole.EMPLOYEE)
    target_employee_id: str | None = None
    attachments_text: str = Field(default="")


class RequestResponse(BaseModel):
    thread_id: str
    status: RequestStatus
    response: str
    redacted_preview: str
    triage: TriageResult | None = None
    verified_citations: list[Citation] = Field(default_factory=list)
    proposed_actions: list[ProposedAction] = Field(default_factory=list)
    executed_actions: list[ExecutedAction] = Field(default_factory=list)
    specialist_outputs: list[SpecialistOutput] = Field(default_factory=list)
    telemetry: TelemetrySummary = Field(default_factory=TelemetrySummary)


class RequestDetailResponse(RequestResponse):
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)
    hitl_decision: str | None = None
    hitl_operator: str | None = None
    hitl_note: str | None = None
    created_at: str = ""
    updated_at: str = ""


class ApprovalDecisionBody(BaseModel):
    decision: HITLDecision
    operator: str = Field(default="it.director@northbridge.example", min_length=1)
    note: str = Field(default="")


class PendingApprovalItem(BaseModel):
    thread_id: str
    requester_id: str
    requester_role: str
    masked_prompt: str
    proposed_actions: list[ProposedAction] = Field(default_factory=list)
    verified_citations: list[Citation] = Field(default_factory=list)
    draft_response: str = ""
    created_at: str = ""


class RAGQueryBody(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=15)
    departments: list[str] | None = None


class RAGQueryResponse(BaseModel):
    query: str
    answer: str
    chunks: list[RetrievedChunk] = Field(default_factory=list)
    verification: VerificationResult


class LicenseCatalogSummary(BaseModel):
    license_code: str
    product_name: str
    monthly_cost_usd: float
    total_seats: int
    assigned_seats: int
    active_seats: int
    stale_seats: int
    reclaimable_monthly_savings_usd: float


class StaleLicenseItem(BaseModel):
    assignment_id: str
    employee_id: str
    employee_name: str
    department: str
    license_code: str
    product_name: str
    monthly_cost_usd: float
    last_active_date: str
    days_inactive: int


class LicenseUtilizationResponse(BaseModel):
    catalog_summary: list[LicenseCatalogSummary] = Field(default_factory=list)
    stale_assignments: list[StaleLicenseItem] = Field(default_factory=list)
    total_monthly_spend_usd: float = 0.0
    total_reclaimable_monthly_usd: float = 0.0


class MetricsSummaryResponse(BaseModel):
    total_requests: int = 0
    completed_count: int = 0
    pending_approval_count: int = 0
    blocked_count: int = 0
    rejected_count: int = 0
    needs_human_review_count: int = 0
    p50_latency_ms: float = 0.0
    p95_latency_ms: float = 0.0
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_estimated_cost_usd: float = 0.0
    guardrail_block_rate: float = 0.0
    pii_redaction_count: int = 0
    citation_verification_rate: float = 1.0


class HealthResponse(BaseModel):
    status: str = "ok"
    version: str = "0.1.0"
    llm_provider: str
    llm_model: str
    indexed_chunks: int = 0
    db_ready: bool = True
