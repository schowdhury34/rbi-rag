"""Full-corpus hybrid retrieval: Qdrant dense cosine + inverted BM25 RRF + ONNX reranking."""

import logging
import math
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.append(str(Path(__file__).parent.parent))
from config import TOP_K
from ingest.embedder import Embedder
from retrieval.reranker import Reranker

log = logging.getLogger(__name__)

ALPHA = 0.55
RRF_K = 15
BM25_K1 = 1.5
BM25_B = 0.75

STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does",
    "for", "from", "has", "have", "how", "in", "into", "is", "it", "its",
    "of", "on", "or", "per", "s", "should", "that", "the", "their", "this",
    "to", "under", "was", "what", "when", "where", "which", "who", "why", "with",
}


def _stem_token(t: str) -> str:
    if len(t) > 4 and t.endswith("ies"):
        return t[:-3] + "y"
    if len(t) > 4 and t.endswith("s") and not t.endswith(("ss", "us", "is")):
        return t[:-1]
    return t


def _tokenize(text: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    filtered = [_stem_token(t) for t in tokens if t not in STOPWORDS and len(t) > 1]
    return filtered or tokens


class BM25:
    """In-memory inverted-index BM25 scorer supporting fast full-corpus lookup."""

    def __init__(self, corpus: list[str], payloads: list[dict] | None = None):
        self.n = len(corpus)
        self.payloads = payloads or [{} for _ in corpus]
        self.doc_lens: list[int] = []
        self.postings: dict[str, list[tuple[int, int]]] = defaultdict(list)
        self.df: dict[str, int] = defaultdict(int)

        total_len = 0
        for idx, doc in enumerate(corpus):
            tokens = _tokenize(doc)
            dl = len(tokens)
            self.doc_lens.append(dl)
            total_len += dl
            tf_map: dict[str, int] = defaultdict(int)
            for t in tokens:
                tf_map[t] += 1
            for t, tf in tf_map.items():
                self.postings[t].append((idx, tf))
                self.df[t] += 1

        self.avgdl = (total_len / max(self.n, 1)) or 1.0

    def score(self, query: str) -> list[float]:
        scores = [0.0] * self.n
        for idx, sc in self._score_sparse(query).items():
            scores[idx] = sc
        return scores

    def _score_sparse(self, query: str) -> dict[int, float]:
        q_tokens = _tokenize(query)
        scores: dict[int, float] = defaultdict(float)
        min_dl = self.avgdl * 0.5
        for t in q_tokens:
            posting = self.postings.get(t)
            if not posting:
                continue
            idf = math.log((self.n - self.df[t] + 0.5) / (self.df[t] + 0.5) + 1)
            for doc_idx, tf in posting:
                # Floor document length so tiny boilerplate/signature chunks don't beat full clauses
                dl = max(self.doc_lens[doc_idx], min_dl)
                scores[doc_idx] += idf * (tf * (BM25_K1 + 1)) / (
                    tf + BM25_K1 * (1 - BM25_B + BM25_B * dl / self.avgdl)
                )
        return scores

    def top_k(self, query: str, k: int = 25, filters: dict | None = None) -> list[tuple[int, float]]:
        scores = self._score_sparse(query)
        if not scores:
            return []

        q_words = _tokenize(query)
        bigrams = [f"{q_words[i]} {q_words[i + 1]}" for i in range(len(q_words) - 1)]

        ranked: list[tuple[int, float]] = []
        for idx, sc in scores.items():
            meta = self.payloads[idx]
            if filters and not _matches_filter(meta, filters):
                continue
            # Phrase boost checks chunk body text only (not circular title) so signature/appendix pages don't win
            if bigrams:
                body_lower = str(meta.get("text", "")).lower()
                phrase_hits = sum(1 for bg in bigrams if bg in body_lower)
                if phrase_hits:
                    sc *= 1.0 + 0.25 * phrase_hits
            ranked.append((idx, sc))

        ranked.sort(key=lambda pair: pair[1], reverse=True)
        return ranked[:k]


def _matches_filter(meta: dict, where: dict) -> bool:
    if "$and" in where:
        return all(_matches_filter(meta, sub) for sub in where["$and"])
    for k, v in where.items():
        val = v.get("$eq", v.get("$contains", v)) if isinstance(v, dict) else v
        if str(meta.get(k, "")).strip() != str(val).strip():
            return False
    return True


def _is_toc_or_index(text: str) -> bool:
    head = text[:250].lower()
    if re.search(r"\.{5,}", text):
        return True
    if re.match(r"^\s*(table of contents|contents|index)\b", head):
        return True
    chapter_lines = len(re.findall(r"(?im)^\s*(chapter|section|annex|part)\b.*\s+\d{1,3}\s*$", text))
    if chapter_lines >= 4:
        return True
    # Downrank Markdown appendix tables listing superseded/historical circulars
    if re.search(r"\|\s*sr\.?\s*no\.?\s*\|\s*circular\s*no\.?\s*\|\s*date\s*\|\s*subject\s*\|", text, re.I):
        return True
    circular_list_rows = len(
        re.findall(r"(?m)^\|\s*\d+\.?\s*\|[^|\n]*(?:19|20)\d{2}-\d{2,4}[^|\n]*\|[^|\n]*(?:\d{2}[./-]\d{2}[./-]\d{4}|(?:19|20)\d{2})[^|\n]*\|", text)
    )
    if circular_list_rows >= 4:
        return True
    # Downrank 2-column Markdown TOC / Annex index tables
    toc_table_rows = len(
        re.findall(r"(?im)^\|\s*(?:\d+[a-z]?\.?)?\s*\|\s*(?:annex|chapter|section|part)\b[^|\n]*\|$", text)
    )
    if toc_table_rows >= 4:
        return True
    return False


def _chunk_key(meta: dict) -> tuple:
    return (meta.get("source", ""), meta.get("page", 0), meta.get("chunk_id", 0))


class HybridSearch:
    def __init__(
        self,
        embedder: Embedder | None = None,
        reranker: Reranker | None = None,
        use_reranker: bool = True,
    ):
        self.embedder = embedder or Embedder()
        self.reranker = reranker if reranker is not None else (Reranker() if use_reranker else None)
        self._bm25_index: BM25 | None = None
        self._bm25_count: int = -1
        self._bm25_docs: list[dict] = []

    def _ensure_bm25_index(self) -> BM25 | None:
        """Build full-corpus inverted BM25 index lazily from Qdrant payloads."""
        if not hasattr(self.embedder, "get_all_passages"):
            return None
        current_count = self.embedder.count() if hasattr(self.embedder, "count") else 0
        if current_count == 0:
            return None
        if self._bm25_index is not None and self._bm25_count == current_count:
            return self._bm25_index

        docs = self.embedder.get_all_passages()
        if not docs:
            return None
        corpus = [
            f"{d['metadata'].get('circular_no', '')} {d['text']}"
            for d in docs
        ]
        payloads = [{**d["metadata"], "text": d["text"]} for d in docs]
        self._bm25_docs = docs
        self._bm25_index = BM25(corpus, payloads=payloads)
        self._bm25_count = current_count
        log.info("Built full-corpus BM25 index over %d passages", len(docs))
        return self._bm25_index

    def search(self, query: str, top_k: int = TOP_K, filters: dict | None = None) -> list[dict]:
        if not query or not query.strip():
            return []

        pool_size = max(top_k * 5, 25)
        dense_hits = self.embedder.query(query, top_k=pool_size, where=filters)

        bm25_index = self._ensure_bm25_index()
        bm25_hits: list[dict] = []
        if bm25_index is not None:
            for doc_idx, _ in bm25_index.top_k(query, k=pool_size, filters=filters):
                bm25_hits.append(self._bm25_docs[doc_idx])

        if not dense_hits and not bm25_hits:
            return []

        # Merge dense + full-corpus BM25 pools by unique passage key
        merged: dict[tuple, dict] = {}
        dense_ranks: dict[tuple, int] = {}
        bm25_ranks: dict[tuple, int] = {}

        for rank, hit in enumerate(dense_hits, 1):
            k = _chunk_key(hit["metadata"])
            merged.setdefault(k, {"text": hit["text"], "metadata": hit["metadata"]})
            dense_ranks.setdefault(k, rank)

        if bm25_hits:
            for rank, hit in enumerate(bm25_hits, 1):
                k = _chunk_key(hit["metadata"])
                merged.setdefault(k, {"text": hit["text"], "metadata": hit["metadata"]})
                bm25_ranks.setdefault(k, rank)
        else:
            # Fallback for stub embedders without get_all_passages (unit tests)
            local_corpus = [f"{c['metadata'].get('subject', '')} {c['text']}" for c in dense_hits]
            local_scores = BM25(local_corpus).score(query)
            order = sorted(range(len(dense_hits)), key=lambda i: (-local_scores[i], i))
            for rank, idx in enumerate(order, 1):
                k = _chunk_key(dense_hits[idx]["metadata"])
                bm25_ranks[k] = rank

        missing_rank = pool_size + 15
        combined: list[dict] = []
        toc_fallbacks: list[dict] = []

        for key, item in merged.items():
            d_rank = dense_ranks.get(key, missing_rank)
            b_rank = bm25_ranks.get(key, missing_rank)
            final_score = ALPHA / (RRF_K + d_rank) + (1.0 - ALPHA) / (RRF_K + b_rank)

            # Small recency boost for 2026 notifications/directions on close ties
            if str(item["metadata"].get("year", "")) == "2026":
                final_score *= 1.05

            record = {
                "text": item["text"],
                "metadata": item["metadata"],
                "score": final_score,
            }
            if _is_toc_or_index(item["text"]):
                record["score"] *= 0.35
                toc_fallbacks.append(record)
            else:
                combined.append(record)

        combined.sort(key=lambda x: x["score"], reverse=True)
        if len(combined) < top_k:
            toc_fallbacks.sort(key=lambda x: x["score"], reverse=True)
            combined.extend(toc_fallbacks)

        if self.reranker is not None:
            rerank_pool = combined[: max(top_k * 3, 15)]
            return self.reranker.rerank(query, rerank_pool, top_k=top_k)

        return combined[:top_k]
