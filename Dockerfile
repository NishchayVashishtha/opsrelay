FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
COPY data ./data
COPY eval ./eval
COPY docs ./docs

RUN pip install --upgrade pip && pip install .

EXPOSE 8000 8501

CMD ["sh", "-c", "python -m opsrelay.db.seed && python -m opsrelay.rag.retriever --index && uvicorn opsrelay.api.main:app --host 0.0.0.0 --port 8000"]
