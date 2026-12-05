"""Qdrant vector store backed by lightweight ONNX FastEmbed embeddings."""

import logging
import shutil
import sys
import threading
import uuid
from pathlib import Path

from fastembed import TextEmbedding
from langchain_core.documents import Document
from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PayloadSchemaType,
    PointStruct,
    VectorParams,
)
from tqdm import tqdm

sys.path.append(str(Path(__file__).parent.parent))
from config import (
    COLLECTION_NAME,
    EMBEDDING_BATCH,
    EMBEDDING_DIM,
    EMBEDDING_MODEL,
    QDRANT_API_KEY,
    QDRANT_LOCAL_DIR,
    QDRANT_URL,
    REPO_QDRANT_DIR,
    TOP_K,
)

log = logging.getLogger(__name__)

_UUID_NAMESPACE = uuid.UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")
_INDEXED_PAYLOAD_FIELDS = ("department", "doc_type", "year", "circular_no", "source")


def _prepare_local_qdrant_dir() -> Path:
    QDRANT_LOCAL_DIR.mkdir(parents=True, exist_ok=True)
    if QDRANT_LOCAL_DIR != REPO_QDRANT_DIR and REPO_QDRANT_DIR.exists():
        marker = QDRANT_LOCAL_DIR / "meta.json"
        if not marker.exists() and (REPO_QDRANT_DIR / "meta.json").exists():
            try:
                shutil.copytree(
                    REPO_QDRANT_DIR,
                    QDRANT_LOCAL_DIR,
                    dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns(".lock"),
                )
                log.info("Copied local Qdrant index to %s", QDRANT_LOCAL_DIR)
            except Exception as exc:
                log.warning("Could not copy pre-built Qdrant directory: %s", exc)
    return QDRANT_LOCAL_DIR


def _point_id(source: str, page: int, chunk_id: int) -> str:
    return str(uuid.uuid5(_UUID_NAMESPACE, f"{source}|p{page}|c{chunk_id}"))


def _build_qdrant_filter(where: dict | None) -> Filter | None:
    if not where:
        return None
    conditions: list[FieldCondition] = []
    if "$and" in where:
        for clause in where["$and"]:
            for k, v in clause.items():
                val = v.get("$eq", v.get("$contains", v)) if isinstance(v, dict) else v
                if val is not None and str(val).strip():
                    conditions.append(FieldCondition(key=k, match=MatchValue(value=str(val).strip())))
    else:
        for k, v in where.items():
            val = v.get("$eq", v.get("$contains", v)) if isinstance(v, dict) else v
            if val is not None and str(val).strip():
                conditions.append(FieldCondition(key=k, match=MatchValue(value=str(val).strip())))
    return Filter(must=conditions) if conditions else None


def _embedding_text(doc: Document) -> str:
    m = doc.metadata
    header_parts = [p for p in (m.get("subject"), m.get("department"), m.get("date")) if p]
    if header_parts:
        return f"[{' | '.join(header_parts)}]\n{doc.page_content}"
    return doc.page_content


