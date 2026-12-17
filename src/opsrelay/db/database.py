"""SQLite database schema and repository layer for Northbridge Systems."""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from opsrelay.schemas import (
    ExecutedAction,
    LicenseCatalogSummary,
    LicenseUtilizationResponse,
    MetricsSummaryResponse,
    PendingApprovalItem,
    StaleLicenseItem,
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS employees (
    employee_id TEXT PRIMARY KEY,
    full_name TEXT NOT NULL,
    email TEXT UNIQUE NOT NULL,
    department TEXT NOT NULL,
    title TEXT NOT NULL,
    role TEXT NOT NULL,
    employment_type TEXT NOT NULL CHECK (employment_type IN ('FTE', 'CONTRACTOR')),
    manager_id TEXT,
    status TEXT NOT NULL DEFAULT 'ACTIVE',
    start_date TEXT NOT NULL,
    admin_roles_json TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS license_catalog (
    license_code TEXT PRIMARY KEY,
    product_name TEXT NOT NULL,
    monthly_cost_usd REAL NOT NULL,
    total_seats INTEGER NOT NULL,
    fte_only INTEGER NOT NULL DEFAULT 0,
    requires_manager_approval INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS license_assignments (
    assignment_id TEXT PRIMARY KEY,
    employee_id TEXT NOT NULL,
    license_code TEXT NOT NULL,
    assigned_date TEXT NOT NULL,
    last_active_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'ACTIVE',
    FOREIGN KEY (employee_id) REFERENCES employees(employee_id),
    FOREIGN KEY (license_code) REFERENCES license_catalog(license_code)
);

CREATE TABLE IF NOT EXISTS department_budgets (
    department TEXT PRIMARY KEY,
    cost_center TEXT NOT NULL,
    annual_budget_usd REAL NOT NULL,
    monthly_budget_usd REAL NOT NULL,
    spent_ytd_usd REAL NOT NULL,
    spent_mtd_usd REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS tickets (
    ticket_id TEXT PRIMARY KEY,
    requester_id TEXT NOT NULL,
    department TEXT NOT NULL,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    priority TEXT NOT NULL DEFAULT 'MEDIUM',
    status TEXT NOT NULL DEFAULT 'OPEN',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS onboarding_tasks (
    task_id TEXT PRIMARY KEY,
    employee_id TEXT NOT NULL,
    task_name TEXT NOT NULL,
    owner_department TEXT NOT NULL,
    due_day INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDING',
    updated_at TEXT NOT NULL,
    FOREIGN KEY (employee_id) REFERENCES employees(employee_id)
);

CREATE TABLE IF NOT EXISTS requests (
    thread_id TEXT PRIMARY KEY,
    requester_id TEXT NOT NULL,
    requester_role TEXT NOT NULL,
    masked_prompt TEXT NOT NULL,
    status TEXT NOT NULL,
    triage_json TEXT NOT NULL DEFAULT '{}',
    final_response TEXT NOT NULL DEFAULT '',
    proposed_actions_json TEXT NOT NULL DEFAULT '[]',
    citations_json TEXT NOT NULL DEFAULT '[]',
    specialist_outputs_json TEXT NOT NULL DEFAULT '[]',
    tool_calls_json TEXT NOT NULL DEFAULT '[]',
    telemetry_json TEXT NOT NULL DEFAULT '{}',
    hitl_decision TEXT,
    hitl_operator TEXT,
    hitl_note TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS executed_actions (
    action_id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    arguments_json TEXT NOT NULL,
    status TEXT NOT NULL,
    result_json TEXT NOT NULL,
    rollback_tool TEXT,
    rollback_args_json TEXT NOT NULL DEFAULT '{}',
    executed_by TEXT NOT NULL,
    executed_at TEXT NOT NULL,
    rolled_back INTEGER NOT NULL DEFAULT 0,
    rolled_back_at TEXT
);

CREATE TABLE IF NOT EXISTS audit_logs (
    log_id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    masked_prompt TEXT NOT NULL,
    nodes_visited_json TEXT NOT NULL,
    tool_calls_json TEXT NOT NULL,
    total_latency_ms REAL NOT NULL,
    input_tokens INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL,
    estimated_cost_usd REAL NOT NULL,
    guardrail_triggers_json TEXT NOT NULL,
    citations_verified INTEGER NOT NULL,
    citations_total INTEGER NOT NULL,
    hitl_decision TEXT,
    final_status TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notifications (
    notification_id TEXT PRIMARY KEY,
    recipient TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    channel TEXT NOT NULL DEFAULT 'email',
    created_at TEXT NOT NULL
);
"""


def get_connection(db_path: Path | str) -> sqlite3.Connection:
    """Open a SQLite connection with Row factory and foreign keys enabled."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: Path | str) -> None:
    """Initialize all OpsRelay database tables."""
    with get_connection(db_path) as conn:
        conn.executescript(SCHEMA_SQL)
        conn.commit()


class OpsRelayRepository:
    """Clean repository abstraction over the OpsRelay SQLite database."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)

    def _conn(self) -> sqlite3.Connection:
        return get_connection(self.db_path)

    # --- Employees ---

    def get_employee(self, identifier: str) -> dict[str, Any] | None:
        """Look up an employee by ID, email, or partial name."""
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT * FROM employees
                WHERE employee_id = ? OR LOWER(email) = LOWER(?) OR LOWER(full_name) LIKE LOWER(?)
                LIMIT 1
                """,
                (identifier, identifier, f"%{identifier}%"),
            ).fetchone()
            return dict(row) if row else None

    def list_employees(self, department: str | None = None) -> list[dict[str, Any]]:
        with self._conn() as conn:
            if department:
                rows = conn.execute(
                    "SELECT * FROM employees WHERE LOWER(department) = LOWER(?) ORDER BY employee_id",
                    (department,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM employees ORDER BY employee_id").fetchall()
            return [dict(r) for r in rows]

    def employee_count(self) -> int:
        with self._conn() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM employees").fetchone()
            return int(row["cnt"]) if row else 0

    # --- Licenses ---

    def get_license_catalog(self) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM license_catalog ORDER BY monthly_cost_usd DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    def get_employee_licenses(self, employee_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT la.*, lc.product_name, lc.monthly_cost_usd, lc.fte_only
                FROM license_assignments la
                JOIN license_catalog lc ON la.license_code = lc.license_code
                WHERE la.employee_id = ? AND la.status = 'ACTIVE'
                """,
                (employee_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_stale_licenses(
        self,
        days_threshold: int = 30,
        license_code: str | None = None,
    ) -> list[StaleLicenseItem]:
        now = datetime.now(UTC).date()
        with self._conn() as conn:
            query = """
                SELECT la.assignment_id, la.employee_id, e.full_name, e.department,
                       la.license_code, lc.product_name, lc.monthly_cost_usd, la.last_active_date
                FROM license_assignments la
                JOIN employees e ON la.employee_id = e.employee_id
                JOIN license_catalog lc ON la.license_code = lc.license_code
                WHERE la.status = 'ACTIVE'
            """
            params: list[Any] = []
            if license_code:
                query += " AND UPPER(la.license_code) = UPPER(?)"
                params.append(license_code)
            rows = conn.execute(query, params).fetchall()

        stale: list[StaleLicenseItem] = []
        for r in rows:
            last_dt = datetime.fromisoformat(r["last_active_date"]).date()
            inactive = (now - last_dt).days
            if inactive > days_threshold:
                stale.append(
                    StaleLicenseItem(
                        assignment_id=r["assignment_id"],
                        employee_id=r["employee_id"],
                        employee_name=r["full_name"],
                        department=r["department"],
                        license_code=r["license_code"],
                        product_name=r["product_name"],
                        monthly_cost_usd=float(r["monthly_cost_usd"]),
                        last_active_date=r["last_active_date"],
                        days_inactive=inactive,
                    )
                )
        stale.sort(key=lambda x: x.days_inactive, reverse=True)
        return stale

    def get_license_utilization(self, days_threshold: int = 30) -> LicenseUtilizationResponse:
        catalog = self.get_license_catalog()
        stale_all = self.get_stale_licenses(days_threshold=days_threshold)
        stale_by_code: dict[str, list[StaleLicenseItem]] = {}
        for item in stale_all:
            stale_by_code.setdefault(item.license_code, []).append(item)

        with self._conn() as conn:
            counts_rows = conn.execute(
                """
                SELECT license_code, COUNT(*) AS cnt
                FROM license_assignments
                WHERE status = 'ACTIVE'
                GROUP BY license_code
                """
            ).fetchall()
        assigned_map = {r["license_code"]: int(r["cnt"]) for r in counts_rows}

        summaries: list[LicenseCatalogSummary] = []
        total_spend = 0.0
        total_savings = 0.0
        for lic in catalog:
            code = lic["license_code"]
            assigned = assigned_map.get(code, 0)
            stale_list = stale_by_code.get(code, [])
            stale_count = len(stale_list)
            active_count = max(0, assigned - stale_count)
            monthly_cost = float(lic["monthly_cost_usd"])
            savings = round(stale_count * monthly_cost, 2)
            total_spend += assigned * monthly_cost
            total_savings += savings
            summaries.append(
                LicenseCatalogSummary(
                    license_code=code,
                    product_name=lic["product_name"],
                    monthly_cost_usd=monthly_cost,
                    total_seats=int(lic["total_seats"]),
                    assigned_seats=assigned,
                    active_seats=active_count,
                    stale_seats=stale_count,
                    reclaimable_monthly_savings_usd=savings,
                )
            )
        return LicenseUtilizationResponse(
            catalog_summary=summaries,
            stale_assignments=stale_all,
            total_monthly_spend_usd=round(total_spend, 2),
            total_reclaimable_monthly_usd=round(total_savings, 2),
        )

    # --- Budgets & Tickets & Onboarding ---

    def get_department_budget(self, department: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM department_budgets WHERE LOWER(department) = LOWER(?)",
                (department,),
            ).fetchone()
            return dict(row) if row else None

    def get_onboarding_tasks(self, employee_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM onboarding_tasks WHERE employee_id = ? ORDER BY due_day",
                (employee_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def list_tickets(
        self,
        department: str | None = None,
        status: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM tickets WHERE 1=1"
        params: list[Any] = []
        if department:
            query += " AND LOWER(department) = LOWER(?)"
            params.append(department)
        if status:
            query += " AND UPPER(status) = UPPER(?)"
            params.append(status)
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        with self._conn() as conn:
            rows = conn.execute(query, params).fetchall()
            return [dict(r) for r in rows]

    # --- Requests & HITL ---

    def upsert_request(
        self,
        *,
        thread_id: str,
        requester_id: str,
        requester_role: str,
        masked_prompt: str,
        status: str,
        triage_json: str,
        final_response: str,
        proposed_actions_json: str,
        citations_json: str,
        specialist_outputs_json: str,
        tool_calls_json: str,
        telemetry_json: str,
        hitl_decision: str | None = None,
        hitl_operator: str | None = None,
        hitl_note: str | None = None,
    ) -> None:
        now = datetime.now(UTC).isoformat()
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT created_at FROM requests WHERE thread_id = ?", (thread_id,)
            ).fetchone()
            created_at = existing["created_at"] if existing else now
            conn.execute(
                """
                INSERT INTO requests (
                    thread_id, requester_id, requester_role, masked_prompt, status,
                    triage_json, final_response, proposed_actions_json, citations_json,
                    specialist_outputs_json, tool_calls_json, telemetry_json,
                    hitl_decision, hitl_operator, hitl_note, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(thread_id) DO UPDATE SET
                    status = excluded.status,
                    triage_json = excluded.triage_json,
                    final_response = excluded.final_response,
                    proposed_actions_json = excluded.proposed_actions_json,
                    citations_json = excluded.citations_json,
                    specialist_outputs_json = excluded.specialist_outputs_json,
                    tool_calls_json = excluded.tool_calls_json,
                    telemetry_json = excluded.telemetry_json,
                    hitl_decision = excluded.hitl_decision,
                    hitl_operator = excluded.hitl_operator,
                    hitl_note = excluded.hitl_note,
                    updated_at = excluded.updated_at
                """,
                (
                    thread_id,
                    requester_id,
                    requester_role,
                    masked_prompt,
                    status,
                    triage_json,
                    final_response,
                    proposed_actions_json,
                    citations_json,
                    specialist_outputs_json,
                    tool_calls_json,
                    telemetry_json,
                    hitl_decision,
                    hitl_operator,
                    hitl_note,
                    created_at,
                    now,
                ),
            )
            conn.commit()

    def get_request(self, thread_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM requests WHERE thread_id = ?", (thread_id,)
            ).fetchone()
            return dict(row) if row else None

    def list_pending_approvals(self) -> list[PendingApprovalItem]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM requests WHERE status = 'PENDING_APPROVAL' ORDER BY created_at DESC"
            ).fetchall()
        items: list[PendingApprovalItem] = []
        for r in rows:
            items.append(
                PendingApprovalItem(
                    thread_id=r["thread_id"],
                    requester_id=r["requester_id"],
                    requester_role=r["requester_role"],
                    masked_prompt=r["masked_prompt"],
                    proposed_actions=json.loads(r["proposed_actions_json"]),
                    verified_citations=json.loads(r["citations_json"]),
                    draft_response=r["final_response"],
                    created_at=r["created_at"],
                )
            )
        return items

    # --- Executed Actions ---

    def save_executed_action(self, action: ExecutedAction) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO executed_actions (
                    action_id, thread_id, tool_name, arguments_json, status,
                    result_json, rollback_tool, rollback_args_json,
                    executed_by, executed_at, rolled_back, rolled_back_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    action.action_id,
                    action.thread_id,
                    action.tool_name,
                    json.dumps(action.arguments),
                    action.status,
                    json.dumps(action.result),
                    action.rollback_tool,
                    json.dumps(action.rollback_args),
                    action.executed_by,
                    action.executed_at,
                    1 if action.rolled_back else 0,
                    action.rolled_back_at,
                ),
            )
            conn.commit()

    def get_executed_actions_for_thread(self, thread_id: str) -> list[ExecutedAction]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM executed_actions WHERE thread_id = ? ORDER BY executed_at",
                (thread_id,),
            ).fetchall()
        return [self._row_to_executed_action(r) for r in rows]

    def list_recent_executed_actions(self, limit: int = 25) -> list[ExecutedAction]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM executed_actions ORDER BY executed_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [self._row_to_executed_action(r) for r in rows]

    def get_executed_action(self, action_id: str) -> ExecutedAction | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM executed_actions WHERE action_id = ?", (action_id,)
            ).fetchone()
        return self._row_to_executed_action(row) if row else None

    def mark_action_rolled_back(self, action_id: str) -> ExecutedAction | None:
        now = datetime.now(UTC).isoformat()
        with self._conn() as conn:
            conn.execute(
                """
                UPDATE executed_actions
                SET rolled_back = 1, rolled_back_at = ?, status = 'ROLLED_BACK'
                WHERE action_id = ?
                """,
                (now, action_id),
            )
            conn.commit()
        return self.get_executed_action(action_id)

    @staticmethod
    def _row_to_executed_action(row: sqlite3.Row) -> ExecutedAction:
        return ExecutedAction(
            action_id=row["action_id"],
            thread_id=row["thread_id"],
            tool_name=row["tool_name"],
            arguments=json.loads(row["arguments_json"]),
            status=row["status"],
            result=json.loads(row["result_json"]),
            rollback_tool=row["rollback_tool"],
            rollback_args=json.loads(row["rollback_args_json"]),
            executed_by=row["executed_by"],
            executed_at=row["executed_at"],
            rolled_back=bool(row["rolled_back"]),
            rolled_back_at=row["rolled_back_at"],
        )

    # --- Audit & Metrics ---

    def insert_audit_log(
        self,
        *,
        log_id: str,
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
    ) -> None:
        now = datetime.now(UTC).isoformat()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO audit_logs (
                    log_id, thread_id, masked_prompt, nodes_visited_json, tool_calls_json,
                    total_latency_ms, input_tokens, output_tokens, estimated_cost_usd,
                    guardrail_triggers_json, citations_verified, citations_total,
                    hitl_decision, final_status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    log_id,
                    thread_id,
                    masked_prompt,
                    json.dumps(nodes_visited),
                    json.dumps(tool_calls),
                    total_latency_ms,
                    input_tokens,
                    output_tokens,
                    estimated_cost_usd,
                    json.dumps(guardrail_triggers),
                    citations_verified,
                    citations_total,
                    hitl_decision,
                    final_status,
                    now,
                ),
            )
            conn.commit()

    def list_audit_logs(
        self,
        limit: int = 50,
        search: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM audit_logs WHERE 1=1"
        params: list[Any] = []
        if search:
            query += " AND (LOWER(masked_prompt) LIKE LOWER(?) OR LOWER(thread_id) LIKE LOWER(?))"
            params.extend([f"%{search}%", f"%{search}%"])
        if status:
            query += " AND UPPER(final_status) = UPPER(?)"
            params.append(status)
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        with self._conn() as conn:
            rows = conn.execute(query, params).fetchall()
        results: list[dict[str, Any]] = []
        for r in rows:
            results.append(
                {
                    "log_id": r["log_id"],
                    "thread_id": r["thread_id"],
                    "masked_prompt": r["masked_prompt"],
                    "nodes_visited": json.loads(r["nodes_visited_json"]),
                    "tool_calls": json.loads(r["tool_calls_json"]),
                    "total_latency_ms": r["total_latency_ms"],
                    "input_tokens": r["input_tokens"],
                    "output_tokens": r["output_tokens"],
                    "estimated_cost_usd": r["estimated_cost_usd"],
                    "guardrail_triggers": json.loads(r["guardrail_triggers_json"]),
                    "citations_verified": r["citations_verified"],
                    "citations_total": r["citations_total"],
                    "hitl_decision": r["hitl_decision"],
                    "final_status": r["final_status"],
                    "created_at": r["created_at"],
                }
            )
        return results

    def get_metrics_summary(self) -> MetricsSummaryResponse:
        with self._conn() as conn:
            req_rows = conn.execute("SELECT status FROM requests").fetchall()
            log_rows = conn.execute(
                """
                SELECT total_latency_ms, input_tokens, output_tokens, estimated_cost_usd,
                       guardrail_triggers_json, citations_verified, citations_total
                FROM audit_logs
                """
            ).fetchall()

        status_counts: dict[str, int] = {}
        for r in req_rows:
            status_counts[r["status"]] = status_counts.get(r["status"], 0) + 1

        latencies = sorted(float(r["total_latency_ms"]) for r in log_rows)
        total_in = sum(int(r["input_tokens"]) for r in log_rows)
        total_out = sum(int(r["output_tokens"]) for r in log_rows)
        total_cost = round(sum(float(r["estimated_cost_usd"]) for r in log_rows), 6)

        pii_count = 0
        cit_ver = 0
        cit_tot = 0
        for r in log_rows:
            triggers = json.loads(r["guardrail_triggers_json"])
            if any("PII_REDACTED" in t for t in triggers):
                pii_count += 1
            cit_ver += int(r["citations_verified"])
            cit_tot += int(r["citations_total"])

        total_reqs = len(req_rows)
        blocked = status_counts.get("BLOCKED", 0)
        return MetricsSummaryResponse(
            total_requests=total_reqs,
            completed_count=status_counts.get("COMPLETED", 0),
            pending_approval_count=status_counts.get("PENDING_APPROVAL", 0),
            blocked_count=blocked,
            rejected_count=status_counts.get("REJECTED", 0),
            needs_human_review_count=status_counts.get("NEEDS_HUMAN_REVIEW", 0),
            p50_latency_ms=_percentile(latencies, 50),
            p95_latency_ms=_percentile(latencies, 95),
            total_input_tokens=total_in,
            total_output_tokens=total_out,
            total_estimated_cost_usd=total_cost,
            guardrail_block_rate=round(blocked / total_reqs, 4) if total_reqs else 0.0,
            pii_redaction_count=pii_count,
            citation_verification_rate=round(cit_ver / cit_tot, 4) if cit_tot else 1.0,
        )


def _percentile(sorted_vals: list[float], pct: int) -> float:
    if not sorted_vals:
        return 0.0
    idx = math.ceil((pct / 100) * len(sorted_vals)) - 1
    idx = max(0, min(idx, len(sorted_vals) - 1))
    return round(sorted_vals[idx], 2)
