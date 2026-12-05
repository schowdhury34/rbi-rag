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
# Download latest RBI Master Directions, Master Circulars & Notifications + upsert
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

## Run Local RAGAS Evaluation (Ollama)
```cmd
python eval\ragas_eval.py --mode rag --split dev --save
python eval\benchmark.py --mode rag --split dev --save --compare
```
