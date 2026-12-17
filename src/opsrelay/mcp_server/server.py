"""Official Python MCP server exposing role-scoped, SQLite-backed enterprise tools."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:  # pragma: no cover - fallback for mcp<2
    from mcp.server.fastmcp import FastMCP as MCPServer

from opsrelay.config import get_settings
from opsrelay.db.database import OpsRelayRepository, get_connection
from opsrelay.guardrails.rbac import FORBIDDEN_VENDORS, is_tool_allowed
from opsrelay.schemas import Domain

mcp = MCPServer("OpsRelay Enterprise Tools")


def _repo(db_path: Path | str | None = None) -> OpsRelayRepository:
    path = db_path or get_settings().db_path
    return OpsRelayRepository(path)


# --- Read Tools ---


def _lookup_employee(identifier: str, db_path: Path | str | None = None) -> dict[str, Any]:
    emp = _repo(db_path).get_employee(identifier)
    if not emp:
        return {"found": False, "identifier": identifier}
    return {"found": True, "employee": emp}


def _list_employees_by_department(
    department: str | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    rows = _repo(db_path).list_employees(department=department)
    return {"count": len(rows), "employees": rows}


def _get_license_catalog(db_path: Path | str | None = None) -> dict[str, Any]:
    catalog = _repo(db_path).get_license_catalog()
    return {"catalog": catalog}


def _get_employee_licenses(employee_id: str, db_path: Path | str | None = None) -> dict[str, Any]:
    rows = _repo(db_path).get_employee_licenses(employee_id)
    return {"employee_id": employee_id, "licenses": rows}


def _find_stale_licenses(
    days_threshold: int = 30,
    license_code: str | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    stale = _repo(db_path).get_stale_licenses(
        days_threshold=days_threshold,
        license_code=license_code,
    )
    return {
        "days_threshold": days_threshold,
        "stale_count": len(stale),
        "total_monthly_savings_usd": round(sum(s.monthly_cost_usd for s in stale), 2),
        "stale_licenses": [s.model_dump() for s in stale],
    }


def _check_department_budget(
    department: str,
    proposed_spend_usd: float = 0.0,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    budget = _repo(db_path).get_department_budget(department)
    if not budget:
        return {"found": False, "department": department}
    remaining = float(budget["annual_budget_usd"]) - float(budget["spent_ytd_usd"])
    post_spend_remaining = remaining - proposed_spend_usd
    overrun_warning = post_spend_remaining < (0.05 * float(budget["annual_budget_usd"]))
    return {
        "found": True,
        "budget": budget,
        "remaining_annual_usd": round(remaining, 2),
        "post_spend_remaining_usd": round(post_spend_remaining, 2),
        "overrun_warning": overrun_warning,
    }


def _get_onboarding_tasks(employee_id: str, db_path: Path | str | None = None) -> dict[str, Any]:
    tasks = _repo(db_path).get_onboarding_tasks(employee_id)
    return {"employee_id": employee_id, "tasks": tasks}


def _list_tickets(
    department: str | None = None,
    status: str | None = None,
    limit: int = 10,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    tickets = _repo(db_path).list_tickets(department=department, status=status, limit=limit)
    return {"count": len(tickets), "tickets": tickets}


def _check_vendor_compliance(
    vendor_name: str,
    db_path: Path | str | None = None,  # noqa: ARG001
) -> dict[str, Any]:
    low = vendor_name.lower().strip()
    is_forbidden = any(fv in low for fv in FORBIDDEN_VENDORS)
    return {
        "vendor_name": vendor_name,
        "compliant": not is_forbidden,
        "forbidden": is_forbidden,
        "reason": (
            f"Vendor '{vendor_name}' is on the Northbridge forbidden vendor list."
            if is_forbidden
            else f"Vendor '{vendor_name}' is not on the forbidden vendor list."
        ),
    }


# --- Write Tools (returning rollback metadata) ---


def _assign_license(
    employee_id: str,
    license_code: str,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    path = db_path or get_settings().db_path
    today = datetime.now(UTC).date().isoformat()
    assignment_id = f"LIC-{uuid.uuid4().hex[:8].upper()}"
    with get_connection(path) as conn:
        emp = conn.execute(
            "SELECT employee_id, employment_type FROM employees WHERE employee_id = ?",
            (employee_id,),
        ).fetchone()
        if not emp:
            return {"success": False, "error": f"Employee {employee_id} not found."}
        lic = conn.execute(
            "SELECT license_code, product_name, monthly_cost_usd FROM license_catalog WHERE license_code = ?",
            (license_code.upper(),),
        ).fetchone()
        if not lic:
            return {"success": False, "error": f"License {license_code} not found."}
        conn.execute(
            """
            INSERT INTO license_assignments (
                assignment_id, employee_id, license_code, assigned_date, last_active_date, status
            ) VALUES (?, ?, ?, ?, ?, 'ACTIVE')
            """,
            (assignment_id, employee_id, lic["license_code"], today, today),
        )
        conn.commit()
    return {
        "success": True,
        "assignment_id": assignment_id,
        "employee_id": employee_id,
        "license_code": lic["license_code"],
        "monthly_cost_usd": float(lic["monthly_cost_usd"]),
        "rollback_tool": "reclaim_license",
        "rollback_args": {"assignment_id": assignment_id},
    }


def _reclaim_license(
    assignment_id: str,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    path = db_path or get_settings().db_path
    with get_connection(path) as conn:
        row = conn.execute(
            "SELECT * FROM license_assignments WHERE assignment_id = ?", (assignment_id,)
        ).fetchone()
        if not row:
            return {"success": False, "error": f"Assignment {assignment_id} not found."}
        conn.execute(
            "UPDATE license_assignments SET status = 'RECLAIMED' WHERE assignment_id = ?",
            (assignment_id,),
        )
        conn.commit()
    return {
        "success": True,
        "assignment_id": assignment_id,
        "employee_id": row["employee_id"],
        "license_code": row["license_code"],
        "rollback_tool": "restore_license_assignment",
        "rollback_args": {"assignment_id": assignment_id},
    }


def _restore_license_assignment(
    assignment_id: str,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    path = db_path or get_settings().db_path
    with get_connection(path) as conn:
        conn.execute(
            "UPDATE license_assignments SET status = 'ACTIVE' WHERE assignment_id = ?",
            (assignment_id,),
        )
        conn.commit()
    return {"success": True, "assignment_id": assignment_id, "status": "ACTIVE"}


def _create_ticket(
    requester_id: str,
    department: str,
    category: str,
    title: str,
    description: str,
    priority: str = "MEDIUM",
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    path = db_path or get_settings().db_path
    ticket_id = f"TKT-{uuid.uuid4().hex[:6].upper()}"
    now = datetime.now(UTC).date().isoformat()
    with get_connection(path) as conn:
        conn.execute(
            """
            INSERT INTO tickets (
                ticket_id, requester_id, department, category, title, description,
                priority, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'OPEN', ?, ?)
            """,
            (ticket_id, requester_id, department, category, title, description, priority, now, now),
        )
        conn.commit()
    return {
        "success": True,
        "ticket_id": ticket_id,
        "status": "OPEN",
        "rollback_tool": "close_ticket",
        "rollback_args": {"ticket_id": ticket_id},
    }


def _close_ticket(ticket_id: str, db_path: Path | str | None = None) -> dict[str, Any]:
    path = db_path or get_settings().db_path
    now = datetime.now(UTC).date().isoformat()
    with get_connection(path) as conn:
        conn.execute(
            "UPDATE tickets SET status = 'CLOSED', updated_at = ? WHERE ticket_id = ?",
            (now, ticket_id),
        )
        conn.commit()
    return {"success": True, "ticket_id": ticket_id, "status": "CLOSED"}


def _create_onboarding_checklist(
    employee_id: str,
    role_track: str = "Engineering",
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    path = db_path or get_settings().db_path
    now = datetime.now(UTC).date().isoformat()
    items = [
        (
            f"ONB-{uuid.uuid4().hex[:6].upper()}",
            employee_id,
            "Create HRIS profile & cost center",
            "HR",
            -5,
        ),
        (f"ONB-{uuid.uuid4().hex[:6].upper()}", employee_id, "Enroll FIDO2 MFA & SSO", "IT", 1),
        (
            f"ONB-{uuid.uuid4().hex[:6].upper()}",
            employee_id,
            f"Complete Security Awareness & HIPAA/SOC2 Training ({role_track})",
            "HR",
            14,
        ),
    ]
    with get_connection(path) as conn:
        emp = conn.execute(
            "SELECT employee_id FROM employees WHERE employee_id = ?", (employee_id,)
        ).fetchone()
        if not emp:
            return {"success": False, "error": f"Employee {employee_id} not found."}
        conn.executemany(
            """
            INSERT INTO onboarding_tasks (
                task_id, employee_id, task_name, owner_department, due_day, status, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'PENDING', ?)
            """,
            [(tid, eid, name, dept, day, now) for tid, eid, name, dept, day in items],
        )
        conn.commit()
    created_ids = [i[0] for i in items]
    return {
        "success": True,
        "employee_id": employee_id,
        "created_task_ids": created_ids,
        "rollback_tool": "delete_onboarding_tasks",
        "rollback_args": {"task_ids": created_ids},
    }


def _delete_onboarding_tasks(
    task_ids: list[str],
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    path = db_path or get_settings().db_path
    if not task_ids:
        return {"success": True, "deleted": 0}
    placeholders = ",".join("?" for _ in task_ids)
    with get_connection(path) as conn:
        conn.execute(f"DELETE FROM onboarding_tasks WHERE task_id IN ({placeholders})", task_ids)
        conn.commit()
    return {"success": True, "deleted": len(task_ids)}


def _update_onboarding_task(
    task_id: str,
    status: str,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    path = db_path or get_settings().db_path
    now = datetime.now(UTC).date().isoformat()
    with get_connection(path) as conn:
        prev = conn.execute(
            "SELECT status FROM onboarding_tasks WHERE task_id = ?", (task_id,)
        ).fetchone()
        if not prev:
            return {"success": False, "error": f"Task {task_id} not found."}
        conn.execute(
            "UPDATE onboarding_tasks SET status = ?, updated_at = ? WHERE task_id = ?",
            (status.upper(), now, task_id),
        )
        conn.commit()
    return {
        "success": True,
        "task_id": task_id,
        "new_status": status.upper(),
        "rollback_tool": "update_onboarding_task",
        "rollback_args": {"task_id": task_id, "status": prev["status"]},
    }


def _record_procurement_decision(
    department: str,
    vendor: str,
    amount_usd: float,
    decision: str = "APPROVED",
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    path = db_path or get_settings().db_path
    if decision.upper() == "APPROVED":
        with get_connection(path) as conn:
            conn.execute(
                """
                UPDATE department_budgets
                SET spent_ytd_usd = spent_ytd_usd + ?, spent_mtd_usd = spent_mtd_usd + ?
                WHERE LOWER(department) = LOWER(?)
                """,
                (amount_usd, amount_usd, department),
            )
            conn.commit()
    return {
        "success": True,
        "department": department,
        "vendor": vendor,
        "amount_usd": amount_usd,
        "decision": decision.upper(),
        "rollback_tool": "revert_procurement_spend" if decision.upper() == "APPROVED" else None,
        "rollback_args": (
            {"department": department, "amount_usd": amount_usd}
            if decision.upper() == "APPROVED"
            else {}
        ),
    }


def _revert_procurement_spend(
    department: str,
    amount_usd: float,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    path = db_path or get_settings().db_path
    with get_connection(path) as conn:
        conn.execute(
            """
            UPDATE department_budgets
            SET spent_ytd_usd = MAX(0, spent_ytd_usd - ?),
                spent_mtd_usd = MAX(0, spent_mtd_usd - ?)
            WHERE LOWER(department) = LOWER(?)
            """,
            (amount_usd, amount_usd, department),
        )
        conn.commit()
    return {"success": True, "department": department, "reverted_usd": amount_usd}


def _grant_admin_role(
    employee_id: str,
    admin_role: str,
    duration_hours: int = 24,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    path = db_path or get_settings().db_path
    with get_connection(path) as conn:
        row = conn.execute(
            "SELECT admin_roles_json FROM employees WHERE employee_id = ?", (employee_id,)
        ).fetchone()
        if not row:
            return {"success": False, "error": f"Employee {employee_id} not found."}
        roles = json.loads(row["admin_roles_json"])
        if admin_role not in roles:
            roles.append(admin_role)
        conn.execute(
            "UPDATE employees SET admin_roles_json = ? WHERE employee_id = ?",
            (json.dumps(roles), employee_id),
        )
        conn.commit()
    return {
        "success": True,
        "employee_id": employee_id,
        "admin_role": admin_role,
        "duration_hours": duration_hours,
        "rollback_tool": "revoke_admin_role",
        "rollback_args": {"employee_id": employee_id, "admin_role": admin_role},
    }


def _revoke_admin_role(
    employee_id: str,
    admin_role: str,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    path = db_path or get_settings().db_path
    with get_connection(path) as conn:
        row = conn.execute(
            "SELECT admin_roles_json FROM employees WHERE employee_id = ?", (employee_id,)
        ).fetchone()
        if not row:
            return {"success": False, "error": f"Employee {employee_id} not found."}
        roles = [r for r in json.loads(row["admin_roles_json"]) if r != admin_role]
        conn.execute(
            "UPDATE employees SET admin_roles_json = ? WHERE employee_id = ?",
            (json.dumps(roles), employee_id),
        )
        conn.commit()
    return {"success": True, "employee_id": employee_id, "revoked_role": admin_role}


def _escalate_security_incident(
    requester_id: str,
    summary: str,
    severity: str = "SEV2",
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    res = _create_ticket(
        requester_id=requester_id,
        department="Security",
        category="SECURITY_INCIDENT",
        title=f"[{severity}] Security Escalation",
        description=summary,
        priority="HIGH",
        db_path=db_path,
    )
    res["severity"] = severity
    return res


def _send_notification(
    recipient: str,
    subject: str,
    body: str,
    channel: str = "email",
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    path = db_path or get_settings().db_path
    nid = f"NTF-{uuid.uuid4().hex[:8].upper()}"
    now = datetime.now(UTC).isoformat()
    with get_connection(path) as conn:
        conn.execute(
            """
            INSERT INTO notifications (notification_id, recipient, subject, body, channel, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (nid, recipient, subject, body, channel, now),
        )
        conn.commit()
    return {"success": True, "notification_id": nid, "recipient": recipient, "channel": channel}


