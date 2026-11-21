"""Application configuration loaded from environment variables and Streamlit secrets."""

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _has_streamlit_secrets() -> bool:
    if "/mount" in str(Path(__file__).parent):
        return True
    candidates = [
        Path(__file__).parent / ".streamlit" / "secrets.toml",
        Path.home() / ".streamlit" / "secrets.toml",
    ]
    return any(p.exists() for p in candidates)


def get_secret(key: str, default: str = "") -> str:
    val = os.getenv(key, "").strip()
    if val:
        return val
    if "streamlit" in sys.modules and _has_streamlit_secrets():
        try:
            import streamlit as st

            if key in st.secrets:
                return str(st.secrets[key]).strip()
        except Exception:
            pass
    return default


BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data"
PDF_DIR = DATA_DIR / "pdfs"
CATALOG_FILE = DATA_DIR / "catalog.json"
METADATA_FILE = DATA_DIR / "metadata.csv"

_on_readonly_mount = "/mount" in str(BASE_DIR)
REPO_QDRANT_DIR = DATA_DIR / "qdrant_db"
QDRANT_LOCAL_DIR = Path("/tmp/qdrant_db") if _on_readonly_mount else REPO_QDRANT_DIR

PDF_DIR.mkdir(parents=True, exist_ok=True)

# RBI crawl settings
RBI_BASE_URL = "https://rbi.org.in"
RBI_CIRCULAR_INDEX = "https://rbi.org.in/Scripts/BS_CircularIndexDisplay.aspx"
CRAWL_YEAR_FROM = 2020
MAX_PDFS = 500
REQUEST_DELAY = 1.0
REQUEST_TIMEOUT = 30
REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )
}

# Chunking & retrieval
CHUNK_SIZE = 1400
CHUNK_OVERLAP = 150
EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
EMBEDDING_DIM = 384
EMBEDDING_BATCH = 64
RERANKER_MODEL = "Xenova/ms-marco-MiniLM-L-6-v2"
COLLECTION_NAME = "rbi_circulars"
TOP_K = 5

# Vector database (Qdrant Cloud when QDRANT_URL is set, otherwise local Qdrant)
QDRANT_URL = get_secret("QDRANT_URL")
QDRANT_API_KEY = get_secret("QDRANT_API_KEY")

# LLM providers (Gemini primary via Google AI Studio, Groq automatic fallback)
GEMINI_API_KEY = get_secret("GEMINI_API_KEY")
GEMINI_MODEL = get_secret("GEMINI_MODEL", "gemini-4-hydrogen")
GEMINI_FALLBACK_MODEL = get_secret("GEMINI_FALLBACK_MODEL", "gemini-3.8-flash")
GEMINI_FAST_MODEL = get_secret("GEMINI_FAST_MODEL", "gemini-3.5-flash-lite")

GROQ_API_KEY = get_secret("GROQ_API_KEY")
GROQ_MODEL = get_secret("GROQ_MODEL", "openai/gpt-oss-120b")
GROQ_FAST_MODEL = get_secret("GROQ_FAST_MODEL", "openai/gpt-oss-20b")

SYSTEM_PROMPT = """You are an RBI regulatory research assistant.
Answer strictly from the provided circular excerpts. Do not invent facts or cite outside memory.

Instructions:
- Read ALL provided excerpts completely before answering.
- When asked "What is X?" (e.g., CRR, SLR, Repo Rate, MCLR, PPI, KYC), explain X directly using the statutory mandates, operative clauses, rates, limits, and reporting rules found in the excerpts — never refuse just because an excerpt lacks a formal glossary definition.
- Cite circular number, date, department, and page number for each substantive point.
- Keep entity categories distinct when summarizing tables (Commercial Banks, Foreign Banks, UCBs, RRBs, SFBs, NBFCs, HFCs).
- If the excerpts cover only part of a multi-part question, answer the covered part thoroughly with citations and briefly note which specific detail is missing from the excerpts.
- Format using clean Markdown (headings and concise bullet lists; avoid wide tables with more than 3 columns). Never emit raw HTML tags such as <br>.
- Only reply "I could not find this in the indexed circulars. Please check rbi.org.in for the latest circular." if EVERY SINGLE excerpt is completely unrelated to the user's topic.

Context:
{context}
"""
