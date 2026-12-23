#!/bin/sh
set -eu

export LLM_PROVIDER="${LLM_PROVIDER:-mock}"
export OPSRELAY_API_URL=http://127.0.0.1:8000
export OPSRELAY_DB_PATH=/app/data/opsrelay.db
export OPSRELAY_CHECKPOINT_DB_PATH=/app/data/checkpoints.db
export OPSRELAY_CHROMA_DIR=/app/data/chroma_db
export OPSRELAY_POLICIES_DIR=/app/data/seed/policies

mkdir -p /app/data /app/eval /home/user/.streamlit

echo "[OpsRelay] Starting with LLM_PROVIDER=${LLM_PROVIDER}..."
python -m opsrelay.db.seed
python -m opsrelay.rag.retriever --index
python -m opsrelay.db.seed --demo-requests

if [ ! -f /app/eval/latest_report.md ]; then
    echo "[OpsRelay] Generating offline evaluation scorecard..."
    python eval/run_eval.py --mode mock
fi

echo "[OpsRelay] Starting FastAPI backend on 127.0.0.1:8000..."
uvicorn opsrelay.api.main:app --host 127.0.0.1 --port 8000 &
API_PID=$!

echo "[OpsRelay] Polling http://127.0.0.1:8000/health ..."
i=0
while [ "$i" -lt 45 ]; do
    if ! kill -0 "$API_PID" 2>/dev/null; then
        echo "[OpsRelay] ERROR: FastAPI backend exited prematurely." >&2
        wait "$API_PID" || true
        exit 1
    fi
    if python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).read()" >/dev/null 2>&1; then
        echo "[OpsRelay] FastAPI backend is healthy."
        break
    fi
    i=$((i + 1))
    sleep 1
done

if [ "$i" -ge 45 ]; then
    echo "[OpsRelay] ERROR: Timed out waiting for FastAPI backend after 45s." >&2
    kill "$API_PID" 2>/dev/null || true
    exit 1
fi

echo "[OpsRelay] Launching Streamlit dashboard on 0.0.0.0:${PORT:-7860}..."
exec streamlit run src/opsrelay/ui/app.py \
    --server.port="${PORT:-7860}" \
    --server.address=0.0.0.0 \
    --server.headless=true \
    --server.enableCORS=false \
    --server.enableXsrfProtection=false \
    --browser.gatherUsageStats=false
