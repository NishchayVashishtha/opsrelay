"""FastAPI endpoint integration tests using isolated temporary storage."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from opsrelay.api.main import create_app
from opsrelay.config import Settings


def _make_client(tmp_path: Path) -> TestClient:
    settings = Settings(
        llm_provider="mock",
        db_path=tmp_path / "api_opsrelay.db",
        checkpoint_db_path=tmp_path / "api_checkpoints.db",
        chroma_dir=tmp_path / "api_chroma",
        policies_dir=Path("data/seed/policies"),
    )
    app = create_app(settings=settings)
    return TestClient(app)


def test_api_end_to_end_lifecycle(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        # 1. Health
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["llm_provider"] == "mock"
        assert health.json()["indexed_chunks"] >= 12

        # 2. Submit HITL-triggering request
        submit = client.post(
            "/api/requests",
            json={
                "prompt": "Provision M365 E5 license ($57/mo) for Liam O'Connor (EMP-002).",
                "requester_id": "EMP-003",
                "requester_role": "manager",
                "target_employee_id": "EMP-002",
            },
        )
        assert submit.status_code == 200
        data = submit.json()
        assert data["status"] == "PENDING_APPROVAL"
        thread_id = data["thread_id"]

        # 3. Pending approvals list
        pending = client.get("/api/approvals/pending")
        assert pending.status_code == 200
        assert any(p["thread_id"] == thread_id for p in pending.json())

        # 4. Approve
        decide = client.post(
            f"/api/approvals/{thread_id}/decide",
            json={
                "decision": "approve",
                "operator": "victor.chen@northbridge.example",
                "note": "OK",
            },
        )
        assert decide.status_code == 200
        decided = decide.json()
        assert decided["status"] == "COMPLETED"
        action_id = decided["executed_actions"][0]["action_id"]

        # 5. Rollback
        rb = client.post(f"/api/actions/{action_id}/rollback?operator=test_api")
        assert rb.status_code == 200
        assert rb.json()["rolled_back"] is True

        # 6. RAG query
        rag = client.post(
            "/api/rag/query",
            json={"query": "What is the inactive license reclaim threshold?", "top_k": 3},
        )
        assert rag.status_code == 200
        assert rag.json()["verification"]["passed"] is True

        # 7. License utilization
        lic = client.get("/api/licenses/utilization")
        assert lic.status_code == 200
        assert lic.json()["total_reclaimable_monthly_usd"] > 0

        # 8. Audit logs & metrics summary
        logs = client.get("/api/audit/logs")
        assert logs.status_code == 200
        assert len(logs.json()) >= 1

        metrics = client.get("/api/metrics/summary")
        assert metrics.status_code == 200
        assert metrics.json()["total_requests"] >= 1

        # 9. Deciding an already-completed thread returns 409 Conflict
        repeat = client.post(
            f"/api/approvals/{thread_id}/decide",
            json={"decision": "approve", "operator": "victor.chen@northbridge.example"},
        )
        assert repeat.status_code == 409

        # 10. Unknown thread returns 404
        missing = client.post(
            "/api/approvals/thr-does-not-exist/decide",
            json={"decision": "approve", "operator": "victor.chen@northbridge.example"},
        )
        assert missing.status_code == 404