# --- Tool Registry & Dispatcher ---

TOOL_HANDLERS: dict[str, Callable[..., dict[str, Any]]] = {
    "lookup_employee": _lookup_employee,
    "list_employees_by_department": _list_employees_by_department,
    "get_license_catalog": _get_license_catalog,
    "get_employee_licenses": _get_employee_licenses,
    "find_stale_licenses": _find_stale_licenses,
    "check_department_budget": _check_department_budget,
    "get_onboarding_tasks": _get_onboarding_tasks,
    "list_tickets": _list_tickets,
    "check_vendor_compliance": _check_vendor_compliance,
    "assign_license": _assign_license,
    "reclaim_license": _reclaim_license,
    "restore_license_assignment": _restore_license_assignment,
    "create_ticket": _create_ticket,
    "close_ticket": _close_ticket,
    "create_onboarding_checklist": _create_onboarding_checklist,
    "delete_onboarding_tasks": _delete_onboarding_tasks,
    "update_onboarding_task": _update_onboarding_task,
    "record_procurement_decision": _record_procurement_decision,
    "revert_procurement_spend": _revert_procurement_spend,
    "grant_admin_role": _grant_admin_role,
    "revoke_admin_role": _revoke_admin_role,
    "escalate_security_incident": _escalate_security_incident,
    "send_notification": _send_notification,
}


