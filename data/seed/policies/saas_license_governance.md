<!--
doc_id: saas_license_governance
department: IT
access_level: internal
effective_date: 2026-02-10
owner: IT Asset Management & FinOps
-->

# Northbridge Systems — SaaS License Governance & Cost Optimization Policy

## Approved SaaS License Catalog & Monthly Pricing
Enterprise IT maintains a centralized catalog of approved SaaS licenses billed to department cost centers:
- **M365 E3 (`M365_E3`) — $36/month:** Standard productivity suite for all FTEs and approved Contractors.
- **M365 E5 (`M365_E5`) — $57/month:** Advanced security, compliance, and analytics suite. **FTE only.** Requires Director approval or Security/Data/Engineering Lead sign-off due to cost (> $50/month) and elevated compliance scope.
- **GitHub Enterprise (`GITHUB_ENT`) — $21/month:** Source control and CI/CD for Engineering and Data teams.
- **Power BI Pro (`POWERBI_PRO`) — $10/month:** Business intelligence reporting for Finance, Sales, and Data teams.
- **Figma Organization (`FIGMA_ORG`) — $45/month:** Collaborative design and prototyping for Product, Design, and Frontend Engineering.
- **Copilot Seat (`COPILOT_SEAT`) — $30/month:** AI coding/productivity assistant. Requires Manager approval and an active base M365 or GitHub Enterprise license.

## M365 E3 vs. M365 E5 Eligibility
To prevent over-licensing:
- Default new-hire provisioning is **M365 E3** ($36/month).
- **M365 E5** ($57/month) is approved only when the employee's role requires advanced eDiscovery, Defender Threat Analytics, or Power BI embedded governance, and the employee is a verified **FTE**.
- Contractors requesting M365 E5 must be denied or downgraded to M365 E3.

## Inactive License Reclamation (30-Day Rule)
To eliminate SaaS waste:
- Any paid license with **zero recorded activity for more than 30 days** (`days_inactive > 30`) is classified as **stale / reclaimable**.
- **Reclaim-Before-Buy Mandate:** Before purchasing or provisioning a new paid seat, IT Governance must query the active catalog for stale/reclaimable seats in the same product. If a stale seat (> 30 days inactive) exists, IT should propose reclaiming that idle seat rather than increasing net spend.
- Seat owners receive a 5-day grace notification before automated reclamation, except for departed employees whose seats are reclaimed immediately on termination.

## License Approval Thresholds & Cost Centers
- **<= $50/month per seat** (e.g., Power BI Pro $10, GitHub Enterprise $21, Copilot Seat $30, M365 E3 $36, Figma $45): **MEDIUM risk** — requires Manager or IT Operator approval before write execution.
- **> $50/month per seat** (e.g., M365 E5 $57): **HIGH risk** — requires Director/HITL approval and budget verification.
- All license costs are charged monthly to the employee's assigned department cost center.
