# Contributing

## Setup

```bash
git clone https://github.com/schowdhury34/rbi-rag.git
cd rbi-rag
pip install -r requirements-dev.txt
playwright install chromium
cp .env.example .env
```

## Development Workflow

- Runtime dependencies live in `requirements.txt` (kept lean without PyTorch for Streamlit Cloud).
- Local crawling, testing, and evaluation tools live in `requirements-dev.txt`.
- Run `pytest -q` before pushing changes.
- Binary PDFs and local vector indices are gitignored; `data/catalog.json` and `benchmarks/*.csv` are tracked.
