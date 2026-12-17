<!--
doc_id: it_zero_trust_access_policy
department: IT
access_level: internal
effective_date: 2026-02-01
owner: Enterprise IT & Identity Governance
-->

# Northbridge Systems — IT Zero Trust Access & RBAC Policy

## Least-Privilege & Role-Based Access Control (RBAC)
All access to Northbridge Systems applications, cloud infrastructure, and internal data repositories is governed by Zero Trust principles:
- **Default Deny:** Users receive only the minimum permissions required for their job function. Standing privileged access is prohibited.
- **Mandatory MFA:** Phishing-resistant MFA (FIDO2 hardware key or enterprise authenticator app) is mandatory for all FTEs, Contractors, and service operators before accessing any internal system.
- **Annual & Role-Change Reviews:** Permissions are automatically re-evaluated when an employee transfers departments or changes employment status.

## Privileged & Admin Access Governance
Requests for elevated privileges—including **Global Admin**, **Production Database Admin**, **Cloud Root/Owner**, or **SaaS Tenant Admin**—are classified as **HIGH risk**:
- Admin access **cannot** be self-approved or granted automatically by an automated copilot.
- Every admin role assignment requires explicit **Human-in-the-Loop (HITL) approval** from the IT Director or VP of Security, plus a documented business justification and ticket reference.
- Production admin sessions must use time-bound **break-glass** elevation (24 hours for standard incidents, maximum 72 hours for planned maintenance) with automatic revocation and full command logging.

## Contractor vs. FTE Access Boundaries
Northbridge Systems enforces strict separation between Full-Time Employees (FTEs) and Contractors:
- **FTE-Only Resources:** M365 E5 licenses, Finance production ERP/database access, HRIS employee compensation records, and infrastructure Admin roles are restricted strictly to verified FTEs.
- **Contractor Access:** Contractors may receive M365 E3, scoped project repositories, and non-production staging environments only for the duration of their Statement of Work (SOW).
- Any request by or for a contractor to obtain FTE-only licenses (such as M365 E5) or Finance/Admin access must be flagged as a policy violation and escalated for human review.

## Device & Session Security
- Corporate endpoints must maintain full-disk encryption, endpoint detection (EDR), and OS patch compliance within 14 days of release.
- Session tokens expire after 12 hours of inactivity for standard apps and 4 hours for privileged consoles.