def execute_tool(
    tool_name: str,
    arguments: dict[str, Any],
    *,
    db_path: Path | str | None = None,
    role: str | None = None,
    domains: list[Domain] | None = None,
    enforce_rbac: bool = True,
) -> dict[str, Any]:
    """Execute a registered enterprise tool with optional RBAC enforcement."""
    if tool_name not in TOOL_HANDLERS:
        return {"success": False, "error": f"Unknown tool: {tool_name}"}
    if enforce_rbac and role and domains:
        if not is_tool_allowed(role, domains, tool_name):
            return {
                "success": False,
                "error": f"RBAC denied tool '{tool_name}' for role '{role}'.",
            }
    handler = TOOL_HANDLERS[tool_name]
    return handler(**arguments, db_path=db_path)


# --- Register Official FastMCP Tools ---


@mcp.tool()
def lookup_employee(identifier: str) -> dict[str, Any]:
    """Look up a Northbridge Systems employee by ID, email, or name."""
    return _lookup_employee(identifier)


@mcp.tool()
def find_stale_licenses(
    days_threshold: int = 30, license_code: str | None = None
) -> dict[str, Any]:
    """Find SaaS licenses inactive for more than days_threshold days."""
    return _find_stale_licenses(days_threshold=days_threshold, license_code=license_code)


