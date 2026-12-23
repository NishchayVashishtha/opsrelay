FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HOME=/home/user \
    PATH="/home/user/.local/bin:$PATH" \
    OPSRELAY_API_URL=http://127.0.0.1:8000 \
    OPSRELAY_DB_PATH=/app/data/opsrelay.db \
    OPSRELAY_CHECKPOINT_DB_PATH=/app/data/checkpoints.db \
    OPSRELAY_CHROMA_DIR=/app/data/chroma_db \
    OPSRELAY_POLICIES_DIR=/app/data/seed/policies

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
COPY data ./data
COPY eval ./eval
COPY docs ./docs
COPY start_space.sh ./start_space.sh

RUN useradd -m -u 1000 user \
    && pip install --no-cache-dir . \
    && sed -i 's/\r$//' /app/start_space.sh \
    && chmod +x /app/start_space.sh \
    && mkdir -p /app/data /app/eval /home/user/.streamlit \
    && chown -R 1000:1000 /app/data /app/eval /home/user/.streamlit

USER user

EXPOSE 7860

CMD ["/app/start_space.sh"]
