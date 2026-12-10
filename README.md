# RBI Circular RAG

[![CI](https://github.com/schowdhury34/rbi-rag/actions/workflows/ci.yml/badge.svg)](https://github.com/schowdhury34/rbi-rag/actions/workflows/ci.yml)

**Live App:** [rbi-circular-assistant.streamlit.app](https://rbi-circular-assistant.streamlit.app/)

A retrieval-augmented compliance assistant for Reserve Bank of India (RBI) Master Directions, Master Circulars, and regulatory notifications. Answers natural-language banking and compliance queries with exact circular numbers, dates, page numbers, quoted excerpts, and direct links to `rbi.org.in`.

Built to run independently 24/7 on free-tier cloud infrastructure with automated daily circular updates and zero dependency on a local machine.

## Architecture

```
Scheduled Sync (GitHub Actions - daily)
  rbi.org.in -> Playwright crawler -> PyMuPDF table/text parser
             -> FastEmbed ONNX (BAAI/bge-small-en-v1.5)
             -> Qdrant Cloud (free 1 GB cluster)

Query Runtime (Streamlit Community Cloud)
  User Query + Chat History
    -> Zero-cost Intent Router (greetings / coverage / latest circulars)
    -> History-aware Query Rewriter (gemini-3.5-flash-lite / gpt-oss-20b)
    -> Hybrid Search (Qdrant dense cosine + full-corpus inverted BM25 RRF)
    -> Local ONNX Cross-Encoder Reranker (ms-marco-MiniLM-L-6-v2)
    -> Streaming Answer (gemini-3.5-flash -> gemini-4-hydrogen -> Groq gpt-oss-120b)
    -> Citations with quoted excerpts & official rbi.org.in links

Agent Mode (LangGraph)
  ReAct tool-calling loop (vector_search, department_search, circular_summary)
```

## Key Capabilities

- **Broad RBI Policy Coverage**: Indexes **125 RBI policy documents** (**8,586 searchable passages**) across **12 departments** — covering Commercial Banks, NBFCs, Payment Systems, Foreign Exchange, Financial Markets, and Currency Management (KYC, Priority Sector Lending, CRR/SLR, ALM/LCR/NSFR, Stressed Assets, Basel III Capital Adequacy, Prompt Corrective Action (PCA), Credit Facilities, Fraud Risk Management, Cybersecurity, PPIs, NEFT, RTGS, Payment Aggregators, LRS, ECB, Repo, and recent notifications).
- **Dual Search Modes**: Switch between **RAG (Hybrid + Reranker)** for fast streamed compliance lookups with metadata filters and **Agent (LangGraph)** for multi-step or circular-ID tool-calling (`vector_search`, `department_search`, `circular_summary`).
- **Table-Aware PDF Parsing & Cross-Page Bridging**: Uses PyMuPDF `find_tables()` to preserve RBI target schedules, provisioning matrices, and ratio tables as structured Markdown tables, strips repeated running headers and edge page numbers, and bridges section headings and lead-in clauses across page-boundary tables.
- **Full-Corpus Hybrid Retrieval & ONNX Reranking**: Combines Qdrant dense cosine search with a full-corpus inverted BM25 index (with recency weighting for newer notifications) and local ONNX cross-encoder reranking (`fastembed`, zero PyTorch overhead) to stay well inside Streamlit Community Cloud's 1 GB RAM limit.
- **Dual-Provider LLM Routing**: Defaults to Google AI Studio (`gemini-3.5-flash` primary, `gemini-4-hydrogen` secondary, `gemini-3.5-flash-lite` query rewriter) and automatically falls back to Groq (`openai/gpt-oss-120b` / `openai/gpt-oss-20b`) on rate limits or outages.
- **Multi-Turn Memory, Filters, Registry & Export**: Resolves follow-up questions while isolating topic shifts, filters by Department, Document Type, and Year, provides a searchable **Circular Registry (`/stats`)** with department/year charts and clickable RBI links, and exports conversations as TXT or JSON.
- **Automated Daily Cloud Sync**: A scheduled GitHub Actions workflow runs every day at 08:00 IST (02:30 UTC) to check `rbi.org.in` for newly published notifications and updated Master Directions, upserting only new passages into Qdrant Cloud.

## Local Setup

```bash
git clone https://github.com/schowdhury34/rbi-rag.git
cd rbi-rag
pip install -r requirements-dev.txt
playwright install chromium
cp .env.example .env
```

Add at least one LLM key (`GEMINI_API_KEY` and/or `GROQ_API_KEY`) to `.env`. Leaving `QDRANT_URL` blank uses local persistent Qdrant storage under `data/qdrant_db/`.

### Sync & Ingest Policies

```bash
python scripts/run_ingestion.py --daily      # fast daily check for new/updated circulars
python scripts/run_ingestion.py              # full sync across all policies + upsert
python scripts/run_ingestion.py --skip-crawl # re-index local PDFs only
```

### Run the App

```bash
python run.py
```

### Run Tests & Evaluation

```bash
pytest -q
python scripts/test_pipeline.py
python eval/benchmark.py --mode rag --split dev --save --compare
python eval/ragas_eval.py --mode rag --split all --judge gemini --save
python eval/ragas_eval.py --mode agent --split dev --judge gemini --save
```

## Evaluation Results (Before vs. Now)

Evaluated with RAGAS (`0.4.3`) on `eval/eval_dataset.csv` using ONNX `fastembed` (`BAAI/bge-small-en-v1.5`, zero PyTorch) and a cloud Gemini judge (`--judge gemini|groq|ollama`, defaulting to `gemini-3.5-flash-lite` with automatic Groq fallback).

### Dev Split Comparison (`dev` — 7 Questions)

| Metric | Before (May 2026, local Ollama) | Now (Dec 2026, prod pre-filter) | Now (Dec 2026, prod post-filter) | Change (Before -> Now) |
| --- | ---: | ---: | ---: | ---: |
| **Faithfulness** | 0.250 | **0.983** | **0.958** | **+0.708** (up to **+0.733**) |
| **Answer Relevancy** | 0.776 | 0.847 | **0.871** | **+0.095** |
| **Context Recall** | 0.540 | **0.667** | **0.667** | **+0.127** |
| **Context Precision** | 0.926* | 0.485 | **0.544** | -0.382* (+0.059 post-filter) |

### Full Suite (`all` — 20 Questions, Dec 2026 Production)

| Split | Faithfulness | Answer Relevancy | Context Recall | Context Precision | Saved Artifact |
| --- | ---: | ---: | ---: | ---: | --- |
| `dev` (Q1–Q7, pre-filter) | **0.983** | **0.847** | **0.667** | 0.485 | `benchmarks/eval_rag_dev_2026-12-09.csv` |
| `dev` (Q1–Q7, post-filter) | **0.958** | **0.871** | **0.667** | **0.544** | `benchmarks/eval_rag_all_2026-12-09.csv` |
| `all` (Q1–Q20, full suite) | **0.846** | **0.826** | 0.392 | 0.357 | `benchmarks/eval_rag_all_2026-12-09.csv` |

*\*Why Context Precision looked artificially high before: the May 2026 run used a small local `llama3.2:1b` judge that returned `NaN`s on multiple rows and scored `0.80–1.00` context precision even when the old retriever returned table-of-contents or off-topic chunks (and refused to answer PPI, LCR, LRS, and PSL).*

### What Changed (Before vs. Now)
- **Before (May 2026)**: Evaluated local Ollama (`mistral`, `use_rewriter=False`, `TOP_K=5`) with PyTorch `HuggingFaceEmbeddings` (`all-MiniLM-L6-v2`) and a local `llama3.2:1b` judge; `mode="agent"` scored a separate plain vector query instead of actual agent-retrieved passages; Markdown TOC and superseded-circular appendix tables crowded out operative clauses.
- **Now (Dec 2026)**: Evaluates the live production RAG stack (`use_rewriter=True`, `use_reranker=True`, `TOP_K=6`, Gemini primary with automatic Groq fallback) with zero-PyTorch ONNX `fastembed` embeddings and a cloud Gemini/Groq judge; `mode="agent"` scores the exact passages retrieved by LangGraph tools; TOC and superseded-circular appendix tables are downranked, raising `dev` context precision (`0.485 -> 0.544`) and answer relevancy (`0.847 -> 0.871`).
- **Strong topics & recent retrieval upgrades**: MCLR, CRR, LCR, LRS, SLR, and NSFR achieve `0.91–1.00` faithfulness with exact circular and page citations. Following the Dec 9 diagnostic, all three flagged corpus/parsing gaps were resolved: replaced mislinked `MD_12194.pdf` with the official **PCA Framework** (`RBI/2021-22/118`, `PCA_12186.pdf`), added standalone **NEFT Procedural Guidelines v1.2** (`DPSS/NEFT/V1.2`) and **RTGS System Regulations v1.1** (`DPSS/RTGS/V1.1`), bridged cross-page tables/headings in `ingest/pdf_parser.py`, and added acronym-preserving query rewriting plus plural BM25 stemming (verified live: **6/6** target-circular retrieval on PCA, NEFT, and RTGS).

## Independent Cloud Deployment

See [DEPLOYMENT.md](DEPLOYMENT.md) for the step-by-step free-tier setup across Qdrant Cloud, Google AI Studio, GitHub Actions, and Streamlit Community Cloud.

## Project Layout

```
config.py                     Central config and secret loader
run.py                        Local Streamlit launcher
llm/client.py                 Gemini primary + Groq fallback streaming client
crawl/pdf_downloader.py       Playwright downloader and catalog.json builder
ingest/pdf_parser.py          Table-aware PyMuPDF parser and chunker
ingest/embedder.py            Qdrant Cloud / local store with ONNX FastEmbed
retrieval/query_rewriter.py   History-aware query condenser and expander
retrieval/hybrid_search.py    Qdrant + full-corpus BM25 RRF retrieval
retrieval/reranker.py         Local ONNX cross-encoder reranker
retrieval/rag_chain.py        Streaming RAG pipeline with excerpt citations
agent/rbi_agent.py            LangGraph tool-calling agent
agent/tools.py                vector_search, department_search, circular_summary
app/streamlit_app.py          Chat UI (streaming, filters, citations, export)
app/pages/stats.py            Searchable Circular Registry and index metrics
app/pages/about.py            Architecture overview
utils/intent.py               Zero-cost greeting, coverage, and latest routing
utils/filters.py              Qdrant payload filter helpers
scripts/run_ingestion.py      Ingestion CLI (used locally and in GitHub Actions)
scripts/test_pipeline.py      Live end-to-end retrieval and answer smoke test
eval/ragas_eval.py            Zero-PyTorch RAGAS runner (ONNX FastEmbed + Gemini/Groq/Ollama judge)
eval/benchmark.py             RAGAS benchmark runner with previous-run score diffing
benchmarks/                   Saved CSV evaluation runs for regression tracking
.github/workflows/            CI tests and daily RBI sync job
tests/                        Unit, retrieval, and evaluation tests
```

## Architecture Evolution

| Component | Earlier Design | Current Design | Reason for Change |
| --- | --- | --- | --- |
| Vector Store | Local ChromaDB | Qdrant Cloud (free 1 GB) + local fallback | Cloud-native persistence and zero local machine dependency |
| Embeddings & Reranker | PyTorch `sentence-transformers` | ONNX Runtime (`fastembed`) | Fits cleanly inside Streamlit Cloud's 1 GB RAM tier with fast cold starts |
| LLM Provider | Groq-only (`llama-3.3-70b`) | Gemini (`gemini-3.5-flash`) + Groq (`gpt-oss-120b`) fallback | Avoids deprecated models and single-provider rate-limit failures |
| PDF Extraction | Plain text extraction | Table-aware PyMuPDF (`find_tables`) + cross-page table/heading bridging | Preserves numeric target schedules (PSL, CRR/SLR, PCA matrix) and keeps section headings attached across page breaks |
| Retrieval | Dense + top-N BM25 | Dense + full-corpus stemmed BM25 + RRF + recency boost + TOC/appendix filter + acronym-safe rewriter | Prevents short notifications from being drowned out, drops superseded-circular tables, and preserves acronyms (`RTGS`, `NEFT`, `PCA`, `PSL`) |
| Evaluation | Local Ollama + PyTorch `HuggingFaceEmbeddings` | ONNX `fastembed` + cloud Gemini/Groq judge + agent context capture | Runs cleanly without PyTorch or local Ollama and scores real production RAG and agent contexts |
| Corpus Sync | Manual local re-index | Daily GitHub Actions incremental upsert | Keeps the live cloud index updated automatically every day |

## Contributors

- [Samrat Chowdhury](https://github.com/schowdhury34) — RAG pipeline, crawler, evaluation, cloud sync
- [Nisha Chowdhury](https://github.com/G24AIT101) — Streamlit UI

## Disclaimer

For educational and research reference only. Always verify compliance obligations against official circulars published at [rbi.org.in](https://rbi.org.in).
