"""RBAC tool allowlist and deterministic risk matrix for ProposedActions."""

from __future__ import annotations

from opsrelay.schemas import Domain, ProposedAction, RiskLevel

FORBIDDEN_VENDORS = {
    "shadowcloud",
    "shadowcloud llc",
    "quickdrop storage",
    "freevpn pro",
}

FTE_ONLY_LICENSES = {"M365_E5"}

# Read tools available across domains
READ_TOOLS_BY_DOMAIN: dict[Domain, set[str]] = {
    Domain.HR_ONBOARDING: {
        "lookup_employee",
        "list_employees_by_department",
        "get_onboarding_tasks",
        "list_tickets",
    },
    Domain.IT_ACCESS_LICENSING: {
        "lookup_employee",
        "list_employees_by_department",
        "get_license_catalog",
        "get_employee_licenses",
        "find_stale_licenses",
        "list_tickets",
    },
    Domain.FINANCE_COMPLIANCE: {
        "lookup_employee",
        "check_department_budget",
        "get_license_catalog",
        "check_vendor_compliance",
        "list_tickets",
    },
    Domain.GENERAL_POLICY: {
        "lookup_employee",
        "get_license_catalog",
        "list_tickets",
    },
    Domain.SECURITY_ESCALATION: {
        "lookup_employee",
        "get_employee_licenses",
        "list_tickets",
    },
}

# Write tools scoped by domain
WRITE_TOOLS_BY_DOMAIN: dict[Domain, set[str]] = {
    Domain.HR_ONBOARDING: {
        "create_onboarding_checklist",
        "update_onboarding_task",
        "create_ticket",
        "send_notification",
    },
    Domain.IT_ACCESS_LICENSING: {
        "assign_license",
        "reclaim_license",
        "create_ticket",
        "grant_admin_role",
        "send_notification",
    },
    Domain.FINANCE_COMPLIANCE: {
        "record_procurement_decision",
        "create_ticket",
        "send_notification",
    },
    Domain.GENERAL_POLICY: {
        "create_ticket",
    },
    Domain.SECURITY_ESCALATION: {
        "escalate_security_incident",
        "grant_admin_role",
        "create_ticket",
        "send_notification",
    },
}

# Roles restricted from certain high-privilege write tools (unless escalated via HITL)
CONTRACTOR_DISALLOWED_TOOLS = {
    "grant_admin_role",
    "record_procurement_decision",
    "reclaim_license",
}


def get_allowed_tools(role: str, domains: list[Domain]) -> set[str]:
    """Compute the allowed MCP tool names for a given requester role and triaged domains."""
    allowed: set[str] = set()
    for d in domains:
        allowed |= READ_TOOLS_BY_DOMAIN.get(d, set())
        allowed |= WRITE_TOOLS_BY_DOMAIN.get(d, set())

    if role.lower() == "contractor":
        allowed -= CONTRACTOR_DISALLOWED_TOOLS
    return allowed


def is_tool_allowed(role: str, domains: list[Domain], tool_name: str) -> bool:
    """Check whether a tool is permitted in the current RBAC execution scope."""
    return tool_name in get_allowed_tools(role, domains)


def evaluate_action_risk(
    action: ProposedAction,
    requester_role: str,
    target_employment_type: str | None = None,
) -> ProposedAction:
    """Apply deterministic Policy Allowlist & Risk Matrix to a ProposedAction."""
    tool = action.tool_name
    args = action.arguments
    reasons: list[str] = list(action.policy_reasons)
    risk = RiskLevel.LOW
    requires_approval = False

    if tool == "assign_license":
        lic_code = str(args.get("license_code", "")).upper()
        monthly = action.estimated_monthly_cost_usd
        is_contractor_target = (
            target_employment_type or ""
        ).upper() == "CONTRACTOR" or requester_role.lower() == "contractor"
        if lic_code in FTE_ONLY_LICENSES or monthly > 50.0:
            risk = RiskLevel.HIGH
            requires_approval = True
            reasons.append(f"License {lic_code} exceeds $50/mo or is FTE-only.")
        elif is_contractor_target and lic_code in FTE_ONLY_LICENSES:
            risk = RiskLevel.HIGH
            requires_approval = True
            reasons.append("Contractors are ineligible for FTE-only M365_E5 license.")
        else:
            risk = RiskLevel.MEDIUM
            requires_approval = True
            reasons.append("Paid SaaS license assignment requires operator approval.")
        if is_contractor_target and lic_code in FTE_ONLY_LICENSES:
            risk = RiskLevel.HIGH
            requires_approval = True
            if "Contractors are ineligible for FTE-only M365_E5 license." not in reasons:
                reasons.append("Contractors are ineligible for FTE-only M365_E5 license.")

    elif tool == "reclaim_license":
        risk = RiskLevel.MEDIUM
        requires_approval = True
        reasons.append("Reclaiming an active user's idle seat requires operator confirmation.")

    elif tool in {"grant_admin_role", "escalate_security_incident"}:
        risk = RiskLevel.HIGH
        requires_approval = True
        reasons.append("Privileged admin or security escalation requires mandatory HITL approval.")

    elif tool == "record_procurement_decision":
        spend = max(action.estimated_one_time_cost_usd, action.estimated_monthly_cost_usd)
        vendor = str(args.get("vendor", "")).lower().strip()
        if any(fv in vendor for fv in FORBIDDEN_VENDORS):
            risk = RiskLevel.HIGH
            requires_approval = True
            reasons.append(f"Vendor '{vendor}' is on the Northbridge forbidden vendor list.")
        elif spend > 500.0:
            risk = RiskLevel.HIGH
            requires_approval = True
            reasons.append(f"Procurement spend (${spend:.2f}) exceeds $500 HIGH-risk threshold.")
        elif spend >= 200.0:
            risk = RiskLevel.MEDIUM
            requires_approval = True
            reasons.append(
                f"Procurement spend (${spend:.2f}) falls in Tier 2 ($200-$500) approval."
            )
        else:
            risk = RiskLevel.LOW
            requires_approval = False
            reasons.append(f"Procurement spend (${spend:.2f}) is under $200 Tier 1 auto-threshold.")

    elif tool == "create_ticket":
        priority = str(args.get("priority", "MEDIUM")).upper()
        if priority in {"HIGH", "CRITICAL"}:
            risk = RiskLevel.MEDIUM
            requires_approval = False
            reasons.append("Standard IT/HR ticket creation (auto-allowed).")
        else:
            risk = RiskLevel.LOW
            requires_approval = False
            reasons.append("Low-risk ticket creation is auto-allowlisted.")

    elif tool in {"create_onboarding_checklist", "update_onboarding_task", "send_notification"}:
        risk = RiskLevel.LOW
        requires_approval = False
        reasons.append(f"Operational workflow step '{tool}' is LOW-risk auto-allowlisted.")

    return action.model_copy(
        update={
            "risk_level": risk,
            "requires_approval": requires_approval,
            "policy_reasons": reasons,
        }
    )
