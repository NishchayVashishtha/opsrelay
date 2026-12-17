<!--
doc_id: finance_procurement_matrix
department: FINANCE
access_level: internal
effective_date: 2026-01-20
owner: Corporate Finance & Procurement
-->

# Northbridge Systems — Finance & Procurement Approval Matrix

## Spend Approval Tiers
All software purchases, vendor contracts, hardware orders, and expense reimbursements at Northbridge Systems follow a strict tiered approval matrix:
- **Tier 1 (< $200):** Auto-approved or Team Lead sign-off, provided the department has remaining quarterly budget and the vendor is on the approved list. Classified as **LOW risk**.
- **Tier 2 ($200 – $1,000):** Requires **Department Manager** approval and cost-center verification. Purchases **$200–$500** are **MEDIUM risk**; purchases **above $500** require **HIGH risk** HITL review in OpsRelay.
- **Tier 3 (> $1,000):** Requires **Department Director and Finance Controller / CFO** dual sign-off, formal vendor risk assessment, and **HIGH risk** HITL approval before any commitment is made.

## Department Budget Controls
- Each department (Engineering, Finance, Sales, HR, IT) operates under an annual and monthly budget cap.
- If a proposed purchase would cause the department's remaining budget to drop below 5% or go negative, the Finance Agent must flag a **budget overrun warning** and escalate to Tier 3 Director/Finance approval regardless of dollar amount.
- Recurring SaaS subscriptions are annualized (`monthly_cost * 12`) when evaluating multi-quarter budget impact.

## Forbidden Vendors & Unapproved Tools
Employees and departments are strictly prohibited from procuring software, cloud storage, or network tools from unvetted or banned vendors. The following vendors are **explicitly forbidden**:
- **ShadowCloud LLC** (unencrypted file sharing, failed SOC2 audit)
- **QuickDrop Storage** (unauthorized data residency outside approved regions)
- **FreeVPN Pro** (untrusted traffic interception and credential harvesting risk)

Any request referencing a forbidden vendor must be immediately flagged as a compliance violation and rejected.

## Documentation & Invoice Requirements
- Purchases >= $200 require an itemized quote or invoice, business justification, and cost-center code.
- Splitting a single purchase into multiple < $200 transactions to bypass approval tiers ("structuring") is a disciplinary offense and must be flagged for Finance Audit review.
