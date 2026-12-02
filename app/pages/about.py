"""Architecture and data coverage overview."""

import sys
from pathlib import Path

import streamlit as st

st.set_page_config(page_title="About - RBI RAG", layout="centered")

sys.path.append(str(Path(__file__).parent.parent.parent))
from config import (
    EMBEDDING_MODEL,
    GEMINI_FAST_MODEL,
    GEMINI_MODEL,
    GROQ_FAST_MODEL,
    GROQ_MODEL,
    RERANKER_MODEL,
)

st.title("About RBI Circular Assistant")

st.markdown(
    f"""
This application indexes Reserve Bank of India (RBI) Master Directions, Master Circulars,
and regulatory notifications so compliance analysts and researchers can query them in natural
language with direct citations and links back to `rbi.org.in`.

### Pipeline Overview

**Ingestion & Cloud Sync**
1. A headless Playwright crawler downloads RBI Master Directions, Master Circulars, and recent notifications while recording official `rbi.org.in` URLs in `data/catalog.json`.
2. PyMuPDF extracts text and converts structured PDF tables into Markdown tables so rate schedules, ratios, and limits stay intact.
3. Chunks are embedded locally via ONNX (`{EMBEDDING_MODEL}` via FastEmbed — no PyTorch runtime overhead) and upserted idempotently into Qdrant Cloud (or local Qdrant during development).
4. A scheduled GitHub Actions workflow runs weekly to ingest newly published RBI circulars automatically.

**Query Time**
1. Conversation-aware query rewriting (`{GEMINI_FAST_MODEL}` / `{GROQ_FAST_MODEL}`) resolves follow-up references and expands banking acronyms.
2. Hybrid retrieval blends Qdrant dense cosine search with stopword-filtered BM25 over circular subjects and passage text using Reciprocal Rank Fusion.
3. A local ONNX cross-encoder (`{RERANKER_MODEL}`) reranks the top candidates at zero API cost.
4. `{GEMINI_MODEL}` (with automatic fallback to Groq `{GROQ_MODEL}`) streams a grounded answer with circular number, date, department, page number, quoted passage excerpts, and official RBI links.

---
*Educational and research reference only. Always verify compliance obligations against official publications at [rbi.org.in](https://rbi.org.in).*
"""
)
