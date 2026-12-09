"""Main Streamlit interface for querying indexed RBI circulars."""

import logging
import sys
import time
from pathlib import Path

import streamlit as st

st.set_page_config(
    page_title="RBI Circular Assistant",
    layout="wide",
    initial_sidebar_state="auto",
)

sys.path.append(str(Path(__file__).parent.parent))
from app.export import chat_to_json, chat_to_text
from app.styles import inject_styles
from config import GROQ_MODEL, PDF_DIR, TOP_K
from utils.filters import combined as build_filters
from utils.logger import setup_logging

setup_logging(level="INFO")
log = logging.getLogger(__name__)

try:
    from agent.rbi_agent import run_agent

    AGENT_AVAILABLE = True
except Exception:
    AGENT_AVAILABLE = False

inject_styles()


@st.cache_resource(show_spinner="Initializing vector store and ONNX embeddings...")
def load_embedder():
    from ingest.embedder import get_shared_embedder

    embedder = get_shared_embedder()
    if embedder.count() == 0:
        from ingest.pdf_parser import PDFParser

        pdfs = [p for p in PDF_DIR.glob("*") if p.suffix.lower() == ".pdf"]
        if pdfs:
            chunks = PDFParser().parse_all()
            if chunks:
                embedder.embed_and_store(chunks, incremental=False)
    return embedder


@st.cache_resource(show_spinner="Loading cross-encoder reranker...")
def load_reranker():
    from retrieval.reranker import Reranker

    return Reranker()


@st.cache_resource(show_spinner="Loading RAG pipeline...")
def load_rag(_embedder, _reranker):
    from retrieval.rag_chain import RAGChain

    return RAGChain(embedder=_embedder, reranker=_reranker, use_reranker=True)


@st.cache_data(ttl=600, show_spinner=False)
def load_index_metadata(_embedder):
    count = _embedder.count()
    opts = _embedder.get_filter_options()
    return count, opts["departments"], opts["doc_types"], opts["years"]


def _safe_url(url: str) -> str:
    val = str(url or "").strip()
    return val if val.startswith(("https://", "http://")) else ""


def _dedupe_sources(sources: list[dict]) -> list[dict]:
    seen = set()
    unique = []
    for s in sources:
        key = (s.get("source"), s.get("page"), s.get("circular_no"))
        if key not in seen:
            seen.add(key)
            unique.append(s)
    return unique


def _render_sources(sources: list[dict], answer_text: str) -> None:
    if not sources:
        return
    unique = _dedupe_sources(sources)
    abstained = "could not find this in the indexed circulars" in answer_text.lower()
    label = (
        f"Checked Circulars — no direct match ({len(unique)})"
        if abstained
        else f"Source Circulars ({len(unique)})"
    )
    with st.expander(label):
        for s in unique:
            title = (s.get("subject") or s.get("circular_no") or s.get("source") or "Unknown")[:120]
            circ = s.get("circular_no") or s.get("source") or "N/A"
            dt = s.get("date") or "N/A"
            dept = s.get("department") or "N/A"
            page = s.get("page")
            detail_url = _safe_url(s.get("detail_url") or "")
            pdf_url = _safe_url(s.get("pdf_url") or "")
            excerpt = s.get("excerpt") or ""

            primary_url = detail_url or pdf_url
            heading = f"[{title}]({primary_url})" if primary_url else f"**{title}**"
            links = []
            if detail_url:
                links.append(f"[RBI Page]({detail_url})")
            if pdf_url and pdf_url != detail_url:
                links.append(f"[Official PDF]({pdf_url})")
            link_str = " · ".join(links)

            page_str = f" | Page {page}" if page else ""
            st.markdown(f"**{heading}**")
            meta_line = f"`{circ}` ({dt}) — {dept}{page_str}"
            if link_str:
                meta_line += f" | {link_str}"
            st.caption(meta_line)
            if excerpt:
                st.markdown(f"> {excerpt}")
            st.divider()


embedder = load_embedder()
chunk_count, departments, doc_types, years = load_index_metadata(embedder)

if chunk_count == 0:
    st.warning("No circulars are indexed yet. Run `python scripts/run_ingestion.py --skip-crawl` to populate the vector store.")
    st.stop()

reranker = load_reranker()
try:
    rag = load_rag(embedder, reranker)
except ValueError:
    st.error("LLM configuration is incomplete. Please configure an API key in environment variables or Streamlit Secrets.")
    st.stop()

storage_label = "Qdrant Cloud" if embedder.is_cloud else "Local Qdrant"

if "messages" not in st.session_state:
    st.session_state.messages = []

with st.sidebar:
    st.title("RBI Circulars")
    llm_caption = st.empty()
    st.caption(f"Store: `{storage_label}` ({chunk_count:,} passages)")
    st.divider()

    mode = st.radio(
        "Search Mode",
        ["RAG (Hybrid + Reranker)", "Agent (LangGraph)"],
        help=(
            "RAG combines history-aware query rewriting, Qdrant vector search, BM25 fusion, "
            "and local ONNX cross-encoder reranking with streaming responses.\n\n"
            "Agent uses LangGraph tool-calling for multi-step or circular-specific lookups."
        ),
    )

    is_rag = mode == "RAG (Hybrid + Reranker)"
    active_llm_label = rag.model_label if is_rag else f"Groq {GROQ_MODEL} (LangGraph Agent)"
    llm_caption.caption(f"LLM: `{active_llm_label}`")

    dept_choice = st.selectbox("Department", ["All"] + departments, index=0, disabled=not is_rag)
    type_choice = st.selectbox("Document Type", ["All"] + doc_types, index=0, disabled=not is_rag)
    year_choice = st.selectbox("Year", ["All"] + years, index=0, disabled=not is_rag)
    top_k = st.slider("Passages to retrieve", 3, 10, max(TOP_K, 6))
    show_sources = st.toggle("Show sources and excerpts", value=True)

    sidebar_actions = st.empty()

    st.divider()
    st.caption(
        "For research and reference only. Verify compliance decisions against official RBI publications at rbi.org.in."
    )

