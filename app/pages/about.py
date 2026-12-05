"""Architecture and data coverage overview."""

import sys
from pathlib import Path

import streamlit as st

st.set_page_config(page_title="About - RBI RAG", layout="centered")

sys.path.append(str(Path(__file__).parent.parent.parent))
from config import (
    EMBEDDING_MODEL,
    GEMINI_FALLBACK_MODEL,
    GEMINI_FAST_MODEL,
    GEMINI_MODEL,
    GROQ_FAST_MODEL,
    GROQ_MODEL,
    RERANKER_MODEL,
)
from ingest.embedder import get_shared_embedder


@st.cache_data(ttl=600, show_spinner=False)
def _load_coverage() -> tuple[int, int]:
    try:
        embedder = get_shared_embedder()
        return len(embedder.get_unique_circulars()), embedder.count()
    except Exception:
        return 0, 0


policy_count, passage_count = _load_coverage()
coverage_line = (
    f"Currently indexing **{policy_count:,} RBI policy documents** "
    f"(**{passage_count:,} searchable passages**)."
    if passage_count
    else "Indexes Reserve Bank of India Master Directions, Master Circulars, and notifications."
)

st.title("About RBI Circular Assistant")

st.markdown(
    f"""
This application indexes Reserve Bank of India (RBI) Master Directions, Master Circulars,
and regulatory notifications so compliance analysts, bankers, and researchers can query them in
natural language with direct citations and official links back to `rbi.org.in`.

{coverage_line}

### Ingestion & Automated Sync

1. A headless Playwright crawler downloads RBI Master Directions, Master Circulars, and recent notifications while recording official `rbi.org.in` page and PDF URLs in `data/catalog.json`.
2. PyMuPDF extracts text and converts structured PDF tables into Markdown tables so rate schedules, ratios, and limits stay intact while stripping running headers and edge page numbers.
3. Passages are embedded via ONNX (`{EMBEDDING_MODEL}` via FastEmbed — no PyTorch runtime overhead) and upserted idempotently into Qdrant Cloud (with local Qdrant fallback during development).
4. A scheduled GitHub Actions workflow runs daily (08:00 IST / 02:30 UTC) to ingest newly published RBI circulars and updated Master Directions automatically without needing a local machine online.

### Search Modes

**RAG (Hybrid + Reranker)**
1. Zero-cost intent routing handles greetings, corpus overviews, and latest circular listings without calling an LLM.
2. Conversation-aware query rewriting (`{GEMINI_FAST_MODEL}` / `{GROQ_FAST_MODEL}`) resolves follow-up references and expands banking acronyms while isolating unrelated topic shifts.
3. Hybrid retrieval fuses Qdrant dense cosine search with full-corpus inverted BM25 (with recency weighting for newer notifications) using Reciprocal Rank Fusion, respecting Department, Document Type, and Year filters.
4. A local ONNX cross-encoder (`{RERANKER_MODEL}`) reranks top candidates at zero API cost.
5. `{GEMINI_MODEL}` (with automatic fallback to `{GEMINI_FALLBACK_MODEL}` and Groq `{GROQ_MODEL}`) streams a grounded answer with circular number, date, department, page number, quoted excerpts, and clickable RBI links.

**Agent (LangGraph)**
- Multi-step tool-calling ReAct agent (`{GROQ_MODEL}` with `{GROQ_FAST_MODEL}` rate-limit fallback) equipped with three tools: `vector_search`, `department_search`, and `circular_summary` for cross-circular or circular-ID lookups.

---
*Educational and research reference only. Always verify compliance obligations against official publications at [rbi.org.in](https://rbi.org.in).*
"""
)
