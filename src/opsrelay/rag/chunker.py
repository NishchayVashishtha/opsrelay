"""Section-aware Markdown chunker preserving document hierarchy and metadata."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

_META_COMMENT_RE = re.compile(r"<!--\s*(.*?)\s*-->", re.DOTALL)
_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+)$", re.MULTILINE)


@dataclass
class PolicyChunk:
    chunk_id: str
    doc_id: str
    department: str
    section: str
    access_level: str
    content: str
    citation_tag: str


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:64] or "overview"


def _parse_metadata(raw_text: str, file_path: Path) -> tuple[dict[str, str], str]:
    meta = {
        "doc_id": file_path.stem,
        "department": "GENERAL",
        "access_level": "internal",
    }
    m = _META_COMMENT_RE.search(raw_text)
    body = raw_text
    if m:
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip().lower()] = v.strip()
        body = raw_text[m.end() :].strip()
    return meta, body


def _split_long_section(text: str, max_chars: int = 850, overlap: int = 100) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(len(text), start + max_chars)
        if end < len(text):
            nl = text.rfind("\n", start + max_chars // 2, end)
            if nl > start:
                end = nl
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return chunks


def chunk_policy_file(file_path: Path) -> list[PolicyChunk]:
    """Chunk a single Markdown policy file into section-aware PolicyChunks."""
    raw = file_path.read_text(encoding="utf-8")
    meta, body = _parse_metadata(raw, file_path)
    doc_id = meta["doc_id"]
    department = meta["department"].upper()
    access_level = meta.get("access_level", "internal").lower()

    headings = list(_HEADING_RE.finditer(body))
    sections: list[tuple[str, str]] = []
    if not headings:
        sections.append(("overview", body.strip()))
    else:
        for idx, match in enumerate(headings):
            level = len(match.group(1))
            title = match.group(2).strip()
            start = match.end()
            end = headings[idx + 1].start() if idx + 1 < len(headings) else len(body)
            section_text = body[start:end].strip()
            if level == 1 and not section_text:
                continue
            if section_text:
                sections.append((_slugify(title), f"{title}\n{section_text}"))

    chunks: list[PolicyChunk] = []
    counter = 1
    for sec_slug, sec_text in sections:
        for piece in _split_long_section(sec_text):
            cid = f"c{counter:02d}"
            counter += 1
            chunks.append(
                PolicyChunk(
                    chunk_id=cid,
                    doc_id=doc_id,
                    department=department,
                    section=sec_slug,
                    access_level=access_level,
                    content=piece,
                    citation_tag=f"[{doc_id}:{sec_slug}:{cid}]",
                )
            )
    return chunks


def chunk_all_policies(policies_dir: Path | str) -> list[PolicyChunk]:
    """Chunk all Markdown policy documents in policies_dir."""
    pdir = Path(policies_dir)
    if not pdir.exists():
        return []
    all_chunks: list[PolicyChunk] = []
    for md_file in sorted(pdir.glob("*.md")):
        all_chunks.extend(chunk_policy_file(md_file))
    return all_chunks
