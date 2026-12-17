"""Action rollback service for reversing executed enterprise write actions."""

from __future__ import annotations

from pathlib import Path

from opsrelay.db.database import OpsRelayRepository
from opsrelay.mcp_server.server import execute_tool
from opsrelay.schemas import ExecutedAction
from opsrelay.services.telemetry import record_audit_log


def rollback_action(
    db_path: Path | str,
    action_id: str,
    operator: str = "operator",
) -> ExecutedAction:
    """Undo a previously executed reversible write action and record an audit event."""
    repo = OpsRelayRepository(db_path)
    action = repo.get_executed_action(action_id)
    if not action:
        raise ValueError(f"Executed action '{action_id}' not found.")
    if action.rolled_back:
        raise ValueError(f"Executed action '{action_id}' has already been rolled back.")
    if not action.rollback_tool:
        raise ValueError(f"Executed action '{action_id}' ({action.tool_name}) is not reversible.")

    res = execute_tool(
        action.rollback_tool,
        action.rollback_args,
        db_path=db_path,
        enforce_rbac=False,
    )
    if not res.get("success", True):
        raise RuntimeError(f"Rollback tool '{action.rollback_tool}' failed: {res.get('error')}")

    updated = repo.mark_action_rolled_back(action_id)
    assert updated is not None

    record_audit_log(
        db_path,
        thread_id=action.thread_id,
        masked_prompt=f"ROLLBACK {action_id} ({action.tool_name} -> {action.rollback_tool})",
        nodes_visited=["rollback_service"],
        tool_calls=[
            {"tool_name": action.rollback_tool, "arguments": action.rollback_args, "success": True}
        ],
        total_latency_ms=1.0,
        input_tokens=0,
        output_tokens=0,
        estimated_cost_usd=0.0,
        guardrail_triggers=[f"ROLLBACK_BY:{operator}"],
        citations_verified=0,
        citations_total=0,
        hitl_decision="rollback",
        final_status="ROLLED_BACK",
    )
    return updated