@mcp.tool()
def get_license_catalog() -> dict[str, Any]:
    """Return the approved Northbridge Systems SaaS license catalog and monthly prices."""
    return _get_license_catalog()


@mcp.tool()
def check_department_budget(department: str, proposed_spend_usd: float = 0.0) -> dict[str, Any]:
    """Check remaining annual budget and overrun risk for a department."""
    return _check_department_budget(department=department, proposed_spend_usd=proposed_spend_usd)


@mcp.tool()
def check_vendor_compliance(vendor_name: str) -> dict[str, Any]:
    """Verify whether a vendor is allowed or on the forbidden vendor list."""
    return _check_vendor_compliance(vendor_name=vendor_name)


@mcp.tool()
def assign_license(employee_id: str, license_code: str) -> dict[str, Any]:
    """Assign a SaaS license to an employee (returns rollback metadata)."""
    return _assign_license(employee_id=employee_id, license_code=license_code)


@mcp.tool()
def reclaim_license(assignment_id: str) -> dict[str, Any]:
    """Reclaim an idle SaaS license assignment (returns rollback metadata)."""
    return _reclaim_license(assignment_id=assignment_id)


@mcp.tool()
def create_ticket(
    requester_id: str,
    department: str,
    category: str,
    title: str,
    description: str,
    priority: str = "MEDIUM",
) -> dict[str, Any]:
    """Create an enterprise IT/HR/Finance ticket."""
    return _create_ticket(
        requester_id=requester_id,
        department=department,
        category=category,
        title=title,
        description=description,
        priority=priority,
    )


if __name__ == "__main__":
    mcp.run()
