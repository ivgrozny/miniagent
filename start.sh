#!/usr/bin/env bash
# Запуск мини-агента в фоне + открытие страницы в браузере.
# Модель (llama-server) должен быть уже поднят — см. run_all.sh.
cd "$(dirname "$0")" || exit 1
OPEN=1
for a in "$@"; do [ "$a" = "--no-open" ] && OPEN=0; done
mkdir -p logs
if curl -s -m 2 http://127.0.0.1:8090/api/state >/dev/null 2>&1; then
  echo "агент уже запущен: http://127.0.0.1:8090/"
else
  nohup python3 agent_web.py >> logs/server.log 2>&1 &
  echo "запущен, pid $!"
  for i in 1 2 3 4 5 6 7 8 9 10; do
    sleep 0.5
    curl -s -m 1 http://127.0.0.1:8090/api/state >/dev/null 2>&1 && break
  done
  echo "http://127.0.0.1:8090/"
  echo "терминал: python3 $(dirname "$0")/chat.py"
fi
if [ "$OPEN" = "1" ]; then
  if command -v am >/dev/null 2>&1; then
    am start -a android.intent.action.VIEW -d "http://127.0.0.1:8090/" >/dev/null 2>&1 \
      && echo "открыл в браузере" || echo "открой вручную: http://127.0.0.1:8090/"
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "http://127.0.0.1:8090/" >/dev/null 2>&1 &
  else
    echo "открой вручную: http://127.0.0.1:8090/"
  fi
fi
