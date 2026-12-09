# Установка с нуля: Android (Termux), Ubuntu, Windows, macOS

Пошаговая инструкция для нового устройства. Всё, что нужно — Python 3.9+, llama.cpp и файл
модели `.gguf`. Никаких pip-зависимостей.

Итог — две программы и страница в браузере:

```
llama-server (:8080)  ← модель
agent_web.py (:8090)  ← агент: чат, файлы, команды, настройки, сессии
```

Требования и выбор модели — в [README.md](README.md#технические-требования). Коротко:
2 ГБ свободной ОЗУ под модель 1B, ~1 ГБ диска, свободные порты 8080 и 8090.

| ОС | Что ставим | Как запускаем |
|---|---|---|
| Android (Termux) | `pkg`: python, curl, git, llama-cpp | `bash run_all.sh` |
| Ubuntu / Debian | apt + llama.cpp (пакет или сборка) | `bash run_all.sh` |
| Windows 10/11 | python.org + Git for Windows + zip llama.cpp | два окна PowerShell (или Git Bash) |
| macOS | brew: python, llama.cpp | `bash run_all.sh` |

---

## Шаг 1. Базовые пакеты

**Android — Termux из F-Droid (не из Play):**

```bash
pkg update -y && pkg upgrade -y
pkg install -y python curl git tar
```

Дополнительно включи доступ к памяти, если хочешь видеть файлы телефона:
`termux-setup-storage`.

**Ubuntu / Debian:**

```bash
sudo apt update
sudo apt install -y python3 curl git cmake build-essential
```

**Windows 10/11 — PowerShell:**

```powershell
winget install Python.Python.3.12
winget install Git.Git
```

Либо вручную: Python с [python.org](https://www.python.org/downloads/windows/) (галочка
«Add python.exe to PATH») и Git for Windows. `curl` в Windows 10+ уже есть (`curl.exe`).
Проверка в новом окне PowerShell: `python -V`, `git --version`.

**macOS:**

```bash
brew install python git cmake
```

Проверка везде: `python3 -V` — нужен 3.9 или новее (на Windows команда `python -V`).

---

## Шаг 2. llama.cpp (сервер модели)

**Android / Termux — вариант А, пакет (быстро):**

```bash
pkg install -y llama-cpp
llama-server --version
```

**Android / Termux — вариант Б, сборка (если пакета нет):**

```bash
pkg install -y cmake clang make
git clone https://github.com/ggml-org/llama.cpp ~/llama.cpp
cd ~/llama.cpp && cmake -B build -DLLAMA_NATIVE=ON && cmake --build build -j"$(nproc)"
ls build/bin/llama-server
```

**Ubuntu — готовый бинарь (быстро) или сборка:**

```bash
# готовый бинарь с GitHub Releases (подставь актуальный тег)
curl -L -o llama.tar.gz https://github.com/ggml-org/llama.cpp/releases/download/b13099/llama-b13099-bin-ubuntu-x64.tar.gz
tar xzf llama.tar.gz                 # распакуется в ~/llama-b13099/
cd ~/llama-b13099 && ./llama-server --version
# путь для запуска: LLAMA_BIN=~/llama-b13099/llama-server
```

```bash
# или сборка из исходников
git clone https://github.com/ggml-org/llama.cpp ~/llama.cpp
cd ~/llama.cpp && cmake -B build -DLLAMA_NATIVE=ON && cmake --build build -j"$(nproc)"
ls build/bin/llama-server
```

**Windows — готовый zip (сборка не нужна):**

1. Открой https://github.com/ggml-org/llama.cpp/releases и возьми последний релиз
   (`llama-bXXXXX-...`; сейчас, например, `b13099`).
2. Выбери архив под железо:
   - `llama-b13099-bin-win-cpu-x64.zip` — только CPU, работает всегда;
   - `llama-b13099-bin-win-vulkan-x64.zip` — видеокарта через Vulkan (AMD/Intel/NVIDIA);
   - `llama-b13099-bin-win-cuda-12.4-x64.zip` — NVIDIA (нужен драйвер CUDA);
   - `...-win-cpu-arm64.zip` — Windows на ARM (Snapdragon).
3. Распакуй архив в `C:\llama` — файлы (`llama-server.exe`, `.dll`) лежат в корне архива, поэтому
   «Извлечь всё» создаст папку с именем архива: получится
   `C:\llama\llama-b13099-bin-win-cpu-x64\llama-server.exe`. Проверь:

```powershell
cd C:\llama\llama-b13099-bin-win-cpu-x64
.\llama-server.exe --version
```

Если Windows жалуется на отсутствующие DLL — поставь
[Microsoft Visual C++ Redistributable 2015–2022 x64](https://aka.ms/vs/17/release/vc_redist.x64.exe).

**macOS:**

```bash
brew install llama.cpp
llama-server --version
```

Если бинарь не попал в PATH, при запуске укажи путь явно: `LLAMA_BIN=/путь/llama-server`.

---

## Шаг 3. Модель (.gguf)

Модель кладётся в `~/models` (на Windows — `C:\models`).

**Termux / Ubuntu / macOS:**

```bash
mkdir -p ~/models && cd ~/models
curl -L -o gemma-3-1b-it-Q4_K_M.gguf \
  "https://huggingface.co/ggml-org/gemma-3-1b-it-GGUF/resolve/main/gemma-3-1b-it-Q4_K_M.gguf"
```

**Windows (PowerShell):**

```powershell
mkdir $HOME\models -Force
curl.exe -L -o $HOME\models\gemma-3-1b-it-Q4_K_M.gguf `
  "https://huggingface.co/ggml-org/gemma-3-1b-it-GGUF/resolve/main/gemma-3-1b-it-Q4_K_M.gguf"
```

Ориентиры по размеру: Q4_K_M ≈ 4 бита на вес — 1B ≈ 0.8 ГБ, 4B ≈ 2.5 ГБ, 8B ≈ 5 ГБ.
Что выбрать под своё железо — таблица «Рекомендуемые модели» в [README.md](README.md#рекомендуемые-модели).

Проверено на `gemma-3-1b-it-Q4_K_M` (~769 МБ): на телефоне ~3 ток/с. 4B+ отвечает заметно
лучше, но на телефоне практически неюзабелен по скорости.

---

## Шаг 4. Код агента

**Вариант А — из репозитория (основной):**

```bash
git clone https://github.com/ivgrozny/miniagent ~/miniagent
```

На Windows — в PowerShell, папка `C:\miniagent`:

```powershell
git clone https://github.com/ivgrozny/miniagent C:\miniagent
```

**Вариант Б — архив с другого устройства.** На старом устройстве:

```bash
cd ~ && tar czf miniagent.tar.gz --exclude='miniagent/sandbox' --exclude='miniagent/sessions' \
  --exclude='miniagent/logs' --exclude='miniagent/.trash' --exclude='miniagent/.run' \
  --exclude='miniagent/__pycache__' miniagent
```

Перенеси `miniagent.tar.gz` на новое устройство (кабель, облако, `adb push`), затем
`cd ~ && tar xzf miniagent.tar.gz`.

**Вариант В — из скилла Hermes** (если Hermes установлен на новом устройстве):

```bash
SK=~/.hermes/skills/autonomous-ai-agents/local-llm-mini-agent
mkdir -p ~/miniagent/{sandbox,logs,sessions}
cp "$SK"/templates/agent_web.py "$SK"/templates/ui.html "$SK"/templates/files.html ~/miniagent/
cp "$SK"/scripts/{run_all.sh,stop_all.sh,client_test.py,stop_test.py,confirm_test.py,admin_test.py} ~/miniagent/
```

Должно получиться:

```
~/miniagent/
  agent_web.py   ui.html   files.html   chat.py
  run_all.sh     stop_all.sh
  settings.json  (создастся сам)
  sandbox/  sessions/  logs/
```

---

## Шаг 5. Первый запуск

### Termux, Ubuntu, macOS

```bash
bash ~/miniagent/run_all.sh --check   # проверка условий, ничего не запускает
bash ~/miniagent/run_all.sh           # запуск llama + агента, откроет браузер
```

Скрипт сам:
1. проверяет python3, curl, llama-server и наличие `.gguf`;
2. поднимает `llama-server` на 127.0.0.1:8080 (если уже работает — не трогает);
3. ждёт готовности сервера до 180 с (загрузка модели);
4. поднимает агента на 127.0.0.1:8090 и ждёт `/api/state`;
5. прописывает в настройки ту модель, которую реально отдаёт сервер;
6. печатает адреса и открывает страницу.

Если llama-server лежит не в PATH — `LLAMA_BIN=/путь/llama-server bash run_all.sh`.
Полезные переменные:

```bash
CTX=32768 PARALLEL=1 THREADS=4 bash run_all.sh      # меньше контекста → быстрее
MODEL_FILE=~/models/qwen.gguf bash run_all.sh       # конкретная модель
AGENT_PORT=8091 LLAMA_PORT=8081 bash run_all.sh     # другие порты
bash run_all.sh --no-open                           # не открывать браузер
```

Окно запроса у llama.cpp = `CTX / PARALLEL`. При `PARALLEL=1` окно равно `CTX` целиком.

### Windows — два окна PowerShell

`run_all.sh` — bash-скрипт, на Windows проще запустить две команды руками.

Окно 1 — модель (не закрывать):

```powershell
cd C:\llama\llama-b13099-bin-win-cpu-x64
.\llama-server.exe -m C:\models\gemma-3-1b-it-Q4_K_M.gguf -c 65536 --parallel 1 `
  --threads 8 --host 127.0.0.1 --port 8080
```

Ждём строку вида `server is listening on http://127.0.0.1:8080` (первый запуск — до минуты).

Окно 2 — агент:

```powershell
cd C:\miniagent
python agent_web.py
```

Открой http://127.0.0.1:8090/. Агент по умолчанию ходит на `http://127.0.0.1:8080/v1`,
модель подставит сам из `/v1/models` (иначе впиши имя в ⚙).

Если хочется один скрипт — запусти `run_all.sh` из Git Bash (он ставится вместе с Git):

```bash
cd /c/miniagent
LLAMA_BIN=/c/llama/llama-b13099-bin-win-cpu-x64/llama-server.exe bash run_all.sh
```

`bash` из Git for Windows — не полноценный Linux: `nproc` может отсутствовать (скрипт возьмёт
4 потока), поэтому `THREADS` лучше задать вручную.
`--host 127.0.0.1` важен: агент и модель не должны быть видны в локальной сети.

### Обновление

```bash
cd ~/miniagent
bash update.sh --check   # есть ли новые коммиты
bash update.sh           # git pull + перезапуск агента (модель не трогает)
```

Если ставил не через git (архив, шаблоны скилла) — клонируй рядом и перенеси
`settings.json`, `sandbox/`, `sessions/`; подробности в README, раздел «Обновление».

### Остановка

```bash
bash ~/miniagent/stop_all.sh               # агент и llama (если их запускал run_all.sh)
bash ~/miniagent/stop_all.sh --keep-llama  # только агент
```

На Windows — Ctrl+C в обоих окнах PowerShell.

---

## Шаг 6. Проверка, что всё работает

Один запрос — один запуск (из папки агента):

```bash
cd ~/miniagent
python3 client_test.py "Что лежит в папке?"                       # → «В папке: …»
python3 client_test.py "Создай файл тест.txt с текстом: привет"    # → «Готово: записано …»
python3 client_test.py "Сколько строк в файле тест.txt?"           # → «строк: 1»
python3 client_test.py "Создай папку Пробы и файл а.txt с текстом: раз"   # папка + файл внутри
python3 client_test.py "Выполни команду ls -la"                    # → «Команда выполнена (exit=0)»
python3 client_test.py "Привет! Что ты умеешь?"                    # обычный ответ
python3 admin_test.py                                             # 18 автопроверок файлов и сессий
```

На Windows те же команды с `python` вместо `python3`.
Ожидаемо: `ИТОГО: PASS 18, FAIL 0`.

В интерфейсе проверь: индикатор контекста внизу показывает проценты, 📁 открывает файлы,
🕘 — историю сессий.

---

## Шаг 7. Настройки

Иконка ⚙ в шапке (или файл `settings.json` в папке агента):

| поле | что делает |
|---|---|
| модель, адрес сервера | что и куда слать (список моделей — из `/v1/models`) |
| помнить сообщений диалога | контекст между запросами (`dialog_turns`, 0 = каждый запрос сам по себе) |
| помнить шагов | сколько результатов инструментов в промпте |
| контекст, токенов | бюджет промпта (`context_tokens`) |
| окно контекста модели | 0 = авто (`/props` → `/v1/models`) |
| максимум токенов на ответ | `answer_tokens`; на 3 ток/с 700 ≈ 4 минуты |
| таймаут команд, вывод инструмента | лимиты для `run_cmd` |
| логировать каждый шаг | jsonl в `logs/` для отладки |
| подтверждать любую команду | даже из белого списка |
| системный промпт | свой текст вместо встроенного; пусто — встроенный |

Страница `/models` (кнопка 🤗) ищет `.gguf` на HuggingFace с фильтром по размеру и качает
выбранный файл в `~/models`; после загрузки модель можно сразу включить кнопкой «Запустить».

---

## Шаг 8. Автозапуск (по желанию)

**Android — Termux:Boot (F-Droid), запустить приложение один раз:**

```bash
mkdir -p ~/.termux/boot
cat > ~/.termux/boot/miniagent.sh <<'EOF'
#!/data/data/com.termux/files/usr/bin/sh
termux-wake-lock
sleep 5
cd "$HOME/miniagent" && bash run_all.sh --no-open >> logs/boot.log 2>&1
EOF
chmod +x ~/.termux/boot/miniagent.sh
```

**Ubuntu — systemd (пользовательский сервис):**

```bash
mkdir -p ~/.config/systemd/user
cat > ~/.config/systemd/user/miniagent.service <<'EOF'
[Unit]
Description=miniagent (llama-server + agent)
After=network.target

[Service]
WorkingDirectory=%h/miniagent
ExecStart=/usr/bin/bash %h/miniagent/run_all.sh --no-open
Restart=on-failure

[Install]
WantedBy=default.target
EOF
systemctl --user daemon-reload
systemctl --user enable --now miniagent.service
loginctl enable-linger "$USER"     # чтобы работало без входа в систему
```

**Windows — ярлык в автозагрузке.** Создай `miniagent.bat`:

```bat
@echo off
cd /d C:\llama\llama-b13099-bin-win-cpu-x64
start "" /min llama-server.exe -m C:\models\gemma-3-1b-it-Q4_K_M.gguf -c 65536 --parallel 1 --host 127.0.0.1 --port 8080
timeout /t 25 /nobreak >nul
cd /d C:\miniagent
start "" /min pythonw agent_web.py
```

и положи его в `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup`
(Win+R → `shell:startup`).

**macOS — LaunchAgent:** по аналогии с systemd, `~/Library/LaunchAgents/ru.miniagent.plist`
с `ProgramArguments` = `/bin/bash ~/miniagent/run_all.sh --no-open`. Проще — запускать
`run_all.sh` вручную из терминала.

---

## Шаг 9. Если что-то не так

| симптом | причина и что делать |
|---|---|
| `Address already in use` | порт занят: `bash stop_all.sh` или задай `AGENT_PORT=8091 LLAMA_PORT=8081` |
| `✗ нет модели` | положи `.gguf` в `~/models` или задай `MODEL_FILE=/путь/файл.gguf` |
| `✗ нет llama-server` | `pkg install llama-cpp` (Termux), `brew install llama.cpp` (macOS), zip с Releases (Windows); либо собери и задай `LLAMA_BIN=` |
| llama поднимается, но «не отвечает» | смотри `logs/llama.log`: мало RAM, битый файл модели, несовместимый квант |
| страница открылась, ответы не идут | проверь адрес сервера в ⚙ (должен быть `http://127.0.0.1:8080/v1`) |
| очень медленно | `CTX=16384`, `THREADS=$(nproc)`, модель поменьше (1B вместо 4B) |
| «недопустимый путь» | агент работает только внутри `sandbox/` — это защита, а не баг |
| кириллица в именах файлов | поддерживается; если ломается — проверь локаль `LANG=ru_RU.UTF-8` / `en_US.UTF-8` |
| «поток прерван» | обнови страницу; если повторяется — `logs/agent.log` и `logs/*.jsonl` |
| не открывается 127.0.0.1:8090 | `curl -s http://127.0.0.1:8090/api/state` — если пусто, агент не поднялся |
| Windows: `python` не является внутренней командой | Python не в PATH: переустанови с галочкой «Add to PATH» или используй `py` |
| Windows: `llama-server.exe` не стартует, «не найден DLL» | распакуй архив целиком (dll рядом) + VC++ Redistributable x64 |
| Windows: путь с пробелами/кириллицей | бери путь в кавычки: `-m "C:\models\моя модель.gguf"` |
| macOS: `xcrun: error` при сборке | `xcode-select --install`, затем повтори `cmake` |
| Windows/Ubuntu: страница не открылась сама | открой http://127.0.0.1:8090/ вручную |

Логи: `miniagent/logs/agent.log`, `miniagent/logs/llama.log`, `miniagent/logs/run-ГГГГ-ММ-ДД.jsonl`.

---

## Шаг 10. Бэкап и перенос

Код и настройки (без моделей и мусора):

```bash
cd ~ && tar czf miniagent-backup-$(date +%F).tar.gz --exclude='miniagent/sandbox' \
  --exclude='miniagent/logs' --exclude='miniagent/.trash' --exclude='miniagent/.run' \
  --exclude='miniagent/__pycache__' miniagent
```

Windows (PowerShell):

```powershell
Compress-Archive -Path C:\miniagent -DestinationPath C:\miniagent-backup.zip `
  -CompressionLevel Optimal
```

Сессии диалогов лежат в `sessions/*.json` — скопируй папку, чтобы перенести историю.
Модель переносить не обязательно: скачай заново на новом устройстве.

---

## Альтернатива llama.cpp

Агент работает с любым OpenAI-совместимым сервером. Например с Ollama
(Windows/macOS/Linux, `winget install Ollama.Ollama` или с ollama.com):

```bash
ollama serve          # слушает 11434
ollama pull qwen3:4b
```

Затем в ⚙ укажи адрес `http://127.0.0.1:11434/v1` и модель `qwen3:4b`.
`run_all.sh` в этом случае не нужен — запускай только `python3 agent_web.py`
(Windows: `python agent_web.py`).
