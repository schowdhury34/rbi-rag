#!/bin/bash
set -euo pipefail

echo "Setting up RBI Circular RAG environment..."
python3 -m venv .venv
source .venv/bin/activate

pip install --upgrade pip -q
pip install -r requirements-dev.txt -q
playwright install chromium

if [ ! -f .env ]; then
    cp .env.example .env
    echo "Created .env — add GEMINI_API_KEY and/or GROQ_API_KEY before running."
fi

echo "Setup complete. Activate with 'source .venv/bin/activate' and start with 'python run.py'."
