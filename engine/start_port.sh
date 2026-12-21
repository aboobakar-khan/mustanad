#!/bin/bash
# Start one API backend on the given port. No pkill: blue-green starts the new
# backend alongside the old one and the proxy flips only after /health answers.
PORT=${1:-8081}
cd /home/ubuntu/rag/v3 || exit 1
# Secrets are NOT in this repo. Put them in /home/ubuntu/rag/v3/rag.env (mode 600):
#   RAG_TOKEN=...
#   (GEMINI_API_KEY is read from /home/ubuntu/rag/v3/gkey and gkey2 below.)
if [ -f /home/ubuntu/rag/v3/rag.env ]; then set -a; . /home/ubuntu/rag/v3/rag.env; set +a; fi
export RAG_DIR=/home/ubuntu/rag/v3
export MODEL_DIR=/home/ubuntu/rag/model
export GEMINI_API_KEY="$(cat /home/ubuntu/rag/v3/gkey),$(cat /home/ubuntu/rag/v3/gkey2 2>/dev/null)"
export GEMINI_MODEL="${GEMINI_MODEL:-gemini-flash-lite-latest}"
setsid nohup /home/ubuntu/ragvenv/bin/uvicorn app3:app --host 127.0.0.1 --port "$PORT" --log-level warning </dev/null >>/tmp/uvicorn_"$PORT".log 2>&1 &
echo "started backend on $PORT"
