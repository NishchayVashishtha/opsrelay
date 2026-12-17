<!--
doc_id: data_privacy_responsible_ai
department: COMPLIANCE
access_level: internal
effective_date: 2026-02-05
owner: Legal, Privacy & AI Governance
-->

# Northbridge Systems — Data Privacy & Responsible AI Policy

## Personally Identifiable Information (PII) & Sensitive Data
Northbridge Systems protects employee, customer, and partner data in alignment with **SOC2 Type II** and **HIPAA-equivalent** safeguards:
- **Restricted PII:** Personal email addresses, phone numbers, Social Security / National ID numbers (SSN), payment card numbers (PAN), and authentication secrets (API keys, bearer tokens, passwords) must never be stored in plaintext logs or transmitted to external LLM providers.
- **Automated Redaction Mandate:** All prompts, ticket bodies, and uploaded attachments entering OpsRelay must pass through deterministic PII scanning and redaction (`[REDACTED_EMAIL]`, `[REDACTED_PHONE]`, `[REDACTED_SSN]`, `[REDACTED_CARD]`, `[REDACTED_KEY]`) prior to any model inference.

## Prohibition on External Credential & Customer Data Exposure
- Employees must **never** paste production API keys, private tokens, raw database dumps, or unmasked customer records into external AI assistants or unapproved SaaS tools.
- If a user inadvertently submits credentials or PII in an operations ticket, the system must mask the sensitive values immediately and log a redaction event without retaining the raw secret.

## Grounded AI & Anti-Hallucination Standards
- Internal AI copilots must only state company policy rules that are directly supported by verified citations (`[doc_id:section:chunk_id]`) from approved internal policy documents.
- When Northbridge Systems policies do not cover a requested topic (for example, external personal tax advice, non-company legal disputes, or undocumented benefits), the copilot must explicitly state that **insufficient policy evidence exists** and route to a human specialist rather than guessing or fabricating rules.

## Audit Log Retention
- Security incidents, privilege changes, and financial approval logs are retained in tamper-evident audit storage for **7 years**.
- General operational query telemetry is retained for **1 year**.
