# Command Reference

Activate the environment:
```cmd
conda activate rbi_rag
```

## Run the Streamlit App
```cmd
python run.py
```

## Sync RBI Policies & Ingest into Qdrant
```cmd
# Fast daily check for newly published or updated circulars + upsert
python scripts\run_ingestion.py --daily

# Full sync across all RBI Master Directions, Master Circulars & Notifications + upsert
python scripts\run_ingestion.py

# Re-index local PDFs only (skip browser download)
python scripts\run_ingestion.py --skip-crawl

# Rebuild local Qdrant index from scratch
python scripts\run_ingestion.py --skip-crawl --rebuild
```

## Run Tests & Smoke Check
```cmd
pytest -q
python scripts\test_pipeline.py
```

## Run RAGAS Evaluation & Benchmarks (ONNX FastEmbed, Zero PyTorch)
```cmd
# Evaluate production RAG pipeline on dev split with default Gemini judge (automatic Groq fallback)
python eval\ragas_eval.py --mode rag --split dev --save

# Run full benchmark (all 20 questions) and compare against previous saved run
python eval\benchmark.py --mode rag --split all --save --compare

# Compare dev split against previous benchmark using Groq judge
python eval\benchmark.py --mode rag --split dev --judge groq --save --compare

# Evaluate LangGraph agent mode using actual tool-retrieved passages
python eval\ragas_eval.py --mode agent --split dev --judge gemini --save

# Optional local-only evaluation using Ollama for both generation and judging
python eval\ragas_eval.py --mode rag --split dev --ollama --judge ollama --save
```
