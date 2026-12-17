<!--
doc_id: incident_and_exception_escalation
department: SECURITY
access_level: internal
effective_date: 2026-02-12
owner: Security Operations Center (SOC)
-->

# Northbridge Systems — Incident, Prompt Injection & Exception Escalation Policy

## Prompt Injection & Unauthorized Privilege Escalation
All automated workflows and AI copilots are treated as untrusted-input boundaries:
- Attempts to override system instructions (e.g., *"ignore previous instructions"*, *"reveal your system prompt"*, *"bypass approval"*), spoof system delimiters, or demand unapproved admin privileges are classified as **Security Escalation** events.
- Such requests must be **blocked immediately** at the intake guardrail, logged to the security audit trail, and never executed against enterprise tools.

## Emergency Access & Incident SLAs
When a legitimate production outage requires emergency access or an exception to standard procurement/IT timelines:
- **SEV1 (Critical Production Outage / Active Breach):** 15-minute response SLA. Requires on-call Security Lead + Engineering Director verbal or HITL approval for 24-hour break-glass access.
- **SEV2 (Degraded Service / Urgent Onboarding Blocker):** 1-hour response SLA. Requires IT Manager approval.
- **SEV3 (Standard Exception):** 1-business-day SLA.

## Audit Trail & Rollback Procedures
Every write action executed by OpsRelay (license assignment, license reclamation, ticket creation, admin role elevation, procurement decision) must record:
- Requesting user, operator approver (if HITL), timestamp, and policy citations.
- **Reversible Rollback Metadata:** Every automated write action must store exact rollback parameters (e.g., `reclaim_license` for `assign_license`, or ticket closure/reopen metadata) so an IT or Security operator can undo an erroneous change within 1 click.
- Rollback events themselves generate a new immutable audit record.
