# RBI Circular RAG

A retrieval-augmented compliance assistant for Reserve Bank of India (RBI) Master Directions, Master Circulars, and regulatory notifications. Answers natural-language banking queries with exact circular numbers, dates, page numbers, quoted excerpts, and direct links to `rbi.org.in`.

Designed to run independently in the cloud on free-tier infrastructure without requiring a local machine to stay online.

## Architecture

```
Scheduled Sync (GitHub Actions - weekly)
  rbi.org.in -> Playwright crawler -> PyMuPDF table/text parser
             -> FastEmbed ONNX (BAAI/bge-small-en-v1.5)
             -> Qdrant Cloud (free 1 GB cluster)

Query Runtime (Streamlit Community Cloud)
  User Query + Chat History
    -> History-aware Query Rewriter (gemini-3.5-flash-lite / gpt-oss-20b)
    -> Hybrid Search (Qdrant dense cosine + BM25 RRF)
    -> Local ONNX Cross-Encoder Reranker (ms-marco-MiniLM-L-6-v2)
    -> Streaming Answer (Gemini gemini-4-hydrogen -> Groq gpt-oss-120b fallback)
    -> Citations with quoted excerpts & rbi.org.in links
```

## Key Capabilities

- **Broad RBI Policy Coverage**: Indexes 100+ RBI documents across Commercial Banks, NBFCs, Payment Systems, Foreign Exchange, Financial Markets, and Currency Management (KYC, Priority Sector Lending, CRR/SLR, ALM/LCR/NSFR, Stressed Assets, Basel III Capital Adequacy, Credit Facilities, Fraud Risk Management, Cybersecurity, PPIs, Payment Aggregators, LRS, ECB, Repo, and recent notifications).
- **Table-Aware PDF Parsing**: Uses PyMuPDF `find_tables()` to preserve RBI target schedules, provisioning matrices, and ratio tables as structured Markdown tables while stripping repeated running headers and edge page numbers.
- **Zero-PyTorch Cloud Runtime**: Uses ONNX Runtime via `fastembed` for both dense embeddings and local cross-encoder reranking, keeping memory footprint low enough for Streamlit Community Cloud's 1 GB tier.
- **Dual-Provider LLM Routing**: Uses Google AI Studio (`gemini-4-hydrogen` / `gemini-3.5-flash-lite`) as primary and automatically falls back to Groq (`openai/gpt-oss-120b` / `openai/gpt-oss-20b`) on rate limits or outages.
- **Multi-Turn Memory & Streaming**: Resolves follow-up questions using recent chat turns and streams grounded answers with quoted excerpts and clickable RBI source links.
- **Automated Cloud Sync**: A weekly GitHub Actions workflow crawls new RBI circulars and upserts them incrementally into Qdrant Cloud.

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
python scripts/run_ingestion.py             # download new policies + parse + upsert
python scripts/run_ingestion.py --skip-crawl # re-index local PDFs only
```

### Run the App

```bash
python run.py
```

### Run Tests

```bash
pytest -q
python scripts/test_pipeline.py
```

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
retrieval/hybrid_search.py    Qdrant + BM25 RRF retrieval
retrieval/reranker.py         Local ONNX cross-encoder reranker
retrieval/rag_chain.py        Streaming RAG pipeline with excerpt citations
agent/rbi_agent.py            LangGraph tool-calling agent
app/streamlit_app.py          Chat UI (streaming, filters, citations, export)
app/pages/stats.py            Searchable Circular Registry and index metrics
app/pages/about.py            Architecture overview
utils/intent.py               Zero-cost greeting and corpus overview routing
utils/filters.py              Qdrant payload filter helpers
scripts/run_ingestion.py      Ingestion CLI (used locally and in GitHub Actions)
.github/workflows/            CI tests and weekly RBI sync job
tests/                        Unit and pipeline tests
```

## Contributors

- [Samrat Chowdhury](https://github.com/schowdhury34) — RAG pipeline, crawler, evaluation, cloud sync
- [Nisha Chowdhury](https://github.com/G24AIT101) — Streamlit UI

## Disclaimer

For educational and research reference only. Always verify compliance obligations against official circulars published at [rbi.org.in](https://rbi.org.in).
