#!/usr/bin/env bash
# Обновление мини-агента из git-репозитория без потери настроек, диалогов и файлов.
#
#   bash update.sh                обновить и перезапустить агента
#   bash update.sh --no-restart   только обновить файлы
#   bash update.sh --check        показать, есть ли обновления
set -u
cd "$(dirname "$0")" || exit 1
RESTART=1
CHECK=0
for a in "$@"; do
  case "$a" in
    --no-restart) RESTART=0 ;;
    --check) CHECK=1 ;;
    -h|--help) sed -n '2,7p' "$0"; exit 0 ;;
  esac
done

if [ ! -d .git ]; then
  echo "✗ это не git-копия — обновляться через git нечем."
  echo "  Клонируй рядом и перенеси данные (настройки, диалоги, файлы):"
  echo "    git clone https://github.com/ivgrozny/miniagent ~/miniagent-new"
  echo "    cp ~/miniagent/settings.json ~/miniagent-new/"
  echo "    cp -r ~/miniagent/sandbox ~/miniagent/sessions ~/miniagent-new/"
  echo "    bash ~/miniagent-new/stop.sh; bash ~/miniagent-new/start.sh"
  exit 1
fi

CHANGES=$(git status --porcelain | grep -v -E '(^| )update\.sh$' || true)
if [ -n "$CHANGES" ]; then
  echo "✗ в папке есть свои правки — обновление может их перетереть:"
  echo "$CHANGES" | sed 's/^/   /'
  echo "  Сохрани их (git stash) или перенеси вручную, потом повтори."
  exit 1
fi

BR=$(git rev-parse --abbrev-ref HEAD)
if [ "$BR" = "HEAD" ]; then
  echo "✗ HEAD отсоединён от ветки — вернись на main: git checkout main"
  exit 1
fi

git fetch --quiet origin || { echo "✗ нет связи с GitHub"; exit 1; }
BEHIND=$(git rev-list --count HEAD..origin/"$BR" 2>/dev/null || echo 0)
AHEAD=$(git rev-list --count origin/"$BR"..HEAD 2>/dev/null || echo 0)
echo "сейчас: $(git log -1 --format='%h %s')"
if [ "$AHEAD" != "0" ]; then
  echo "✗ локальная ветка ушла вперёд на $AHEAD коммит(ов) — разберись вручную"
  exit 1
fi
if [ "$BEHIND" = "0" ]; then
  echo "✓ уже последняя версия"
  exit 0
fi
echo "новых коммитов: $BEHIND"
if [ "$CHECK" = "1" ]; then
  echo "запусти: bash update.sh"
  exit 0
fi

# сам скрипт мог быть скачан curl’ом поверх старой копии — он не должен мешать pull
if ! git ls-files --error-unmatch update.sh >/dev/null 2>&1; then
  rm -f update.sh
fi
git checkout -- update.sh 2>/dev/null || true

git pull --ff-only --quiet || { echo "✗ git pull не прошёл — смотри git status"; exit 1; }

for f in agent_web.py chat.py ui.html files.html models.html; do
  [ -f "$f" ] || { echo "✗ после обновления нет $f — файлы неполные"; exit 1; }
done
echo "✓ файлы обновлены: $(git log -1 --format='%h %s')"

if [ "$RESTART" = "1" ]; then
  echo "перезапускаю агента (модель не трогаю)…"
  bash stop.sh >/dev/null 2>&1
  bash start.sh --no-open
fi

echo "готово. settings.json, sessions/ и sandbox/ не тронуты."
