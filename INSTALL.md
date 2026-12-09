# Установка мини-агента с нуля

Пошаговая инструкция для нового устройства: Android (Termux) или Linux.
Всё, что нужно — Python 3.9+, llama.cpp и файл модели `.gguf`. Никаких pip-зависимостей.

Итог: две программы и одна страница в браузере.

```
llama-server (:8080)  ← модель
agent_web.py (:8090)  ← агент: чат, файлы, команды, настройки, сессии
```

---

## Шаг 1. Базовые пакеты

**Android (Termux из F-Droid, не из Play):**

```bash
pkg update -y && pkg upgrade -y
pkg install -y python curl git tar
```

**Linux (Debian/Ubuntu):**

```bash
sudo apt update
sudo apt install -y python3 curl git cmake build-essential
```

Проверка: `python3 -V` — нужен 3.9 или новее.

---

## Шаг 2. llama.cpp (сервер модели)

**Вариант А — пакет (быстро, Termux):**

```bash
pkg search llama
pkg install -y llama-cpp      # если пакет есть в репозитории
llama-server --version
```

**Вариант Б — сборка из исходников (если пакета нет; так же годится для Linux):**

```bash
git clone https://github.com/ggml-org/llama.cpp ~/llama.cpp
cd ~/llama.cpp
cmake -B build -DLLAMA_NATIVE=ON
cmake --build build -j"$(nproc)"
ls build/bin/llama-server
```

Если бинарь не попал в PATH, укажи путь явно при запуске: `LLAMA_BIN=~/llama.cpp/build/bin/llama-server`.

---

## Шаг 3. Модель (.gguf)

```bash
mkdir -p ~/models && cd ~/models
# пример: любая instruct-модель в GGUF; подставь свой репозиторий и файл
curl -L -o model.gguf "https://huggingface.co/ggml-org/gemma-3-1b-it-GGUF/resolve/main/gemma-3-1b-it-Q4_K_M.gguf"
```

Или через huggingface-cli: `huggingface-cli download <repo> <file.gguf> --local-dir ~/models`.

Ориентиры по размеру: Q4_K_M ≈ 4 бита на вес. 1B ≈ 0.8 ГБ, 4B ≈ 2.5 ГБ, 8B ≈ 5 ГБ.
Проверено на `gemma-3-1b-it-Q4_K_M` (~769 МБ): на телефоне ~3 ток/с.
Модель 4B+ отвечает заметно лучше, но и считает медленнее — агенту это важнее, чем размер.

---

## Шаг 4. Файлы агента

**Вариант А — архив с другого устройства.** На старом устройстве:

```bash
cd ~ && tar czf miniagent.tar.gz --exclude='miniagent/sandbox' --exclude='miniagent/sessions' \
  --exclude='miniagent/logs' --exclude='miniagent/.trash' --exclude='miniagent/.run' \
  --exclude='miniagent/__pycache__' miniagent
```

Перенеси `miniagent.tar.gz` на новое устройство (кабель, облако, `adb push`), затем:

```bash
cd ~ && tar xzf miniagent.tar.gz && ls miniagent
```

**Вариант Б — из скилла Hermes** (если Hermes установлен на новом устройстве):

```bash
SK=~/.hermes/skills/autonomous-ai-agents/local-llm-mini-agent
mkdir -p ~/miniagent/{sandbox,logs,sessions}
cp "$SK"/templates/agent_web.py "$SK"/templates/ui.html "$SK"/templates/files.html ~/miniagent/
cp "$SK"/scripts/{run_all.sh,stop_all.sh,client_test.py,stop_test.py,confirm_test.py,admin_test.py} ~/miniagent/
```

Должно получиться:

```
~/miniagent/
  agent_web.py   ui.html   files.html
  run_all.sh     stop_all.sh
  settings.json  (создастся сам)
  sandbox/  sessions/  logs/
```

---

## Шаг 5. Первый запуск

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

Адрес: **http://127.0.0.1:8090/** (файлы: `/files`).

Полезные переменные:

```bash
CTX=32768 PARALLEL=1 THREADS=4 bash run_all.sh      # меньше контекста → быстрее
MODEL_FILE=~/models/qwen.gguf bash run_all.sh       # конкретная модель
AGENT_PORT=8091 LLAMA_PORT=8081 bash run_all.sh     # другие порты
bash run_all.sh --no-open                           # не открывать браузер
```

