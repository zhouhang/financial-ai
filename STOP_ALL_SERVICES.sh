#!/bin/bash

PROJECT_ROOT="$(cd "$(dirname "$0")" && pwd)"
LOG_DIR="$PROJECT_ROOT/logs"

echo "=========================================="
echo "  Finance AI - 停止所有服务"
echo "=========================================="
echo ""

stop_pid_file() {
  local name=$1
  local pid_file=$2

  if [ ! -f "$pid_file" ]; then
    return
  fi

  local pid
  pid=$(cat "$pid_file")
  if kill -0 "$pid" 2>/dev/null; then
    echo "停止 $name (PID: $pid)..."
    kill "$pid" 2>/dev/null || true
    sleep 1
    if kill -0 "$pid" 2>/dev/null; then
      kill -9 "$pid" 2>/dev/null || true
    fi
  fi
  rm -f "$pid_file"
}

stop_pid_file "finance-cron" "/tmp/finance-cron.pid"
pkill -f "finance-cron/run_scheduler.py" 2>/dev/null || true

stop_pid_file "enterprise_ai_assistant" "/tmp/enterprise-ai-assistant.pid"
pkill -f "finance-agents/enterprise_ai_assistant" 2>/dev/null || true

stop_pid_file "browser-agent" "$LOG_DIR/browser-agent.pid"
stop_pid_file "browser-agent" "/tmp/browser-agent.pid"
pkill -f "finance-agents/browser-agent/service.py" 2>/dev/null || true

if [ -f /tmp/recon-workers.pids ]; then
  while IFS= read -r pid; do
    if kill -0 "$pid" 2>/dev/null; then
      echo "停止 recon-worker (PID: $pid)..."
      kill "$pid" 2>/dev/null || true
      sleep 1
      if kill -0 "$pid" 2>/dev/null; then
        kill -9 "$pid" 2>/dev/null || true
      fi
    fi
  done < /tmp/recon-workers.pids
  rm -f /tmp/recon-workers.pids
fi
pkill -f "recon_worker.py" 2>/dev/null || true

for port in 3335 8100 8200 8201 5173; do
  pid=$(lsof -ti:$port 2>/dev/null)
  if [ ! -z "$pid" ]; then
    echo "清理端口 $port (PID: $pid)..."
    kill -9 $pid 2>/dev/null || true
  fi
done

echo ""
echo "所有服务已停止"
