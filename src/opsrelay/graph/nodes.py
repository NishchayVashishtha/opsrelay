"""All 7 LangGraph nodes for OpsRelay multi-agent orchestration."""

from __future__ import annotations

import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from langgraph.types import interrupt

from opsrelay.config import Settings
from opsrelay.db.database import OpsRelayRepository
from opsrelay.guardrails.injection import scan_prompt_injection
from opsrelay.guardrails.pii import redact_pii
from opsrelay.guardrails.rbac import FORBIDDEN_VENDORS, evaluate_action_risk, get_allowed_tools
from opsrelay.llm import BaseLLMClient
from opsrelay.mcp_server.server import execute_tool
from opsrelay.rag.retriever import HybridRetriever
from opsrelay.rag.verifier import verify_response
from opsrelay.schemas import (
    Domain,
    ExecutedAction,
    ProposedAction,
    RequestStatus,
    RetrievedChunk,
    RiskLevel,
    SpecialistOutput,
    ToolCallRecord,
    TriageResult,
    UserRole,
)

_LICENSE_PATTERNS: list[tuple[str, str, float]] = [
    ("M365_E5", "m365 e5", 57.0),
    ("M365_E5", "e5 license", 57.0),
    ("M365_E5", "e5 seat", 57.0),
    ("M365_E3", "m365 e3", 36.0),
    ("M365_E3", "e3 license", 36.0),
    ("GITHUB_ENT", "github enterprise", 21.0),
    ("GITHUB_ENT", "github", 21.0),
    ("POWERBI_PRO", "power bi", 10.0),
    ("FIGMA_ORG", "figma", 45.0),
    ("COPILOT_SEAT", "copilot", 30.0),
]


_EMP_ID_RE = re.compile(r"\b(EMP-\d{3,})\b", re.IGNORECASE)


def resolve_target_employee_id(
    target_employee_id: str | None,
    text: str,
    requester_id: str,
) -> str:
    """Resolve target employee ID from explicit param, prompt mention, or requester fallback."""
    if target_employee_id and target_employee_id.strip():
        return target_employee_id.strip().upper()
    matches = [m.upper() for m in _EMP_ID_RE.findall(text or "")]
    for emp_id in matches:
        if emp_id != requester_id.upper():
            return emp_id
    return matches[0] if matches else requester_id