Окно запроса у llama.cpp = `CTX / PARALLEL`. При `PARALLEL=1` окно равно `CTX` целиком.

Остановка:

```bash
bash ~/miniagent/stop_all.sh               # агент и llama (если их запускал run_all.sh)
bash ~/miniagent/stop_all.sh --keep-llama  # только агент
```

---

## Шаг 6. Проверка, что всё работает

В браузере или из терминала (по одному запросу):

```bash
cd ~/miniagent
python3 client_test.py "Что лежит в папке?"                       # → «В папке: …»
python3 client_test.py "Создай файл тест.txt с текстом: привет"    # → «Готово: записано …»
python3 client_test.py "Сколько строк в файле тест.txt?"           # → «В строк: 1.»
python3 client_test.py "Создай папку Пробы и файл а.txt с текстом: раз"   # папка + файл внутри
python3 client_test.py "Выполни команду ls -la"                    # → «Команда выполнена (exit=0)»
python3 client_test.py "Привет! Что ты умеешь?"                    # обычный ответ
python3 admin_test.py                                             # 18 автопроверок файлов и сессий
```

Ожидаемо: `ИТОГО: PASS 18, FAIL 0`.

В интерфейсе проверь: индикатор контекста внизу показывает проценты, 📁 открывает файлы,
🕘 — историю сессий.

---

## Шаг 7. Настройки

Иконка ⚙ в шапке (или файл `~/miniagent/settings.json`):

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

---

## Шаг 8. Автозапуск (Android, по желанию)

Нужно приложение **Termux:Boot** (F-Droid), запустить его один раз.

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

---

## Шаг 9. Если что-то не так

| симптом | причина и что делать |
|---|---|
| `Address already in use` | порт занят: `bash stop_all.sh` или задай `AGENT_PORT=8091 LLAMA_PORT=8081` |
| `✗ нет модели` | положи `.gguf` в `~/models` или задай `MODEL_FILE=/путь/файл.gguf` |
| `✗ нет llama-server` | `pkg install llama-cpp` либо собери (шаг 2) и задай `LLAMA_BIN=` |
| llama поднимается, но «не отвечает» | смотри `logs/llama.log`: мало RAM, битый файл модели, несовместимый квант |
| страница открылась, ответы не идут | проверь адрес сервера в ⚙ (должен быть `http://127.0.0.1:8080/v1`) |
| очень медленно | `CTX=16384`, `THREADS=$(nproc)`, модель поменьше (1B вместо 4B) |
| «недопустимый путь» | агент работает только внутри `~/miniagent/sandbox` — это защита, а не баг |
| кириллица в именах файлов | поддерживается; если что-то ломается — проверь локаль `LANG=ru_RU.UTF-8` / `en_US.UTF-8` |
| «поток прерван» | обнови страницу; если повторяется — `logs/agent.log` и `logs/*.jsonl` |
| не открывается 127.0.0.1:8090 | `curl -s http://127.0.0.1:8090/api/state` — если пусто, агент не поднялся |

Логи: `~/miniagent/logs/agent.log`, `~/miniagent/logs/llama.log`, `~/miniagent/logs/run-ГГГГ-ММ-ДД.jsonl`.

---

## Шаг 10. Бэкап и перенос

Код и настройки (без моделей и мусора):

```bash
cd ~ && tar czf miniagent-backup-$(date +%F).tar.gz --exclude='miniagent/sandbox' \
  --exclude='miniagent/logs' --exclude='miniagent/.trash' --exclude='miniagent/.run' \
  --exclude='miniagent/__pycache__' miniagent
```

Сессии диалогов лежат в `~/miniagent/sessions/*.json` — скопируй папку, чтобы перенести историю.
Модель переносить не обязательно: скачай заново на новом устройстве.

---

## Альтернатива llama.cpp

Агент работает с любым OpenAI-совместимым сервером. Например с Ollama:

```bash
ollama serve          # слушает 11434
ollama pull qwen3:4b
```

Затем в ⚙ укажи адрес `http://127.0.0.1:11434/v1` и модель `qwen3:4b`.
`run_all.sh` в этом случае не нужен — запускай только `python3 agent_web.py`.
