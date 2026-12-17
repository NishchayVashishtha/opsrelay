"""LangGraph state schema for OpsRelay."""

from __future__ import annotations

from typing import Annotated, Any, TypedDict


def _append_unique_nodes(existing: list[str] | None, new_items: list[str] | None) -> list[str]:
    """Deduplicating reducer so LangGraph interrupt/resume never duplicates node names."""
    result = list(existing or [])
    for item in new_items or []:
        if item not in result:
            result.append(item)
    return result


class OpsRelayState(TypedDict, total=False):
    # Inputs
    thread_id: str
    raw_request: str
    requester_id: str
    requester_role: str
    target_employee_id: str | None
    attachments_text: str
    max_revisions: int

    # Guardrail outputs
    masked_request: str
    pii_result: dict[str, Any]
    injection_result: dict[str, Any]
    guardrail_triggers: list[str]
    blocked: bool

    # Triage outputs
    triage: dict[str, Any]
    allowed_tools: list[str]

    # Specialist & RAG outputs
    specialist_outputs: list[dict[str, Any]]
    retrieved_chunks: list[dict[str, Any]]
    draft_response: str
    proposed_actions: list[dict[str, Any]]
    tool_calls: list[dict[str, Any]]

    # Verification outputs
    verification: dict[str, Any]
    revision_count: int
    verification_feedback: str
    should_revise: bool
    needs_human_review: bool

    # HITL & execution outputs
    requires_hitl: bool
    hitl_decision: str | None
    hitl_operator: str | None
    hitl_note: str | None
    human_feedback: str
    executed_actions: list[dict[str, Any]]

    # Final & telemetry
    final_response: str
    status: str
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: float
    started_at_ms: float
    nodes_visited: Annotated[list[str], _append_unique_nodes]
