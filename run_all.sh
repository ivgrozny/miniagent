#!/usr/bin/env bash
# Единый запуск: llama-server (если ещё не работает) + веб-агент.
#
#   bash run_all.sh            запустить всё и открыть страницу
#   bash run_all.sh --check    только проверить условия, ничего не запускать
#   bash run_all.sh --no-open  запустить без открытия браузера
#
# Переменные (необязательно):
#   MODEL_FILE=~/models/x.gguf   путь к модели (по умолчанию первый *.gguf в ~/models)
#   MODEL_DIR=~/models           где искать модели
#   CTX=65536                    размер контекста сервера
#   PARALLEL=1                   слотов; окно запроса = CTX / PARALLEL
#   THREADS=                     потоков CPU (по умолчанию nproc)
#   LLAMA_PORT=8080  AGENT_PORT=8090
#   LLAMA_BIN=/path/llama-server
set -u

cd "$(dirname "$0")" || exit 1
HERE=$(pwd)
RUN="$HERE/.run"
LOGS="$HERE/logs"
mkdir -p "$RUN" "$LOGS" "$HERE/sandbox" "$HERE/sessions"

CHECK=0
OPEN=1
for a in "$@"; do
  case "$a" in
    --check) CHECK=1 ;;
    --no-open) OPEN=0 ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
  esac
done

MODEL_DIR="${MODEL_DIR:-$HOME/models}"
LLAMA_PORT="${LLAMA_PORT:-8080}"
AGENT_PORT="${AGENT_PORT:-8090}"
CTX="${CTX:-65536}"
PARALLEL="${PARALLEL:-1}"
THREADS="${THREADS:-$( (nproc 2>/dev/null || echo 4) )}"
LLAMA_BIN="${LLAMA_BIN:-$(command -v llama-server 2>/dev/null || true)}"
if [ -z "${MODEL_FILE:-}" ]; then
  MODEL_FILE=$(ls -1 "$MODEL_DIR"/*.gguf 2>/dev/null | head -1 || true)
fi

ok=1
say() { printf '%b\n' "$*"; }
fail() { printf '✗ %b\n' "$*"; ok=0; }

say "=== проверка условий ==="
command -v python3 >/dev/null 2>&1 && say "✓ python3: $(python3 -V 2>&1)" || fail "нет python3 (pkg install python)"
command -v curl >/dev/null 2>&1 && say "✓ curl" || fail "нет curl (pkg install curl)"
if [ -n "$LLAMA_BIN" ] && [ -x "$LLAMA_BIN" ]; then
  say "✓ llama-server: $LLAMA_BIN"
else
  fail "нет llama-server (pkg install llama-cpp; см. INSTALL.md)"
fi
if [ -n "$MODEL_FILE" ] && [ -f "$MODEL_FILE" ]; then
  say "✓ модель: $MODEL_FILE ($(du -h "$MODEL_FILE" | cut -f1))"
else
  fail "нет модели: положи .gguf в $MODEL_DIR или задай MODEL_FILE=/путь/модель.gguf"
fi
[ -f "$HERE/agent_web.py" ] && [ -f "$HERE/ui.html" ] && say "✓ файлы агента на месте" \
  || fail "нет agent_web.py / ui.html в $HERE"

if [ "$CHECK" = "1" ]; then
  [ "$ok" = "1" ] && { say "\nвсё готово, можно запускать: bash run_all.sh"; exit 0; }
  say "\nчего-то не хватает — см. INSTALL.md"; exit 1
fi
[ "$ok" = "1" ] || { say "\nзапуск отменён: сначала устрани ошибки выше"; exit 1; }

# ---------- llama-server ----------
llama_up() { curl -s -m 2 -o /dev/null "http://127.0.0.1:$LLAMA_PORT/v1/models"; }
agent_up() { curl -s -m 2 -o /dev/null "http://127.0.0.1:$AGENT_PORT/api/state"; }

say "\n=== llama-server ==="
if llama_up; then
  say "уже работает на :$LLAMA_PORT — не трогаю"
else
  say "запускаю $LLAMA_BIN (ctx=$CTX, slots=$PARALLEL, threads=$THREADS)"
  nohup "$LLAMA_BIN" -m "$MODEL_FILE" -c "$CTX" --parallel "$PARALLEL" \
        --threads "$THREADS" --host 127.0.0.1 --port "$LLAMA_PORT" \
        >> "$LOGS/llama.log" 2>&1 &
  echo $! > "$RUN/llama.pid"
  for i in $(seq 1 180); do
    llama_up && break
    sleep 1
  done
  if llama_up; then
    say "✓ поднялся за ${i}s"
  else
    say "✗ не отвечает. Последние строки $LOGS/llama.log:"
    tail -20 "$LOGS/llama.log" 2>/dev/null
    exit 1
  fi
fi

# ---------- агент ----------
say "\n=== агент ==="
if agent_up; then
  say "уже работает на :$AGENT_PORT"
else
  AGENT_PORT="$AGENT_PORT" AGENT_BASE="http://127.0.0.1:$LLAMA_PORT/v1" \
    nohup python3 "$HERE/agent_web.py" >> "$LOGS/agent.log" 2>&1 &
  echo $! > "$RUN/agent.pid"
  for i in $(seq 1 30); do
    agent_up && break
    sleep 1
  done
  if agent_up; then
    say "✓ поднялся за ${i}s"
  else
    say "✗ агент не отвечает. Последние строки $LOGS/agent.log:"
    tail -20 "$LOGS/agent.log" 2>/dev/null
    exit 1
  fi
fi

# ---------- модель в настройках = та, что реально отдаёт сервер ----------
MID=$(curl -s -m 5 "http://127.0.0.1:$LLAMA_PORT/v1/models" | python3 -c \
  "import json,sys
try:
    d=json.load(sys.stdin); it=(d.get('data') or d.get('models') or [{}])[0]
    print(it.get('id') or it.get('model') or it.get('name') or '')
except Exception:
    print('')" 2>/dev/null)
if [ -n "$MID" ]; then
  curl -s -m 5 -X POST "http://127.0.0.1:$AGENT_PORT/api/config" \
       -H 'Content-Type: application/json' -d "{\"model\":\"$MID\"}" >/dev/null 2>&1 \
    && say "модель в настройках: $MID"
fi

# ---------- итог ----------
URL="http://127.0.0.1:$AGENT_PORT/"
say ""
say "──────────────────────────────────────────"
say "  агент:  $URL"
say "  файлы:  ${URL}files"
say "  логи:   $LOGS/agent.log, $LOGS/llama.log"
say "  стоп:   bash stop_all.sh"
say "──────────────────────────────────────────"

if [ "$OPEN" = "1" ]; then
  if command -v am >/dev/null 2>&1; then
    am start -a android.intent.action.VIEW -d "$URL" >/dev/null 2>&1 && say "открыл в браузере"
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$URL" >/dev/null 2>&1 &
  else
    say "открой вручную: $URL"
  fi
fi
