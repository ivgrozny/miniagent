#!/usr/bin/env bash
# Останавливает мини-агент (agent_web.py), не задевая другие процессы.
pids=""
for p in /proc/[0-9]*; do
  pid=${p#/proc/}
  [ "$pid" = "$$" ] && continue
  cmd=$(tr '\0' ' ' < "$p/cmdline" 2>/dev/null)
  case "$cmd" in
    *agent_web.py*)
      case "$cmd" in
        *"bash -c"*|*stop.sh*|*chmod*|*py_compile*) ;;   # не трогаем оболочки и утилиты
        *) pids="$pids $pid" ;;
      esac
      ;;
  esac
done
if [ -z "$pids" ]; then
  echo "агент не запущен"
else
  echo "останавливаю:$pids"
  kill $pids 2>/dev/null
  sleep 1
fi
