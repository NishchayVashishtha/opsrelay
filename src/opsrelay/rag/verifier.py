"""Deterministic citation existence verification and out-of-scope groundedness check."""

from __future__ import annotations

import re

from opsrelay.schemas import Citation, RetrievedChunk, VerificationResult

_CITATION_RE = re.compile(r"\[([a-zA-Z0-9_-]+:[a-zA-Z0-9_.-]+:[a-zA-Z0-9_-]+)\]")
_STOPWORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "can",
    "do",
    "does",
    "for",
    "from",
    "how",
    "i",
    "if",
    "in",
    "is",
    "it",
    "me",
    "my",
    "of",
    "on",
    "or",
    "our",
    "should",
    "that",
    "the",
    "their",
    "this",
    "to",
    "us",
    "we",
    "what",
    "when",
    "where",
    "which",
    "who",
    "will",
    "with",
    "would",
    "you",
    "your",
    "northbridge",
    "systems",
    "policy",
    "company",
}


def _content_tokens(text: str) -> set[str]:
    return {
        t
        for t in re.findall(r"[a-z0-9_]{3,}", text.lower())
        if t not in _STOPWORDS and not t.startswith("redacted_")
    }


def verify_response(
    query: str,
    response_text: str,
    retrieved_chunks: list[RetrievedChunk],
) -> VerificationResult:
    """Verify every [doc_id:section:chunk_id] citation and check query-to-policy groundedness."""
    chunk_map: dict[str, RetrievedChunk] = {c.citation_tag: c for c in retrieved_chunks}

    found_tags = [f"[{m}]" for m in _CITATION_RE.findall(response_text)]
    unique_tags = list(dict.fromkeys(found_tags))

    verified: list[Citation] = []
    invalid: list[str] = []
    for tag in unique_tags:
        if tag in chunk_map:
            c = chunk_map[tag]
            verified.append(
                Citation(
                    tag=tag,
                    doc_id=c.doc_id,
                    section=c.section,
                    chunk_id=c.chunk_id,
                    verified=True,
                    excerpt=c.content[:220],
                )
            )
        else:
            invalid.append(tag)

    # Check whether retrieved chunks actually cover the query topic
    q_tokens = _content_tokens(query)
    ctx_tokens: set[str] = set()
    for c in retrieved_chunks:
        ctx_tokens |= _content_tokens(f"{c.doc_id} {c.section} {c.content}")

    overlap_ratio = len(q_tokens & ctx_tokens) / max(1, len(q_tokens)) if q_tokens else 1.0
    max_bm25 = max((c.bm25_score for c in retrieved_chunks), default=0.0)
    out_of_scope = (
        (not retrieved_chunks)
        or (overlap_ratio < 0.15)
        or (max_bm25 < 1.2 and overlap_ratio < 0.25)
    )

    issues: list[str] = []
    if invalid:
        issues.append(f"Unverified/fabricated citations detected: {', '.join(invalid)}")
    if out_of_scope:
        issues.append("Insufficient policy evidence in retrieved context for this query.")

    passed = (len(invalid) == 0) and (not out_of_scope)
    if out_of_scope:
        groundedness = round(min(0.4, overlap_ratio), 2)
    elif invalid:
        groundedness = round(len(verified) / max(1, len(unique_tags)), 2)
    else:
        groundedness = 1.0 if verified else round(min(0.95, 0.5 + 0.5 * overlap_ratio), 2)

    feedback = ""
    if not passed:
        valid_tags_list = ", ".join(c.citation_tag for c in retrieved_chunks[:5]) or "none"
        feedback = (
            "Revision required: "
            + "; ".join(issues)
            + f" Valid retrieved citations available: {valid_tags_list}."
        )

    return VerificationResult(
        passed=passed,
        verified_citations=verified,
        invalid_citations=invalid,
        groundedness_score=groundedness,
        out_of_scope=out_of_scope,
        issues=issues,
        feedback=feedback,
    )