class Embedder:
    """Manages ONNX dense embeddings and Qdrant Cloud (or local Qdrant) storage."""

    def __init__(self, url: str | None = None, api_key: str | None = None):
        self.model = TextEmbedding(model_name=EMBEDDING_MODEL)
        self.url = (url if url is not None else QDRANT_URL).strip()
        self.api_key = (api_key if api_key is not None else QDRANT_API_KEY).strip()
        self.is_cloud = bool(self.url)

        if self.is_cloud:
            self.client = QdrantClient(url=self.url, api_key=self.api_key or None, timeout=30)
            log.info("Connected to Qdrant Cloud")
        else:
            local_path = _prepare_local_qdrant_dir()
            self.client = QdrantClient(path=str(local_path))
            log.info("Opened local Qdrant store at %s", local_path)

        self._ensure_collection()

    def _ensure_collection(self) -> None:
        existing = {c.name for c in self.client.get_collections().collections}
        if COLLECTION_NAME not in existing:
            self.client.create_collection(
                collection_name=COLLECTION_NAME,
                vectors_config=VectorParams(size=EMBEDDING_DIM, distance=Distance.COSINE),
            )
            log.info("Created Qdrant collection '%s'", COLLECTION_NAME)

        if self.is_cloud:
            for field in _INDEXED_PAYLOAD_FIELDS:
                try:
                    self.client.create_payload_index(
                        collection_name=COLLECTION_NAME,
                        field_name=field,
                        field_schema=PayloadSchemaType.KEYWORD,
                    )
                except Exception:
                    pass

    def count(self) -> int:
        try:
            return int(self.client.count(collection_name=COLLECTION_NAME, exact=True).count)
        except Exception:
            return 0

    def _existing_ids(self) -> set[str]:
        ids: set[str] = set()
        offset = None
        while True:
            points, offset = self.client.scroll(
                collection_name=COLLECTION_NAME,
                limit=1000,
                offset=offset,
                with_payload=False,
                with_vectors=False,
            )
            for pt in points:
                ids.add(str(pt.id))
            if offset is None:
                break
        return ids

    def embed_and_store(self, documents: list[Document], incremental: bool = True) -> int:
        if incremental and self.count() > 0:
            existing = self._existing_ids()
            documents = [
                d for d in documents
                if _point_id(
                    str(d.metadata.get("source", "x")),
                    int(d.metadata.get("page", 0)),
                    int(d.metadata.get("chunk_id", 0)),
                ) not in existing
            ]

        if not documents:
            log.info("Index is up to date; no new chunks to embed")
            return 0

        log.info("Embedding and upserting %d chunks...", len(documents))
        for start in tqdm(range(0, len(documents), EMBEDDING_BATCH), desc="Embedding"):
            batch = documents[start: start + EMBEDDING_BATCH]
            embed_inputs = [_embedding_text(d) for d in batch]
            vectors = [vec.tolist() for vec in self.model.embed(embed_inputs)]

            points = []
            for doc, vec in zip(batch, vectors):
                m = doc.metadata
                pid = _point_id(
                    str(m.get("source", "x")),
                    int(m.get("page", 0)),
                    int(m.get("chunk_id", 0)),
                )
                payload = {
                    "text": doc.page_content,
                    "circular_no": str(m.get("circular_no", "")),
                    "date": str(m.get("date", "")),
                    "year": str(m.get("year", "")),
                    "department": str(m.get("department", "")),
                    "subject": str(m.get("subject", "")),
                    "doc_type": str(m.get("doc_type", "")),
                    "detail_url": str(m.get("detail_url", "")),
                    "pdf_url": str(m.get("pdf_url", "")),
                    "source": str(m.get("source", "")),
                    "page": int(m.get("page", 0)),
                    "chunk_id": int(m.get("chunk_id", 0)),
                }
                points.append(PointStruct(id=pid, vector=vec, payload=payload))

            self.client.upsert(collection_name=COLLECTION_NAME, points=points)

        log.info("Total chunks indexed: %d", self.count())
        return len(documents)

    def query(self, text: str, top_k: int = TOP_K, where: dict | None = None) -> list[dict]:
        if not text or not text.strip() or self.count() == 0:
            return []

        q_vec = next(self.model.query_embed(text)).tolist()
        q_filter = _build_qdrant_filter(where)

        response = self.client.query_points(
            collection_name=COLLECTION_NAME,
            query=q_vec,
            query_filter=q_filter,
            limit=top_k,
            with_payload=True,
        )

        results: list[dict] = []
        for hit in response.points:
            payload = dict(hit.payload or {})
            chunk_text = payload.pop("text", "")
            # Convert cosine similarity score to distance for compatibility
            sim = float(hit.score)
            results.append({
                "text": chunk_text,
                "metadata": payload,
                "score": sim,
                "distance": max(0.0, 1.0 - sim),
            })
        return results

    def _scroll_payloads(self, fields: list[str]) -> list[dict]:
        payloads: list[dict] = []
        offset = None
        while True:
            points, offset = self.client.scroll(
                collection_name=COLLECTION_NAME,
                limit=1000,
                offset=offset,
                with_payload=fields,
                with_vectors=False,
            )
            for pt in points:
                if pt.payload:
                    payloads.append(pt.payload)
            if offset is None:
                break
        return payloads

    def get_all_passages(self) -> list[dict]:
        """Return all stored passages and metadata for building the full-corpus BM25 index."""
        passages: list[dict] = []
        offset = None
        while True:
            points, offset = self.client.scroll(
                collection_name=COLLECTION_NAME,
                limit=1000,
                offset=offset,
                with_payload=True,
                with_vectors=False,
            )
            for pt in points:
                if not pt.payload:
                    continue
                payload = dict(pt.payload)
                text = str(payload.pop("text", "") or "")
                passages.append({"text": text, "metadata": payload})
            if offset is None:
                break
        return passages

    def delete_by_source(self, source_name: str) -> None:
        """Delete all indexed passages belonging to a specific PDF source filename."""
        if not source_name:
            return
        self.client.delete(
            collection_name=COLLECTION_NAME,
            points_selector=Filter(
                must=[FieldCondition(key="source", match=MatchValue(value=source_name))]
            ),
        )

    def get_filter_options(self) -> dict[str, list[str]]:
        """Fetch distinct department, doc_type, and year values in a single scroll pass."""
        rows = self._scroll_payloads(["department", "doc_type", "year"])
        depts: set[str] = set()
        doc_types: set[str] = set()
        years: set[str] = set()
        for r in rows:
            d = str(r.get("department", "")).strip()
            t = str(r.get("doc_type", "")).strip()
            y = str(r.get("year", "")).strip()
            if d:
                depts.add(d)
            if t:
                doc_types.add(t)
            if y:
                years.add(y)
        return {
            "departments": sorted(depts),
            "doc_types": sorted(doc_types),
            "years": sorted(years, reverse=True),
        }

    def get_departments(self) -> list[str]:
        rows = self._scroll_payloads(["department"])
        return sorted({str(r.get("department", "")).strip() for r in rows if str(r.get("department", "")).strip()})

    def get_years(self) -> list[str]:
        rows = self._scroll_payloads(["year"])
        return sorted({str(r.get("year", "")).strip() for r in rows if str(r.get("year", "")).strip()}, reverse=True)

    def get_doc_types(self) -> list[str]:
        rows = self._scroll_payloads(["doc_type"])
        return sorted({str(r.get("doc_type", "")).strip() for r in rows if str(r.get("doc_type", "")).strip()})

    def get_unique_circulars(self) -> list[dict]:
        fields = ["circular_no", "date", "year", "department", "subject", "doc_type", "detail_url", "pdf_url", "source"]
        rows = self._scroll_payloads(fields)
        by_source: dict[str, dict] = {}
        for r in rows:
            src = str(r.get("source") or r.get("circular_no") or "unknown")
            if src not in by_source:
                by_source[src] = {k: str(r.get(k, "") or "") for k in fields}
        return sorted(by_source.values(), key=lambda x: (x.get("department", ""), x.get("subject", "")))


VectorStore = Embedder

_shared_embedder: Embedder | None = None
_embedder_lock = threading.Lock()


def get_shared_embedder() -> Embedder:
    """Return a process-wide singleton Embedder so local Qdrant never hits file locks across pages."""
    global _shared_embedder
    if _shared_embedder is None:
        with _embedder_lock:
            if _shared_embedder is None:
                _shared_embedder = Embedder()
    return _shared_embedder