st.title("RBI Circular Assistant")
st.caption(f"Mode: **{mode}** | {chunk_count:,} indexed passages | Multi-turn memory enabled")

if not st.session_state.messages:
    st.markdown("#### Sample Queries")
    sample_questions = [
        "What is the current RBI repo rate and standing deposit facility rate?",
        "How much money can an individual remit abroad in a year under LRS?",
        "What are the Priority Sector Lending targets for commercial banks?",
        "What are the KYC customer due diligence requirements for banks?",
        "What are RBI guidelines and limits for Prepaid Payment Instruments (PPIs)?",
        "What are the CRR and SLR maintenance requirements for commercial banks?",
    ]
    cols = st.columns(2)
    for idx, q in enumerate(sample_questions):
        if cols[idx % 2].button(q, use_container_width=True, key=f"sample_{idx}"):
            st.session_state.messages.append({"role": "user", "content": q})
            st.rerun()

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])
        if show_sources and msg.get("sources"):
            _render_sources(msg["sources"], msg["content"])


def process_query(query: str) -> None:
    # Prior conversation history excludes the current user message
    prior_history = st.session_state.messages[:-1]
    started = time.perf_counter()
    mode_tag = "agent" if mode == "Agent (LangGraph)" else "rag"
    status = "ok"
    active_filters = (
        f"dept={dept_choice},year={year_choice},type={type_choice}"
        if mode_tag == "rag"
        else "none"
    )

    with st.chat_message("assistant"):
        sources: list[dict] = []
        answer_text = ""

        if mode == "Agent (LangGraph)":
            with st.spinner("Running agent tools over RBI circulars..."):
                try:
                    if not AGENT_AVAILABLE:
                        status = "unavailable"
                        answer_text = "Agent mode is unavailable. Switch to RAG mode."
                    else:
                        result = run_agent(
                            query,
                            embedder=embedder,
                            reranker=reranker,
                            history=prior_history,
                            top_k=top_k,
                        )
                        answer_text = result["answer"]
                        sources = result.get("sources", [])
                except Exception:
                    status = "error"
                    log.exception("Agent query failed")
                    answer_text = "The agent could not complete this request right now. Please try again or switch to RAG mode."
            st.markdown(answer_text)
        else:
            filters = build_filters(
                dept=None if dept_choice == "All" else dept_choice,
                year=None if year_choice == "All" else year_choice,
                doc_type=None if type_choice == "All" else type_choice,
            )
            try:
                with st.spinner("Retrieving relevant RBI circulars..."):
                    stream_gen, sources, _ = rag.stream_answer(
                        query,
                        top_k=top_k,
                        filters=filters,
                        return_sources=show_sources,
                        history=prior_history,
                    )
                answer_text = st.write_stream(stream_gen)
                if not isinstance(answer_text, str):
                    answer_text = str(answer_text or "")
            except Exception:
                status = "error"
                log.exception("RAG query failed")
                answer_text = "Unable to generate a response right now. Please try again in a moment."
                st.markdown(answer_text)

        if show_sources and sources:
            _render_sources(sources, answer_text)

    log.info(
        "Streamlit query | mode=%s | status=%s | top_k=%d | sources=%d | chars=%d | elapsed=%.2fs | filters=%s | query=%r",
        mode_tag,
        status,
        top_k,
        len(sources),
        len(answer_text),
        time.perf_counter() - started,
        active_filters,
        " ".join(query.split())[:120],
    )

    st.session_state.messages.append({
        "role": "assistant",
        "content": answer_text,
        "sources": sources,
    })


if (
    st.session_state.messages
    and st.session_state.messages[-1]["role"] == "user"
    and not st.session_state.messages[-1].get("processed")
):
    st.session_state.messages[-1]["processed"] = True
    process_query(st.session_state.messages[-1]["content"])

if prompt := st.chat_input("Ask a question about RBI regulations or follow up on the previous answer..."):
    st.session_state.messages.append({"role": "user", "content": prompt, "processed": True})
    with st.chat_message("user"):
        st.markdown(prompt)
    process_query(prompt)

if st.session_state.messages:
    with sidebar_actions.container():
        st.divider()
        col1, col2 = st.columns(2)
        col1.download_button(
            "Export TXT",
            data=chat_to_text(st.session_state.messages),
            file_name="rbi_chat_export.txt",
            mime="text/plain",
            use_container_width=True,
        )
        col2.download_button(
            "Export JSON",
            data=chat_to_json(st.session_state.messages),
            file_name="rbi_chat_export.json",
            mime="application/json",
            use_container_width=True,
        )
        if st.button("Clear Conversation", use_container_width=True):
            st.session_state.messages = []
            st.rerun()
