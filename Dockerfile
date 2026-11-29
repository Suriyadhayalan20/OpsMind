# OpsMind in a box 📦 - the same app runs on any computer or cloud.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY industries ./industries
COPY prompts ./prompts
COPY static ./static
COPY scripts ./scripts
COPY data ./data
COPY start.sh ./start.sh

# Run as a normal user, not root (safer). The app writes its small database and index under /app/data.
RUN useradd -m appuser && chown -R appuser /app && chmod +x start.sh
USER appuser

# Cloud hosts (Render, Railway, Fly) tell the app which port to use with $PORT.
ENV PORT=8000
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request,os; urllib.request.urlopen(f'http://localhost:{os.environ.get(\"PORT\",\"8000\")}/health')"
CMD ["./start.sh"]
