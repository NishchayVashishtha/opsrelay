"""Hybrid ChromaDB (cosine) + BM25 retriever merged via Reciprocal Rank Fusion (RRF)."""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import Any

import chromadb
from chromadb.api.types import Documents, EmbeddingFunction, Embeddings
from rank_bm25 import BM25Okapi

from opsrelay.config import get_settings
from opsrelay.llm import BaseEmbedder, get_embedder
from opsrelay.rag.chunker import PolicyChunk, chunk_all_policies
from opsrelay.schemas import RetrievedChunk

COLLECTION_NAME = "opsrelay_policies"


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9_]+", text.lower())


class _ChromaEmbeddingFunction(EmbeddingFunction[Documents]):
    """Adapter from OpsRelay BaseEmbedder to ChromaDB's EmbeddingFunction protocol."""

    def __init__(self, embedder: BaseEmbedder) -> None:
        self._embedder = embedder

    @staticmethod
    def name() -> str:
        return "opsrelay_embedder"

    def __call__(self, input: Documents) -> Embeddings:
        return self._embedder.embed_documents(list(input))


class HybridRetriever:
    """Persistent ChromaDB + in-memory BM25 retriever with RRF fusion and metadata filtering."""

    def __init__(
        self,
        chroma_dir: Path | str,
        policies_dir: Path | str,
        embedder: BaseEmbedder | None = None,
    ) -> None:
        self.chroma_dir = Path(chroma_dir)
        self.policies_dir = Path(policies_dir)
        self.embedder = embedder or get_embedder()
        self.chroma_dir.mkdir(parents=True, exist_ok=True)
        self._client = chromadb.PersistentClient(path=str(self.chroma_dir))
        self._ef = _ChromaEmbeddingFunction(self.embedder)
        self._collection = self._client.get_or_create_collection(
            name=COLLECTION_NAME,
            embedding_function=self._ef,
            metadata={"hnsw:space": "cosine"},
        )
        self._chunks: list[PolicyChunk] = []
        self._bm25: BM25Okapi | None = None

    def indexed_count(self) -> int:
        return int(self._collection.count())

    def index_policies(self, force: bool = False) -> int:
        """Chunk and upsert all policy documents into ChromaDB and rebuild BM25."""
        chunks = chunk_all_policies(self.policies_dir)
        if not chunks:
            return 0

        if force and self._collection.count() > 0:
            self._client.delete_collection(COLLECTION_NAME)
            self._collection = self._client.get_or_create_collection(
                name=COLLECTION_NAME,
                embedding_function=self._ef,
                metadata={"hnsw:space": "cosine"},
            )

        ids = [f"{c.doc_id}:{c.chunk_id}" for c in chunks]
        docs = [c.content for c in chunks]
        metadatas: list[dict[str, Any]] = [
            {
                "doc_id": c.doc_id,
                "department": c.department,
                "section": c.section,
                "access_level": c.access_level,
                "chunk_id": c.chunk_id,
                "citation_tag": c.citation_tag,
            }
            for c in chunks
        ]
        self._collection.upsert(ids=ids, documents=docs, metadatas=metadatas)
        self._build_bm25(chunks)
        return len(chunks)

    def ensure_indexed(self) -> None:
        """Ensure both ChromaDB and BM25 index are populated."""
        if self._collection.count() == 0:
            self.index_policies(force=False)
            return
        if self._bm25 is None:
            chunks = chunk_all_policies(self.policies_dir)
            if chunks:
                self._build_bm25(chunks)
            else:
                data = self._collection.get(include=["documents", "metadatas"])
                loaded: list[PolicyChunk] = []
                for doc, meta in zip(
                    data.get("documents") or [],
                    data.get("metadatas") or [],
                    strict=False,
                ):
                    loaded.append(
                        PolicyChunk(
                            chunk_id=str(meta["chunk_id"]),
                            doc_id=str(meta["doc_id"]),
                            department=str(meta["department"]),
                            section=str(meta["section"]),
                            access_level=str(meta["access_level"]),
                            content=str(doc),
                            citation_tag=str(meta["citation_tag"]),
                        )
                    )
                self._build_bm25(loaded)

    def _build_bm25(self, chunks: list[PolicyChunk]) -> None:
        self._chunks = chunks
        tokenized = [
            _tokenize(f"{c.doc_id} {c.department} {c.section} {c.content}") for c in chunks
        ]
        self._bm25 = BM25Okapi(tokenized)

    def search(
        self,
        query: str,
        top_k: int = 5,
        departments: list[str] | None = None,
        access_level: str = "internal",
    ) -> list[RetrievedChunk]:
        """Run hybrid vector + BM25 search and merge via Reciprocal Rank Fusion (RRF)."""
        self.ensure_indexed()
        if not self._chunks or self._bm25 is None:
            return []

        dept_filter = {d.upper() for d in departments} if departments else None
        # Always include COMPLIANCE and SECURITY when filtering by department so cross-cutting
        # rules (PII, injection, escalation) remain discoverable.
        effective_depts = (dept_filter | {"COMPLIANCE", "SECURITY"}) if dept_filter else None

        # 1. Chroma vector search
        where_filter: dict[str, Any] | None = None
        if effective_depts:
            where_filter = {
                "$and": [
                    {"access_level": {"$eq": access_level}},
                    {"department": {"$in": sorted(effective_depts)}},
                ]
            }
        else:
            where_filter = {"access_level": {"$eq": access_level}}

        n_results = min(max(top_k * 3, 10), max(1, self._collection.count()))
        query_emb = self.embedder.embed_query(query)
        vec_res = self._collection.query(
            query_embeddings=[query_emb],
            n_results=n_results,
            where=where_filter,
            include=["documents", "metadatas", "distances"],
        )

        vec_ranks: dict[str, int] = {}
        vec_scores: dict[str, float] = {}
        chunk_by_key: dict[str, PolicyChunk] = {f"{c.doc_id}:{c.chunk_id}": c for c in self._chunks}

        res_ids = (vec_res.get("ids") or [[]])[0]
        res_dists = (vec_res.get("distances") or [[]])[0]
        for rank, (key, dist) in enumerate(zip(res_ids, res_dists, strict=False), start=1):
            vec_ranks[key] = rank
            vec_scores[key] = round(max(0.0, 1.0 - float(dist)), 4)

        # 2. BM25 lexical search over matching metadata
        q_tokens = _tokenize(query)
        raw_bm25 = self._bm25.get_scores(q_tokens) if q_tokens else [0.0] * len(self._chunks)
        bm25_candidates: list[tuple[str, float]] = []
        for c, score in zip(self._chunks, raw_bm25, strict=False):
            if c.access_level != access_level:
                continue
            if effective_depts and c.department not in effective_depts:
                continue
            if float(score) > 0.0:
                bm25_candidates.append((f"{c.doc_id}:{c.chunk_id}", float(score)))

        bm25_candidates.sort(key=lambda x: x[1], reverse=True)
        bm25_ranks: dict[str, int] = {}
        bm25_scores: dict[str, float] = {}
        for rank, (key, score) in enumerate(bm25_candidates[: top_k * 3], start=1):
            bm25_ranks[key] = rank
            bm25_scores[key] = round(score, 4)

        # 3. Reciprocal Rank Fusion (k = 60)
        rrf_k = 60
        candidate_keys = set(vec_ranks.keys()) | set(bm25_ranks.keys())
        scored: list[tuple[str, float]] = []
        for key in candidate_keys:
            rrf = 0.0
            if key in vec_ranks:
                rrf += 1.0 / (rrf_k + vec_ranks[key])
            if key in bm25_ranks:
                rrf += 1.0 / (rrf_k + bm25_ranks[key])
            scored.append((key, rrf))

        scored.sort(key=lambda x: x[1], reverse=True)
        results: list[RetrievedChunk] = []
        for key, rrf in scored[:top_k]:
            chunk = chunk_by_key.get(key)
            if not chunk:
                continue
            results.append(
                RetrievedChunk(
                    chunk_id=chunk.chunk_id,
                    doc_id=chunk.doc_id,
                    department=chunk.department,
                    section=chunk.section,
                    access_level=chunk.access_level,
                    content=chunk.content,
                    vector_score=vec_scores.get(key, 0.0),
                    bm25_score=bm25_scores.get(key, 0.0),
                    rrf_score=round(rrf, 6),
                    citation_tag=chunk.citation_tag,
                )
            )
        return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Index Northbridge Systems policy documents.")
    parser.add_argument("--index", action="store_true", help="Index policies into ChromaDB.")
    parser.add_argument("--force", action="store_true", help="Rebuild ChromaDB collection.")
    args = parser.parse_args()
    settings = get_settings()
    retriever = HybridRetriever(settings.chroma_dir, settings.policies_dir)
    if args.index or args.force:
        count = retriever.index_policies(force=args.force)
        print(f"Indexed {count} policy chunks into {settings.chroma_dir}")
    else:
        retriever.ensure_indexed()
        print(f"ChromaDB collection has {retriever.indexed_count()} indexed chunks.")


if __name__ == "__main__":
    main()
