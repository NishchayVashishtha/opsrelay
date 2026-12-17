"""Telemetry and audit logging services."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from opsrelay.db.database import OpsRelayRepository
from opsrelay.schemas import MetricsSummaryResponse


def record_audit_log(
    db_path: Path | str,
    *,
    thread_id: str,
    masked_prompt: str,
    nodes_visited: list[str],
    tool_calls: list[dict[str, Any]],
    total_latency_ms: float,
    input_tokens: int,
    output_tokens: int,
    estimated_cost_usd: float,
    guardrail_triggers: list[str],
    citations_verified: int,
    citations_total: int,
    hitl_decision: str | None,
    final_status: str,
) -> str:
    """Persist a structured execution trace to the audit_logs table."""
    log_id = f"AUD-{uuid.uuid4().hex[:10].upper()}"
    repo = OpsRelayRepository(db_path)
    repo.insert_audit_log(
        log_id=log_id,
        thread_id=thread_id,
        masked_prompt=masked_prompt,
        nodes_visited=nodes_visited,
        tool_calls=tool_calls,
        total_latency_ms=total_latency_ms,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        estimated_cost_usd=estimated_cost_usd,
        guardrail_triggers=guardrail_triggers,
        citations_verified=citations_verified,
        citations_total=citations_total,
        hitl_decision=hitl_decision,
        final_status=final_status,
    )
    return log_id


def get_audit_logs(
    db_path: Path | str,
    limit: int = 50,
    search: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    return OpsRelayRepository(db_path).list_audit_logs(limit=limit, search=search, status=status)


def get_metrics_summary(db_path: Path | str) -> MetricsSummaryResponse:
    return OpsRelayRepository(db_path).get_metrics_summary()
