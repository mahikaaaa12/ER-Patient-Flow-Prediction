# ERFlow Conversational & RAG Assistant Microservice Dockerfile
# Note: Zero ML artifacts (ml_model/) are bundled here; ML inference delegates via HTTP to ml-backend.
FROM python:3.11.9-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8001 \
    BACKEND_API_BASE_URL=http://ml-backend:8000 \
    USE_MOCK_MODE=false \
    USE_MOCK_MODELS=false

WORKDIR /app

# Install system dependencies required by ChromaDB / embedding runtime
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# Copy lightweight chatbot + RAG requirements and install dependencies
COPY chatbot/requirements.txt /app/chatbot/requirements.txt
RUN pip install --no-cache-dir -r /app/chatbot/requirements.txt

# Copy chatbot orchestration code and RAG knowledge-base subsystem (no ml_model inference weights)
COPY chatbot /app/chatbot
COPY backend/rag /app/backend/rag
COPY backend/knowledge_base /app/backend/knowledge_base

ENV PYTHONPATH=/app/chatbot:/app

EXPOSE 8001

HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8001/api/health')" || exit 1

CMD ["uvicorn", "main:app", "--app-dir", "/app/chatbot", "--host", "0.0.0.0", "--port", "8001"]
