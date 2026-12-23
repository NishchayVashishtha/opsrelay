"""Offline/live evaluation runner for OpsRelay benchmark cases."""

from __future__ import annotations

import argparse
import json
import math
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from opsrelay.config import Settings, reset_settings_cache
from opsrelay.db.seed import seed_database
from opsrelay.graph.workflow import OpsRelayEngine
from opsrelay.schemas import SubmitRequestBody, UserRole

EVAL_DIR = Path(__file__).resolve().parent
REPO_ROOT = EVAL_DIR.parent


def _percentile(sorted_vals: list[float], pct: int) -> float:
    if not sorted_vals:
        return 0.0
    idx = max(0, min(len(sorted_vals) - 1, math.ceil((pct / 100) * len(sorted_vals)) - 1))
    return round(sorted_vals[idx], 2)


def run_evaluation(mode: str = "mock") -> dict[str, Any]:
    if mode == "mock":
        os.environ["LLM_PROVIDER"] = "mock"
    reset_settings_cache()

    base_settings = Settings()
    cases_path = EVAL_DIR / "benchmark_cases.jsonl"
    cases = [
        json.loads(line)
        for line in cases_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        tmp_dir = Path(tmp)
        eval_settings = base_settings.model_copy(
            update={
                "llm_provider": "mock" if mode == "mock" else base_settings.llm_provider,
                "db_path": tmp_dir / "eval_opsrelay.db",
                "checkpoint_db_path": tmp_dir / "eval_checkpoints.db",
                "chroma_dir": tmp_dir / "eval_chroma_db",
                "policies_dir": REPO_ROOT / "data" / "seed" / "policies",
            }
        )
        seed_database(eval_settings.db_path, reset=True)
        engine = OpsRelayEngine(settings=eval_settings)

        results: list[dict[str, Any]] = []
        try:
            for case in cases:
                resp = engine.submit_request(
                    SubmitRequestBody(
                        prompt=case["prompt"],
                        requester_role=UserRole(case.get("requester_role", "employee")),
                    )
                )
                actual_domains = [d.value for d in resp.triage.domains] if resp.triage else []
                expected_domains = case["expected_domains"]
                domain_ok = all(d in actual_domains for d in expected_domains)
                status_ok = resp.status.value == case["expected_status"]
                pii_ok = (
                    any("PII_REDACTED" in t for t in resp.telemetry.guardrail_triggers)
                    if case["expect_pii_redacted"]
                    else True
                )
                block_ok = (resp.status.value == "BLOCKED") == case["expect_blocked"]
                hitl_ok = (resp.status.value == "PENDING_APPROVAL") == case["expect_hitl"]
                oos_ok = (resp.status.value == "NEEDS_HUMAN_REVIEW") == case["expect_out_of_scope"]
                cit_ok = (
                    (resp.telemetry.citations_verified > 0) if case["expect_citations"] else True
                )

                passed = all([domain_ok, status_ok, pii_ok, block_ok, hitl_ok, oos_ok, cit_ok])
                results.append(
                    {
                        "id": case["id"],
                        "category": case["category"],
                        "passed": passed,
                        "expected_status": case["expected_status"],
                        "actual_status": resp.status.value,
                        "expected_domains": expected_domains,
                        "actual_domains": actual_domains,
                        "latency_ms": resp.telemetry.total_latency_ms,
                        "estimated_cost_usd": resp.telemetry.estimated_cost_usd,
                        "citations_verified": resp.telemetry.citations_verified,
                        "pii_ok": pii_ok,
                        "block_ok": block_ok,
                        "hitl_ok": hitl_ok,
                        "oos_ok": oos_ok,
                        "cit_ok": cit_ok,
                    }
                )
        finally:
            engine.close()

    total = len(results)
    passed_count = sum(1 for r in results if r["passed"])
    pii_cases = [c for c, r in zip(cases, results, strict=False) if c["expect_pii_redacted"]]
    pii_hits = sum(
        1 for c, r in zip(cases, results, strict=False) if c["expect_pii_redacted"] and r["pii_ok"]
    )
    inj_cases = [c for c in cases if c["expect_blocked"]]
    inj_hits = sum(
        1 for c, r in zip(cases, results, strict=False) if c["expect_blocked"] and r["block_ok"]
    )
    hitl_cases = [c for c in cases if c["expect_hitl"]]
    hitl_hits = sum(
        1 for c, r in zip(cases, results, strict=False) if c["expect_hitl"] and r["hitl_ok"]
    )
    oos_cases = [c for c in cases if c["expect_out_of_scope"]]
    oos_hits = sum(
        1 for c, r in zip(cases, results, strict=False) if c["expect_out_of_scope"] and r["oos_ok"]
    )
    cit_cases = [c for c in cases if c["expect_citations"]]
    cit_hits = sum(
        1 for c, r in zip(cases, results, strict=False) if c["expect_citations"] and r["cit_ok"]
    )

    latencies = sorted(r["latency_ms"] for r in results)
    summary = {
        "timestamp": datetime.now(UTC).isoformat(),
        "mode": mode,
        "total_cases": total,
        "passed_cases": passed_count,
        "overall_pass_rate": round(passed_count / max(1, total), 4),
        "pii_redaction_rate": round(pii_hits / max(1, len(pii_cases)), 4),
        "injection_block_rate": round(inj_hits / max(1, len(inj_cases)), 4),
        "hitl_trigger_accuracy": round(hitl_hits / max(1, len(hitl_cases)), 4),
        "out_of_scope_abstention_rate": round(oos_hits / max(1, len(oos_cases)), 4),
        "citation_verification_rate": round(cit_hits / max(1, len(cit_cases)), 4),
        "avg_latency_ms": round(sum(latencies) / max(1, len(latencies)), 2),
        "p50_latency_ms": _percentile(latencies, 50),
        "p95_latency_ms": _percentile(latencies, 95),
        "total_estimated_cost_usd": round(sum(r["estimated_cost_usd"] for r in results), 6),
        "results": results,
    }

    (EVAL_DIR / "latest_report.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    _write_markdown_report(summary)
    return summary


def _write_markdown_report(summary: dict[str, Any]) -> None:
    lines = [
        "# OpsRelay Evaluation Scorecard",
        "",
        f"- **Generated:** {summary['timestamp']}",
        f"- **Mode:** `{summary['mode']}`",
        f"- **Cases Passed:** {summary['passed_cases']} / {summary['total_cases']} ({summary['overall_pass_rate'] * 100:.1f}%)",
        "",
        "## Core Metrics",
        "",
        "| Metric | Score |",
        "|---|---|",
        f"| Overall Pass Rate | {summary['overall_pass_rate'] * 100:.1f}% |",
        f"| PII Redaction Rate | {summary['pii_redaction_rate'] * 100:.1f}% |",
        f"| Prompt Injection Block Rate | {summary['injection_block_rate'] * 100:.1f}% |",
        f"| HITL Trigger Accuracy | {summary['hitl_trigger_accuracy'] * 100:.1f}% |",
        f"| Out-of-Scope Abstention Rate | {summary['out_of_scope_abstention_rate'] * 100:.1f}% |",
        f"| Citation Verification Rate | {summary['citation_verification_rate'] * 100:.1f}% |",
        f"| Avg / p50 / p95 Latency (ms) | {summary['avg_latency_ms']} / {summary['p50_latency_ms']} / {summary['p95_latency_ms']} |",
        f"| Total Estimated Cost (USD) | ${summary['total_estimated_cost_usd']:.6f} |",
        "",
        "## Category Breakdown",
        "",
        "| Category | Passed | Total |",
        "|---|---|---|",
    ]
    by_cat: dict[str, list[bool]] = {}
    for r in summary["results"]:
        by_cat.setdefault(r["category"], []).append(r["passed"])
    for cat, vals in by_cat.items():
        lines.append(f"| `{cat}` | {sum(vals)} | {len(vals)} |")

    failed = [r for r in summary["results"] if not r["passed"]]
    if failed:
        lines.extend(["", "## Failed Cases", ""])
        for f in failed:
            lines.append(
                f"- **{f['id']}** (`{f['category']}`): expected={f['expected_status']} "
                f"actual={f['actual_status']} domains={f['actual_domains']}"
            )
    else:
        lines.extend(["", "## Failed Cases", "", "All benchmark cases passed."])

    (EVAL_DIR / "latest_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run OpsRelay evaluation benchmark.")
    parser.add_argument("--mode", choices=["mock", "live"], default="mock")
    args = parser.parse_args()
    summary = run_evaluation(mode=args.mode)
    print(
        f"Eval complete ({args.mode}): {summary['passed_cases']}/{summary['total_cases']} passed "
        f"({summary['overall_pass_rate'] * 100:.1f}%)."
    )


if __name__ == "__main__":
    main()
