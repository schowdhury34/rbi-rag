# Independent Cloud Deployment Guide ($0/month)

This setup runs the app 24/7 on the internet with daily automated RBI circular updates and zero dependency on your local machine.

## 1. Provision Qdrant Cloud (Free Forever 1 GB Cluster)

1. Sign up at [cloud.qdrant.io](https://cloud.qdrant.io/) and create a **Free Tier** cluster.
2. Copy your **Cluster URL** (e.g. `https://<cluster-id>.<region>.cloud.qdrant.io:6333`) and generate an **API Key**.

## 2. Configure Free-Tier LLM Keys

- **Primary — Google AI Studio (Gemini API):**
  1. Open [aistudio.google.com/apikey](https://aistudio.google.com/apikey) and create an API key.
  2. If you have **Google AI Pro**, claim your monthly Google Cloud credits inside Google AI Studio and attach them to your project for higher throughput alongside the free tier (`gemini-3.5-flash`, `gemini-3.5-flash-lite`).
- **Fallback — Groq Free Tier:**
  1. Create a free API key at [console.groq.com](https://console.groq.com) (`openai/gpt-oss-120b` / `openai/gpt-oss-20b`).

## 3. Initial Upload to Qdrant Cloud (One Time)

Put `QDRANT_URL` and `QDRANT_API_KEY` into your local `.env`, then run:

```bash
python scripts/run_ingestion.py --skip-crawl
```

This embeds all locally scraped RBI PDFs with FastEmbed ONNX and upserts them into your Qdrant Cloud cluster. After this initial upload, GitHub Actions handles ongoing updates automatically.

## 4. Enable Daily Automated Sync (GitHub Actions)

In your GitHub repository go to **Settings -> Secrets and variables -> Actions** and add:

- `QDRANT_URL`
- `QDRANT_API_KEY`

The workflow at `.github/workflows/sync_circulars.yml` runs every day at 02:30 UTC / 08:00 IST (and can also be triggered manually from the **Actions** tab in `daily` or `full` mode) to crawl newly published RBI circulars, parse tables, and upsert only new passages to Qdrant Cloud.

## 5. Deploy the UI on Streamlit Community Cloud

1. Push the repository to GitHub.
2. Open [share.streamlit.io](https://share.streamlit.io/) -> **New app**.
3. Select your repository, branch `main`, and main file path `app/streamlit_app.py`.
4. Under **Advanced settings -> Secrets**, paste:

```toml
GEMINI_API_KEY = "your-google-ai-studio-key"
GROQ_API_KEY = "your-groq-key"
QDRANT_URL = "https://your-cluster.cloud.qdrant.io:6333"
QDRANT_API_KEY = "your-qdrant-api-key"
```

5. Deploy. Because embeddings and reranking use ONNX Runtime (`fastembed`) instead of PyTorch and vectors live in Qdrant Cloud, cold starts take seconds and stay well inside Streamlit Cloud's 1 GB RAM limit.
