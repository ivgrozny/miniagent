#!/usr/bin/env bash
# Остановка агента и (по умолчанию) поднятого им llama-server.
#
#   bash stop_all.sh          остановить агента и llama (если их запускал run_all.sh)
#   bash stop_all.sh --keep-llama   остановить только агента
set -u
cd "$(dirname "$0")" || exit 1
RUN="$(pwd)/.run"
KEEP_LLAMA=0
for a in "$@"; do [ "$a" = "--keep-llama" ] && KEEP_LLAMA=1; done

stop_pidfile() {
  f="$1"; name="$2"
  [ -f "$f" ] || { echo "· $name: pid-файла нет (запускался не через run_all.sh)"; return; }
  pid=$(cat "$f" 2>/dev/null)
  if [ -n "${pid:-}" ] && kill -0 "$pid" 2>/dev/null; then
    kill "$pid" 2>/dev/null
    for i in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$pid" 2>/dev/null || break; sleep 0.3; done
    kill -0 "$pid" 2>/dev/null && kill -9 "$pid" 2>/dev/null
    echo "✓ $name остановлен (pid $pid)"
  else
    echo "· $name: процесс $pid уже не работает"
  fi
  rm -f "$f"
}

stop_pidfile "$RUN/agent.pid" "агент"
[ "$KEEP_LLAMA" = "1" ] || stop_pidfile "$RUN/llama.pid" "llama-server"
