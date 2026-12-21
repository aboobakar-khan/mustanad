#!/bin/bash
while true; do
  ACT=$(cat /tmp/rag_active_port 2>/dev/null || echo 8081)
  if ! pgrep -f "rag/proxy.py" >/dev/null; then
    setsid nohup /home/ubuntu/ragvenv/bin/python3 /home/ubuntu/rag/proxy.py >>/tmp/proxy.log 2>&1 </dev/null &
  fi
  if ! pgrep -f "uvicorn app3:app --host 127.0.0.1 --port $ACT" >/dev/null; then
    bash /tmp/start_port.sh $ACT
  fi
  if ! pgrep -f "cloudflared tunnel --url" >/dev/null; then
    setsid nohup /home/ubuntu/tunnel/cloudflared tunnel --url http://127.0.0.1:8080 --no-autoupdate </dev/null >> /tmp/qc.log 2>&1 &
  fi
  # bot disabled: token revoked (401 loop costs the answer path CPU). Re-enable only
  # after a working token is in /home/ubuntu/rag/bot_token.
  # if ! pgrep -f "rag/bot[.]py" >/dev/null; then
  #   setsid nohup /home/ubuntu/ragvenv/bin/python3 /home/ubuntu/rag/bot.py >>/tmp/bot.log 2>&1 </dev/null &
  # fi
  sleep 30
done
