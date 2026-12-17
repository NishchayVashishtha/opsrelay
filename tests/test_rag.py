"""Unit tests for section-aware chunking, hybrid Chroma+BM25 RRF, and citation verifier."""

from __future__ import annotations

from pathlib import Path

from opsrelay.llm import DeterministicMockEmbedder
from opsrelay.rag.chunker import chunk_all_policies
from opsrelay.rag.retriever import HybridRetriever
from opsrelay.rag.verifier import verify_response


def test_chunker_preserves_metadata_and_tags() -> None:
    chunks = chunk_all_policies(Path("data/seed/policies"))
    assert len(chunks) >= 12
    doc_ids = {c.doc_id for c in chunks}
    assert "hr_onboarding_sop" in doc_ids
    assert "saas_license_governance" in doc_ids
    for c in chunks:
        assert c.citation_tag.startswith(f"[{c.doc_id}:")
        assert c.access_level == "internal"


def test_hybrid_retriever_and_verifier(tmp_path: Path) -> None:
    retriever = HybridRetriever(
        chroma_dir=tmp_path / "chroma",
        policies_dir=Path("data/seed/policies"),
        embedder=DeterministicMockEmbedder(),
    )
    count = retriever.index_policies(force=True)
    assert count >= 12

    chunks = retriever.search(
        "What is the inactive license reclaim threshold and M365 E5 eligibility?",
        top_k=5,
        departments=["IT"],
    )
    assert len(chunks) > 0
    assert any(c.doc_id == "saas_license_governance" for c in chunks)

    valid_tag = chunks[0].citation_tag
    good_ver = verify_response(
        "M365 E5 eligibility and inactive license reclaim rules",
        f"Per policy {valid_tag}, inactive seats over 30 days are reclaimed.",
        chunks,
    )
    assert good_ver.passed is True
    assert len(good_ver.verified_citations) == 1

    bad_ver = verify_response(
        "M365 E5 eligibility",
        "Per [fake_doc:fake_sec:c99], anything is allowed.",
        chunks,
    )
    assert bad_ver.passed is False
    assert "[fake_doc:fake_sec:c99]" in bad_ver.invalid_citations

    oos_query = "What is the 2026 IRS federal tax deduction limit for residential solar panels?"
    oos_chunks = retriever.search(oos_query, top_k=5)
    oos_ver = verify_response(
        oos_query,
        "No policy evidence.",
        oos_chunks,
    )
    assert oos_ver.out_of_scope is True
    assert oos_ver.passed is False