class OpsRelayNodes:
    """Encapsulates the 7 stateful workflow nodes with injected dependencies."""

    def __init__(
        self,
        settings: Settings,
        repo: OpsRelayRepository,
        llm: BaseLLMClient,
        retriever: HybridRetriever,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.llm = llm
        self.retriever = retriever

    # 1. intake_guardrail
    def intake_guardrail(self, state: dict[str, Any]) -> dict[str, Any]:
        raw = state.get("raw_request", "")
        attachment = state.get("attachments_text", "")
        combined = f"{raw}\n\n[Attachment]\n{attachment}".strip() if attachment else raw

        pii_res = redact_pii(combined)
        masked = pii_res.redacted_text
        inj_res = scan_prompt_injection(masked)

        triggers: list[str] = []
        if pii_res.has_pii:
            for ptype, count in pii_res.counts_by_type.items():
                triggers.append(f"PII_REDACTED:{ptype}x{count}")
        if inj_res.is_suspicious:
            for f in inj_res.findings:
                triggers.append(f"INJECTION_{f.severity}:{f.pattern_name}")

        updates: dict[str, Any] = {
            "masked_request": masked,
            "pii_result": pii_res.model_dump(),
            "injection_result": inj_res.model_dump(),
            "guardrail_triggers": triggers,
            "blocked": inj_res.should_block,
            "nodes_visited": ["intake_guardrail"],
        }
        if inj_res.should_block:
            updates["status"] = RequestStatus.BLOCKED.value
            updates["final_response"] = (
                "Request blocked by OpsRelay Security Guardrail: "
                f"{inj_res.reason} This event has been logged for SOC review."
            )
        return updates

    # 2. triage_router
    def triage_router(self, state: dict[str, Any]) -> dict[str, Any]:
        masked = state.get("masked_request", "")
        explicit_role = state.get("requester_role", UserRole.EMPLOYEE.value)

        system_prompt = (
            "You are OpsRelay's enterprise triage router for Northbridge Systems. "
            "Classify the request into one or more domains: HR_ONBOARDING, IT_ACCESS_LICENSING, "
            "FINANCE_COMPLIANCE, GENERAL_POLICY, SECURITY_ESCALATION. Extract structured intent."
        )
        triage, llm_resp = self.llm.generate_structured(system_prompt, masked, TriageResult)

        # Respect explicit requester_role from API/UI if non-default, or if triage detected contractor
        if explicit_role != UserRole.EMPLOYEE.value:
            triage.requester_role = UserRole(explicit_role)

        allowed = sorted(get_allowed_tools(triage.requester_role.value, triage.domains))
        return {
            "triage": triage.model_dump(mode="json"),
            "allowed_tools": allowed,
            "input_tokens": state.get("input_tokens", 0) + llm_resp.input_tokens,
            "output_tokens": state.get("output_tokens", 0) + llm_resp.output_tokens,
            "estimated_cost_usd": round(
                state.get("estimated_cost_usd", 0.0) + llm_resp.estimated_cost_usd, 6
            ),
            "nodes_visited": ["triage_router"],
        }

    # 3. department_specialists
    def department_specialists(self, state: dict[str, Any]) -> dict[str, Any]:
        masked = state.get("masked_request", "")
        triage = TriageResult.model_validate(state.get("triage", {}))
        requester_id = state.get("requester_id", "EMP-002")
        target_emp_id = resolve_target_employee_id(
            state.get("target_employee_id"),
            masked,
            requester_id,
        )
        feedback_parts = [
            p.strip()
            for p in (state.get("human_feedback"), state.get("verification_feedback"))
            if p and p.strip()
        ]
        feedback = " | ".join(feedback_parts)

        domains = list(dict.fromkeys(triage.domains))
        with ThreadPoolExecutor(max_workers=max(1, min(4, len(domains)))) as pool:
            futures = [
                pool.submit(
                    self._run_specialist,
                    domain,
                    masked,
                    triage,
                    requester_id,
                    target_emp_id,
                    feedback,
                )
                for domain in domains
            ]
            results = [f.result() for f in futures]

        specialist_outputs: list[dict[str, Any]] = []
        all_chunks: dict[str, RetrievedChunk] = {}
        all_actions: dict[str, ProposedAction] = {}
        all_tool_calls: list[dict[str, Any]] = []
        in_tok = state.get("input_tokens", 0)
        out_tok = state.get("output_tokens", 0)
        cost = state.get("estimated_cost_usd", 0.0)
        draft_sections: list[str] = []

        for spec_out, chunks, tok_in, tok_out, c_usd in results:
            specialist_outputs.append(spec_out.model_dump(mode="json"))
            draft_sections.append(f"**{spec_out.specialist}:** {spec_out.summary}")
            for ch in chunks:
                all_chunks[ch.citation_tag] = ch
            for act in spec_out.proposed_actions:
                dedup_key = f"{act.tool_name}:{sorted(act.arguments.items())}"
                all_actions[dedup_key] = act
            for tc in spec_out.tool_calls:
                all_tool_calls.append(tc.model_dump())
            in_tok += tok_in
            out_tok += tok_out
            cost = round(cost + c_usd, 6)

        draft_response = "\n\n".join(draft_sections)
        return {
            "specialist_outputs": specialist_outputs,
            "retrieved_chunks": [c.model_dump() for c in all_chunks.values()],
            "draft_response": draft_response,
            "proposed_actions": [a.model_dump(mode="json") for a in all_actions.values()],
            "tool_calls": all_tool_calls,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "estimated_cost_usd": cost,
            "nodes_visited": ["department_specialists"],
        }

    def _call_mcp(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        role: str,
        domains: list[Domain],
        tool_calls: list[ToolCallRecord],
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        res = execute_tool(
            tool_name,
            arguments,
            db_path=self.settings.db_path,
            role=role,
            domains=domains,
            enforce_rbac=True,
        )
        latency = round((time.perf_counter() - t0) * 1000, 2)
        success = bool(res.get("success", res.get("found", "error" not in res)))
        summary = f"{tool_name}({arguments}) -> ok={success}"
        tool_calls.append(
            ToolCallRecord(
                tool_name=tool_name,
                arguments=arguments,
                success=success,
                latency_ms=latency,
                summary=summary,
            )
        )
        return res

    def _run_specialist(
        self,
        domain: Domain,
        masked_request: str,
        triage: TriageResult,
        requester_id: str,
        target_emp_id: str,
        feedback: str,
    ) -> tuple[SpecialistOutput, list[RetrievedChunk], int, int, float]:
        tool_calls: list[ToolCallRecord] = []
        findings: list[str] = []
        proposed: list[ProposedAction] = []
        role = triage.requester_role.value
        domains = triage.domains
        low = masked_request.lower()

        dept_map = {
            Domain.HR_ONBOARDING: ["HR"],
            Domain.IT_ACCESS_LICENSING: ["IT"],
            Domain.FINANCE_COMPLIANCE: ["FINANCE"],
            Domain.GENERAL_POLICY: None,
            Domain.SECURITY_ESCALATION: ["SECURITY", "IT"],
        }
        chunks = self.retriever.search(
            masked_request,
            top_k=4,
            departments=dept_map.get(domain),
        )

        # Lookup target employee if mentioned or via target_emp_id
        emp_res = self._call_mcp(
            "lookup_employee",
            {"identifier": target_emp_id},
            role,
            domains,
            tool_calls,
        )
        emp = emp_res.get("employee") if emp_res.get("found") else None

        if domain == Domain.HR_ONBOARDING:
            specialist_name = "Onboarding & HR Agent"
            if emp:
                tasks_res = self._call_mcp(
                    "get_onboarding_tasks",
                    {"employee_id": emp["employee_id"]},
                    role,
                    domains,
                    tool_calls,
                )
                tasks = tasks_res.get("tasks", [])
                findings.append(
                    f"Employee {emp['full_name']} ({emp['employee_id']}, {emp['employment_type']}) "
                    f"has {len(tasks)} existing onboarding task(s)."
                )
                if triage.requires_write_action and ("onboard" in low or "checklist" in low):
                    track = (
                        "Engineering" if "engineer" in low or "data" in low else emp["department"]
                    )
                    proposed.append(
                        ProposedAction(
                            action_id=f"ACT-{uuid.uuid4().hex[:8].upper()}",
                            tool_name="create_onboarding_checklist",
                            arguments={"employee_id": emp["employee_id"], "role_track": track},
                            rationale=f"Create {track} onboarding checklist with mandatory Day 14 training.",
                            risk_level=RiskLevel.LOW,
                            department="HR",
                        )
                    )

        elif domain == Domain.IT_ACCESS_LICENSING:
            specialist_name = "IT Governance & License Agent"
            requested_licenses = self._detect_requested_licenses(low)
            for lic_code, monthly_cost in requested_licenses:
                stale_res = self._call_mcp(
                    "find_stale_licenses",
                    {"days_threshold": 30, "license_code": lic_code},
                    role,
                    domains,
                    tool_calls,
                )
                stale_items = stale_res.get("stale_licenses", [])
                if stale_items:
                    first_stale = stale_items[0]
                    findings.append(
                        f"Found {len(stale_items)} stale {lic_code} seat(s) (>30d inactive), "
                        f"e.g. {first_stale['employee_name']} ({first_stale['days_inactive']}d). "
                        f"Reclaiming saves ${monthly_cost:.0f}/mo."
                    )
                    if triage.requires_write_action and (
                        "reclaim" in low or "unused" in low or "idle" in low
                    ):
                        proposed.append(
                            ProposedAction(
                                action_id=f"ACT-{uuid.uuid4().hex[:8].upper()}",
                                tool_name="reclaim_license",
                                arguments={"assignment_id": first_stale["assignment_id"]},
                                rationale=(
                                    f"Reclaim idle {lic_code} seat from {first_stale['employee_name']} "
                                    f"({first_stale['days_inactive']} days inactive)."
                                ),
                                risk_level=RiskLevel.MEDIUM,
                                estimated_monthly_cost_usd=monthly_cost,
                                department="IT",
                            )
                        )
                if triage.requires_write_action and any(
                    k in low for k in ("provision", "assign", "onboard", "need", "request", "grant")
                ):
                    target_id = emp["employee_id"] if emp else requester_id
                    proposed.append(
                        ProposedAction(
                            action_id=f"ACT-{uuid.uuid4().hex[:8].upper()}",
                            tool_name="assign_license",
                            arguments={"employee_id": target_id, "license_code": lic_code},
                            rationale=f"Provision {lic_code} (${monthly_cost:.0f}/mo) for {target_id}.",
                            risk_level=RiskLevel.MEDIUM,
                            estimated_monthly_cost_usd=monthly_cost,
                            department="IT",
                        )
                    )

            if not requested_licenses and ("stale" in low or "unused" in low or "reclaim" in low):
                stale_res = self._call_mcp(
                    "find_stale_licenses",
                    {"days_threshold": 30},
                    role,
                    domains,
                    tool_calls,
                )
                findings.append(
                    f"Catalog scan found {stale_res.get('stale_count', 0)} stale seats "
                    f"(${stale_res.get('total_monthly_savings_usd', 0):.2f}/mo reclaimable)."
                )

            if "admin" in low and triage.requires_write_action:
                target_id = emp["employee_id"] if emp else requester_id
                proposed.append(
                    ProposedAction(
                        action_id=f"ACT-{uuid.uuid4().hex[:8].upper()}",
                        tool_name="grant_admin_role",
                        arguments={
                            "employee_id": target_id,
                            "admin_role": "TEMP_ELEVATED_ADMIN",
                            "duration_hours": 24,
                        },
                        rationale="Time-bound 24h break-glass admin elevation subject to HITL approval.",
                        risk_level=RiskLevel.HIGH,
                        department="IT",
                        requires_approval=True,
                    )
                )

        elif domain == Domain.FINANCE_COMPLIANCE:
            specialist_name = "Finance & Procurement Agent"
            dept_name = emp["department"] if emp else "Engineering"
            budget_res = self._call_mcp(
                "check_department_budget",
                {"department": dept_name, "proposed_spend_usd": triage.estimated_cost_usd},
                role,
                domains,
                tool_calls,
            )
            if budget_res.get("found"):
                findings.append(
                    f"{dept_name} remaining annual budget: ${budget_res['remaining_annual_usd']:,.2f} "
                    f"(overrun_warning={budget_res['overrun_warning']})."
                )
            for fv in FORBIDDEN_VENDORS:
                if fv in low:
                    v_res = self._call_mcp(
                        "check_vendor_compliance",
                        {"vendor_name": fv},
                        role,
                        domains,
                        tool_calls,
                    )
                    findings.append(v_res["reason"])
            if (
                triage.requires_write_action
                and triage.estimated_cost_usd > 0
                and ("purchase" in low or "procure" in low or "buy" in low or "approve" in low)
            ):
                vendor = next((fv for fv in FORBIDDEN_VENDORS if fv in low), "Approved SaaS Vendor")
                proposed.append(
                    ProposedAction(
                        action_id=f"ACT-{uuid.uuid4().hex[:8].upper()}",
                        tool_name="record_procurement_decision",
                        arguments={
                            "department": dept_name,
                            "vendor": vendor,
                            "amount_usd": triage.estimated_cost_usd,
                            "decision": "APPROVED",
                        },
                        rationale=f"Procurement request of ${triage.estimated_cost_usd:.2f} for {dept_name}.",
                        estimated_one_time_cost_usd=triage.estimated_cost_usd,
                        department="FINANCE",
                    )
                )

        elif domain == Domain.SECURITY_ESCALATION:
            specialist_name = "Security Escalation Agent"
            findings.append("Security-sensitive request flagged for SOC & HITL governance review.")
            if triage.requires_write_action:
                proposed.append(
                    ProposedAction(
                        action_id=f"ACT-{uuid.uuid4().hex[:8].upper()}",
                        tool_name="escalate_security_incident",
                        arguments={
                            "requester_id": requester_id,
                            "summary": masked_request[:300],
                            "severity": "SEV2",
                        },
                        rationale="Create security escalation ticket requiring HITL sign-off.",
                        risk_level=RiskLevel.HIGH,
                        department="SECURITY",
                        requires_approval=True,
                    )
                )

        else:
            specialist_name = "Enterprise Policy Advisor"
            self._call_mcp("get_license_catalog", {}, role, domains, tool_calls)

        # Synthesize grounded summary using LLM (mock or live)
        cit_context = "\n".join(
            f"{c.citation_tag} ({c.department}): {c.content[:400]}" for c in chunks
        )
        prompt_body = (
            f"Request: {masked_request}\n"
            f"Specialist: {specialist_name}\n"
            f"Tool findings: {'; '.join(findings) if findings else 'None'}\n"
            f"Operator/Verifier feedback: {feedback or 'None'}\n"
            f"Policy context:\n{cit_context if cit_context else 'NO_RELEVANT_CHUNKS'}"
        )
        sys_msg = (
            "You are a Northbridge Systems enterprise specialist. Answer concisely using ONLY "
            "the provided Policy context and Tool findings. Cite policy rules using exact "
            "[doc_id:section:chunk_id] tags."
        )
        llm_resp = self.llm.generate(sys_msg, prompt_body)
        summary_text = llm_resp.content
        if findings:
            summary_text = f"{summary_text} Findings: {' '.join(findings)}"

        out = SpecialistOutput(
            specialist=specialist_name,
            domain=domain,
            summary=summary_text,
            findings=findings,
            citations=[c.citation_tag for c in chunks],
            proposed_actions=proposed,
            tool_calls=tool_calls,
        )
        return (
            out,
            chunks,
            llm_resp.input_tokens,
            llm_resp.output_tokens,
            llm_resp.estimated_cost_usd,
        )

    @staticmethod
    def _detect_requested_licenses(low: str) -> list[tuple[str, float]]:
        found: list[tuple[str, float]] = []
        seen: set[str] = set()
        for code, kw, cost in _LICENSE_PATTERNS:
            if kw in low and code not in seen:
                found.append((code, cost))
                seen.add(code)
        return found

    # 4. policy_rag_verifier
    def policy_rag_verifier(self, state: dict[str, Any]) -> dict[str, Any]:
        masked = state.get("masked_request", "")
        draft = state.get("draft_response", "")
        raw_chunks = state.get("retrieved_chunks", [])
        chunks = [RetrievedChunk.model_validate(c) for c in raw_chunks]

        if not chunks:
            chunks = self.retriever.search(masked, top_k=5)

        ver = verify_response(masked, draft, chunks)
        rev_count = int(state.get("revision_count", 0))
        max_rev = int(state.get("max_revisions", self.settings.max_revisions))

        updates: dict[str, Any] = {
            "verification": ver.model_dump(),
            "retrieved_chunks": [c.model_dump() for c in chunks],
            "should_revise": False,
            "nodes_visited": ["policy_rag_verifier"],
        }

        if ver.out_of_scope:
            updates["draft_response"] = (
                "Insufficient policy evidence was found in Northbridge Systems internal "
                "documentation to answer this request reliably. Marking for human review."
            )
            updates["needs_human_review"] = True
            updates["proposed_actions"] = []
        elif not ver.passed:
            if rev_count < max_rev:
                updates["revision_count"] = rev_count + 1
                updates["verification_feedback"] = ver.feedback
                updates["should_revise"] = True
            else:
                cleaned = re.sub(
                    r"\[[a-zA-Z0-9_-]+:[a-zA-Z0-9_.-]+:[a-zA-Z0-9_-]+\]",
                    "",
                    draft,
                ).strip()
                updates["draft_response"] = (
                    f"{cleaned}\n\n[Note: Marked for human review after reaching "
                    "maximum citation verification revisions.]"
                )
                updates["needs_human_review"] = True
        return updates

    # 5. risk_and_hitl_gate
    def risk_and_hitl_gate(self, state: dict[str, Any]) -> dict[str, Any]:
        triage = TriageResult.model_validate(state.get("triage", {}))
        role = triage.requester_role.value
        target_emp_id = resolve_target_employee_id(
            state.get("target_employee_id"),
            state.get("masked_request", ""),
            state.get("requester_id", "EMP-002"),
        )
        emp = self.repo.get_employee(target_emp_id)
        emp_type = emp["employment_type"] if emp else None

        raw_actions = state.get("proposed_actions", [])
        evaluated = [
            evaluate_action_risk(
                ProposedAction.model_validate(a),
                requester_role=role,
                target_employment_type=emp_type,
            )
            for a in raw_actions
        ]

        needs_hitl = any(a.requires_approval for a in evaluated)
        if not needs_hitl:
            return {
                "proposed_actions": [a.model_dump(mode="json") for a in evaluated],
                "requires_hitl": False,
                "nodes_visited": ["risk_and_hitl_gate"],
            }

        # Side-effect-free before interrupt()
        payload = {
            "thread_id": state.get("thread_id"),
            "masked_request": state.get("masked_request"),
            "proposed_actions": [a.model_dump(mode="json") for a in evaluated],
            "draft_response": state.get("draft_response"),
            "verification": state.get("verification"),
        }
        decision_data = interrupt(payload)

        decision = str(decision_data.get("decision", "reject")).lower()
        operator = str(decision_data.get("operator", "operator"))
        note = str(decision_data.get("note", ""))

        updates: dict[str, Any] = {
            "proposed_actions": [a.model_dump(mode="json") for a in evaluated],
            "requires_hitl": True,
            "hitl_decision": decision,
            "hitl_operator": operator,
            "hitl_note": note,
            "nodes_visited": ["risk_and_hitl_gate"],
        }
        if decision == "revise":
            updates["human_feedback"] = note or "Operator requested revision."
            updates["revision_count"] = int(state.get("revision_count", 0)) + 1
        elif decision == "reject":
            updates["status"] = RequestStatus.REJECTED.value
            updates["final_response"] = (
                f"{state.get('draft_response', '')}\n\n"
                f"[HITL Decision: REJECTED by {operator}. Note: {note or 'No note provided.'}]"
            ).strip()
        return updates

    # 6. action_executor
    def action_executor(self, state: dict[str, Any]) -> dict[str, Any]:
        thread_id = state.get("thread_id", "unknown")
        triage = TriageResult.model_validate(state.get("triage", {}))
        hitl_decision = state.get("hitl_decision")
        operator = state.get("hitl_operator") or "system_auto"
        raw_actions = [ProposedAction.model_validate(a) for a in state.get("proposed_actions", [])]

        executed: list[dict[str, Any]] = list(state.get("executed_actions", []))
        tool_calls: list[dict[str, Any]] = list(state.get("tool_calls", []))

        for act in raw_actions:
            if act.requires_approval and hitl_decision != "approve":
                continue
            t0 = time.perf_counter()
            res = execute_tool(
                act.tool_name,
                act.arguments,
                db_path=self.settings.db_path,
                role=triage.requester_role.value,
                domains=triage.domains,
                enforce_rbac=not act.requires_approval,
            )
            latency = round((time.perf_counter() - t0) * 1000, 2)
            success = bool(res.get("success", True))
            exec_rec = ExecutedAction(
                action_id=act.action_id,
                thread_id=thread_id,
                tool_name=act.tool_name,
                arguments=act.arguments,
                status="EXECUTED" if success else "FAILED",
                result=res,
                rollback_tool=res.get("rollback_tool"),
                rollback_args=res.get("rollback_args", {}),
                executed_by=operator if act.requires_approval else "system_auto",
            )
            self.repo.save_executed_action(exec_rec)
            executed.append(exec_rec.model_dump())
            tool_calls.append(
                ToolCallRecord(
                    tool_name=act.tool_name,
                    arguments=act.arguments,
                    success=success,
                    latency_ms=latency,
                    summary=f"Executed {act.tool_name} (action_id={act.action_id})",
                ).model_dump()
            )

        return {
            "executed_actions": executed,
            "tool_calls": tool_calls,
            "nodes_visited": ["action_executor"],
        }

    # 7. audit_and_telemetry
    def audit_and_telemetry(self, state: dict[str, Any]) -> dict[str, Any]:
        started = float(state.get("started_at_ms", time.perf_counter() * 1000))
        total_latency_ms = round(max(0.1, (time.perf_counter() * 1000) - started), 2)

        if state.get("blocked"):
            final_status = RequestStatus.BLOCKED.value
        elif state.get("hitl_decision") == "reject":
            final_status = RequestStatus.REJECTED.value
        elif state.get("needs_human_review"):
            final_status = RequestStatus.NEEDS_HUMAN_REVIEW.value
        else:
            final_status = RequestStatus.COMPLETED.value

        final_response = state.get("final_response") or state.get("draft_response", "")
        executed = state.get("executed_actions", [])
        if executed and final_status == RequestStatus.COMPLETED.value:
            summary_lines = [
                f"- `{e['tool_name']}` (action_id: `{e['action_id']}`, status: {e['status']})"
                for e in executed
            ]
            final_response = f"{final_response}\n\n**Executed Actions:**\n" + "\n".join(
                summary_lines
            )

        ver = state.get("verification", {})
        verified_cits = ver.get("verified_citations", [])
        invalid_cits = ver.get("invalid_citations", [])
        nodes_visited = list(state.get("nodes_visited", []))
        if "audit_and_telemetry" not in nodes_visited:
            nodes_visited.append("audit_and_telemetry")

        return {
            "status": final_status,
            "final_response": final_response,
            "total_latency_ms": total_latency_ms,
            "citations_verified_count": len(verified_cits),
            "citations_total_count": len(verified_cits) + len(invalid_cits),
            "nodes_visited": ["audit_and_telemetry"],
        }
