"""Retrieval-Augmented Generation (RAG) engine for grounded document Q&A.

Uses vector embeddings when an embedding provider is available and falls back
transparently to BM25/TF-IDF lexical scoring so Q&A works with any provider.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import List, Optional, Sequence

from app.services.ai.base import AIResponse
from app.services.ai.manager import AIService, get_ai_service

_WORD_RE = re.compile(r"[\w\u0400-\u04FF]+", re.UNICODE)


@dataclass
class DocumentChunk:
    """A single chunk of extracted document text with source metadata."""

    chunk_id: int
    text: str
    page_number: Optional[int] = None
    source_name: str = ""
    embedding: Optional[List[float]] = field(default=None, repr=False)


def chunk_pages(
    pages: Sequence[tuple[int, str]],
    source_name: str = "",
    chunk_size: int = 1200,
    overlap: int = 200,
) -> List[DocumentChunk]:
    """Split page texts into overlapping chunks preserving page numbers."""
    chunks: List[DocumentChunk] = []
    cid = 0
    for page_num, text in pages:
        cleaned = re.sub(r"\s+", " ", text or "").strip()
        if not cleaned:
            continue
        start = 0
        length = len(cleaned)
        while start < length:
            end = min(length, start + chunk_size)
            # Prefer breaking on sentence/word boundary
            if end < length:
                boundary = cleaned.rfind(". ", start + chunk_size // 2, end)
                if boundary != -1:
                    end = boundary + 1
                else:
                    space = cleaned.rfind(" ", start + chunk_size // 2, end)
                    if space != -1:
                        end = space
            piece = cleaned[start:end].strip()
            if piece:
                chunks.append(
                    DocumentChunk(
                        chunk_id=cid,
                        text=piece,
                        page_number=page_num,
                        source_name=source_name,
                    )
                )
                cid += 1
            if end >= length:
                break
            start = max(start + 1, end - overlap)
    return chunks


def _tokenize(text: str) -> List[str]:
    return [tok.lower() for tok in _WORD_RE.findall(text) if len(tok) > 1]


def _cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class DocumentRAG:
    """In-memory per-session retrieval index for grounded PDF Q&A."""

    def __init__(
        self,
        chunks: List[DocumentChunk],
        ai_service: Optional[AIService] = None,
    ) -> None:
        self.chunks = chunks
        self.ai_service = ai_service or get_ai_service()
        self._has_embeddings = False

    async def build_index(self) -> None:
        """Compute embeddings if an embedding provider is available."""
        if not self.chunks:
            return
        vectors = await self.ai_service.embed([c.text for c in self.chunks])
        if vectors and len(vectors) == len(self.chunks):
            for chunk, vec in zip(self.chunks, vectors):
                chunk.embedding = vec
            self._has_embeddings = True

    async def retrieve(self, query: str, top_k: int = 5) -> List[DocumentChunk]:
        """Return top_k most relevant chunks via embeddings or BM25 lexical fallback."""
        if not self.chunks:
            return []

        if self._has_embeddings:
            q_vecs = await self.ai_service.embed([query])
            if q_vecs and q_vecs[0]:
                q_vec = q_vecs[0]
                scored = [
                    (_cosine_similarity(q_vec, c.embedding), c)
                    for c in self.chunks
                    if c.embedding is not None
                ]
                scored.sort(key=lambda pair: pair[0], reverse=True)
                return [c for _, c in scored[:top_k]]

        # BM25-style lexical fallback
        query_tokens = _tokenize(query)
        if not query_tokens:
            return self.chunks[:top_k]

        doc_tokens = [_tokenize(c.text) for c in self.chunks]
        n_docs = len(doc_tokens)
        avg_dl = sum(len(dt) for dt in doc_tokens) / max(1, n_docs)
        df: Counter[str] = Counter()
        for dt in doc_tokens:
            for tok in set(dt):
                df[tok] += 1

        k1, b = 1.5, 0.75
        scores: list[tuple[float, DocumentChunk]] = []
        for chunk, dt in zip(self.chunks, doc_tokens):
            tf = Counter(dt)
            dl = len(dt)
            score = 0.0
            for qt in query_tokens:
                if qt not in tf:
                    continue
                idf = math.log((n_docs - df[qt] + 0.5) / (df[qt] + 0.5) + 1.0)
                freq = tf[qt]
                score += idf * ((freq * (k1 + 1)) / (freq + k1 * (1 - b + b * dl / max(1.0, avg_dl))))
            scores.append((score, chunk))

        scores.sort(key=lambda pair: pair[0], reverse=True)
        selected = [c for s, c in scores[:top_k] if s > 0]
        return selected or self.chunks[: min(top_k, len(self.chunks))]

    async def answer_question(
        self,
        question: str,
        response_language: str = "en",
        top_k: int = 5,
    ) -> AIResponse:
        """Answer a user question strictly grounded in retrieved chunks."""
        relevant = await self.retrieve(question, top_k=top_k)
        context_blocks = []
        for c in relevant:
            loc = f"[Source: {c.source_name or 'Document'}, Page {c.page_number}]" if c.page_number else "[Excerpt]"
            context_blocks.append(f"{loc}\n{c.text}")
        context = "\n\n---\n\n".join(context_blocks)

        lang_name = {"uz": "Uzbek", "ru": "Russian", "en": "English"}.get(
            response_language, "English"
        )
        system_prompt = (
            "You are DocuAI, a precise document analysis assistant. "
            "CRITICAL RULE: Answer ONLY using the provided document excerpts. "
            "NEVER invent, assume, or extrapolate facts not explicitly present in the excerpts. "
            "If the answer is not in the document, clearly state that the document does not contain that information. "
            "Cite page numbers when available. "
            f"Respond in {lang_name}."
        )
        prompt = (
            f"DOCUMENT EXCERPTS:\n{context}\n\n"
            f"USER QUESTION:\n{question}\n\n"
            "Provide a clear, accurate, grounded answer:"
        )
        return await self.ai_service.generate(
            prompt=prompt,
            system_prompt=system_prompt,
            temperature=0.1,
            max_tokens=1500,
        )
