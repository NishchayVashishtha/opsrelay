"""Compiled LangGraph workflow with SQLite checkpointing and HITL pause/resume."""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from opsrelay.config import Settings, get_settings
from opsrelay.db.database import OpsRelayRepository
from opsrelay.graph.nodes import OpsRelayNodes, resolve_target_employee_id
from opsrelay.graph.state import OpsRelayState
from opsrelay.guardrails.rbac import evaluate_action_risk
from opsrelay.llm import BaseLLMClient, get_embedder, get_llm_client
from opsrelay.rag.retriever import HybridRetriever
from opsrelay.schemas import (
    ApprovalDecisionBody,
    Citation,
    ExecutedAction,
    ProposedAction,
    RequestDetailResponse,
    RequestResponse,
    RequestStatus,
    SpecialistOutput,
    SubmitRequestBody,
    TelemetrySummary,
    ToolCallRecord,
    TriageResult,
)
from opsrelay.services.telemetry import record_audit_log


class ThreadNotPausedError(RuntimeError):
    """Raised when HITL resume is attempted on a thread not awaiting approval."""


def _route_after_guardrail(state: dict[str, Any]) -> str:
    return "audit_and_telemetry" if state.get("blocked") else "triage_router"


def _route_after_verifier(state: dict[str, Any]) -> str:
    return "department_specialists" if state.get("should_revise") else "risk_and_hitl_gate"


def _route_after_hitl(state: dict[str, Any]) -> str:
    decision = state.get("hitl_decision")
    if decision == "revise":
        return "department_specialists"
    if decision == "reject":
        return "audit_and_telemetry"
    actions = [ProposedAction.model_validate(a) for a in state.get("proposed_actions", [])]
    has_runnable = any((not a.requires_approval) or (decision == "approve") for a in actions)
    return "action_executor" if has_runnable else "audit_and_telemetry"


