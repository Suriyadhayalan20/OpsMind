#!/bin/sh
# Start OpsMind in a container. Builds the RAG index first if it's missing (needs the embedding API key).
set -e
if [ ! -d data/index ]; then
  echo "No RAG index yet - building it..."
  python -m scripts.build_index || echo "⚠️ Index build failed (check GEMINI_API_KEY). Chat will work without documents."
fi
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