class OpsRelayEngine:
    """High-level orchestration engine wrapping the compiled OpsRelay LangGraph."""

    def __init__(
        self,
        settings: Settings | None = None,
        llm: BaseLLMClient | None = None,
        retriever: HybridRetriever | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.repo = OpsRelayRepository(self.settings.db_path)
        self.llm = llm or get_llm_client(self.settings)
        self.retriever = retriever or HybridRetriever(
            self.settings.chroma_dir,
            self.settings.policies_dir,
            embedder=get_embedder(self.settings),
        )
        self.retriever.ensure_indexed()

        ckpt_path = Path(self.settings.checkpoint_db_path)
        ckpt_path.parent.mkdir(parents=True, exist_ok=True)
        self._ckpt_conn = sqlite3.connect(str(ckpt_path), check_same_thread=False)
        self._checkpointer = SqliteSaver(self._ckpt_conn)
        self._checkpointer.setup()

        self.nodes = OpsRelayNodes(
            settings=self.settings,
            repo=self.repo,
            llm=self.llm,
            retriever=self.retriever,
        )
        self.graph = self._build_graph()

    def _build_graph(self) -> Any:
        builder = StateGraph(OpsRelayState)
        builder.add_node("intake_guardrail", self.nodes.intake_guardrail)
        builder.add_node("triage_router", self.nodes.triage_router)
        builder.add_node("department_specialists", self.nodes.department_specialists)
        builder.add_node("policy_rag_verifier", self.nodes.policy_rag_verifier)
        builder.add_node("risk_and_hitl_gate", self.nodes.risk_and_hitl_gate)
        builder.add_node("action_executor", self.nodes.action_executor)
        builder.add_node("audit_and_telemetry", self.nodes.audit_and_telemetry)

        builder.add_edge(START, "intake_guardrail")
        builder.add_conditional_edges(
            "intake_guardrail",
            _route_after_guardrail,
            {"audit_and_telemetry": "audit_and_telemetry", "triage_router": "triage_router"},
        )
        builder.add_edge("triage_router", "department_specialists")
        builder.add_edge("department_specialists", "policy_rag_verifier")
        builder.add_conditional_edges(
            "policy_rag_verifier",
            _route_after_verifier,
            {
                "department_specialists": "department_specialists",
                "risk_and_hitl_gate": "risk_and_hitl_gate",
            },
        )
        builder.add_conditional_edges(
            "risk_and_hitl_gate",
            _route_after_hitl,
            {
                "department_specialists": "department_specialists",
                "action_executor": "action_executor",
                "audit_and_telemetry": "audit_and_telemetry",
            },
        )
        builder.add_edge("action_executor", "audit_and_telemetry")
        builder.add_edge("audit_and_telemetry", END)

        return builder.compile(checkpointer=self._checkpointer)

    def submit_request(self, body: SubmitRequestBody) -> RequestResponse:
        thread_id = f"thr-{uuid.uuid4().hex[:10]}"
        config = {"configurable": {"thread_id": thread_id}}
        initial_state: OpsRelayState = {
            "thread_id": thread_id,
            "raw_request": body.prompt,
            "requester_id": body.requester_id,
            "requester_role": body.requester_role.value,
            "target_employee_id": body.target_employee_id,
            "attachments_text": body.attachments_text,
            "max_revisions": self.settings.max_revisions,
            "revision_count": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "estimated_cost_usd": 0.0,
            "started_at_ms": time.perf_counter() * 1000,
            "nodes_visited": [],
        }
        result_state = self.graph.invoke(initial_state, config=config)
        return self._finalize_turn(
            thread_id, config, result_state, body.requester_id, body.requester_role.value
        )

    def decide_approval(self, thread_id: str, body: ApprovalDecisionBody) -> RequestResponse:
        req_row = self.repo.get_request(thread_id)
        if not req_row:
            raise ValueError(f"Request thread '{thread_id}' not found.")
        config = {"configurable": {"thread_id": thread_id}}
        snapshot = self.graph.get_state(config)
        if not snapshot.next:
            raise ThreadNotPausedError(
                f"Request thread '{thread_id}' is not awaiting HITL approval "
                f"(current status: {req_row['status']})."
            )
        result_state = self.graph.invoke(
            Command(resume=body.model_dump()),
            config=config,
        )
        return self._finalize_turn(
            thread_id,
            config,
            result_state,
            req_row["requester_id"],
            req_row["requester_role"],
        )

    def _finalize_turn(
        self,
        thread_id: str,
        config: dict[str, Any],
        state: dict[str, Any],
        requester_id: str,
        requester_role: str,
    ) -> RequestResponse:
        snapshot = self.graph.get_state(config)
        is_paused = bool(snapshot.next)

        if is_paused:
            status = RequestStatus.PENDING_APPROVAL
            response_text = state.get("draft_response", "Awaiting human operator approval.")
            # Evaluate risk on proposed actions for display while paused
            target_emp_id = resolve_target_employee_id(
                state.get("target_employee_id"),
                state.get("masked_request", ""),
                requester_id,
            )
            emp = self.repo.get_employee(target_emp_id)
            emp_type = emp["employment_type"] if emp else None
            evaluated_actions = [
                evaluate_action_risk(
                    ProposedAction.model_validate(a),
                    requester_role=requester_role,
                    target_employment_type=emp_type,
                )
                for a in state.get("proposed_actions", [])
            ]
        else:
            status = RequestStatus(state.get("status", RequestStatus.COMPLETED.value))
            response_text = state.get("final_response", state.get("draft_response", ""))
            evaluated_actions = [
                ProposedAction.model_validate(a) for a in state.get("proposed_actions", [])
            ]

        ver = state.get("verification", {})
        verified_cits = [Citation.model_validate(c) for c in ver.get("verified_citations", [])]
        invalid_cits = ver.get("invalid_citations", [])
        triage = TriageResult.model_validate(state["triage"]) if state.get("triage") else None
        spec_outputs = [
            SpecialistOutput.model_validate(s) for s in state.get("specialist_outputs", [])
        ]
        executed_actions = [
            ExecutedAction.model_validate(e) for e in state.get("executed_actions", [])
        ]
        tool_calls = [ToolCallRecord.model_validate(tc) for tc in state.get("tool_calls", [])]

        started = float(state.get("started_at_ms", time.perf_counter() * 1000))
        total_latency_ms = round(max(0.1, (time.perf_counter() * 1000) - started), 2)
        nodes_visited = list(state.get("nodes_visited", []))
        if is_paused and "risk_and_hitl_gate" not in nodes_visited:
            nodes_visited.append("risk_and_hitl_gate")

        telemetry = TelemetrySummary(
            total_latency_ms=total_latency_ms,
            input_tokens=int(state.get("input_tokens", 0)),
            output_tokens=int(state.get("output_tokens", 0)),
            estimated_cost_usd=float(state.get("estimated_cost_usd", 0.0)),
            guardrail_triggers=list(state.get("guardrail_triggers", [])),
            citations_verified=len(verified_cits),
            citations_total=len(verified_cits) + len(invalid_cits),
            nodes_visited=nodes_visited,
            revision_count=int(state.get("revision_count", 0)),
        )

        self.repo.upsert_request(
            thread_id=thread_id,
            requester_id=requester_id,
            requester_role=requester_role,
            masked_prompt=state.get("masked_request", ""),
            status=status.value,
            triage_json=triage.model_dump_json() if triage else "{}",
            final_response=response_text,
            proposed_actions_json=json.dumps([a.model_dump() for a in evaluated_actions]),
            citations_json=json.dumps([c.model_dump() for c in verified_cits]),
            specialist_outputs_json=json.dumps([s.model_dump() for s in spec_outputs]),
            tool_calls_json=json.dumps([tc.model_dump() for tc in tool_calls]),
            telemetry_json=telemetry.model_dump_json(),
            hitl_decision=state.get("hitl_decision"),
            hitl_operator=state.get("hitl_operator"),
            hitl_note=state.get("hitl_note"),
        )

        record_audit_log(
            self.settings.db_path,
            thread_id=thread_id,
            masked_prompt=state.get("masked_request", ""),
            nodes_visited=nodes_visited,
            tool_calls=[tc.model_dump() for tc in tool_calls],
            total_latency_ms=total_latency_ms,
            input_tokens=telemetry.input_tokens,
            output_tokens=telemetry.output_tokens,
            estimated_cost_usd=telemetry.estimated_cost_usd,
            guardrail_triggers=telemetry.guardrail_triggers,
            citations_verified=telemetry.citations_verified,
            citations_total=telemetry.citations_total,
            hitl_decision=state.get("hitl_decision"),
            final_status=status.value,
        )

        return RequestResponse(
            thread_id=thread_id,
            status=status,
            response=response_text,
            redacted_preview=state.get("masked_request", ""),
            triage=triage,
            verified_citations=verified_cits,
            proposed_actions=evaluated_actions,
            executed_actions=executed_actions,
            specialist_outputs=spec_outputs,
            telemetry=telemetry,
        )

    def get_request_detail(self, thread_id: str) -> RequestDetailResponse | None:
        row = self.repo.get_request(thread_id)
        if not row:
            return None
        triage_raw = json.loads(row["triage_json"]) if row["triage_json"] else {}
        triage = TriageResult.model_validate(triage_raw) if triage_raw else None
        executed = self.repo.get_executed_actions_for_thread(thread_id)
        return RequestDetailResponse(
            thread_id=row["thread_id"],
            status=RequestStatus(row["status"]),
            response=row["final_response"],
            redacted_preview=row["masked_prompt"],
            triage=triage,
            verified_citations=[
                Citation.model_validate(c) for c in json.loads(row["citations_json"])
            ],
            proposed_actions=[
                ProposedAction.model_validate(a) for a in json.loads(row["proposed_actions_json"])
            ],
            executed_actions=executed,
            specialist_outputs=[
                SpecialistOutput.model_validate(s)
                for s in json.loads(row["specialist_outputs_json"])
            ],
            telemetry=TelemetrySummary.model_validate(json.loads(row["telemetry_json"])),
            tool_calls=[
                ToolCallRecord.model_validate(t) for t in json.loads(row["tool_calls_json"])
            ],
            hitl_decision=row["hitl_decision"],
            hitl_operator=row["hitl_operator"],
            hitl_note=row["hitl_note"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def close(self) -> None:
        self._ckpt_conn.close()
