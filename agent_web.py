#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Мини-агент для локальной LLM (llama.cpp, OpenAI-совместимый API).
Веб-интерфейс, только stdlib. Запуск: python3 ~/miniagent/agent_web.py
Страница: http://127.0.0.1:8090/   Настройки: иконка ⚙ в шапке.
"""
import json
import mimetypes
import os
import queue
import re
import shlex
import shutil
import subprocess
import threading
import time
import traceback
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, urlencode, quote

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS_PATH = os.path.join(HERE, "settings.json")
UI_PATH = os.path.join(HERE, "ui.html")
FILES_UI_PATH = os.path.join(HERE, "files.html")
MODELS_UI_PATH = os.path.join(HERE, "models.html")
TRASH = os.path.join(HERE, ".trash")
SANDBOX = os.path.realpath(os.environ.get("AGENT_SANDBOX", os.path.join(HERE, "sandbox")))
LOGDIR = os.path.join(HERE, "logs")
PORT = int(os.environ.get("AGENT_PORT", "8090"))

DEFAULTS = {
    "model": os.environ.get("AGENT_MODEL", "gemma-3-1b-it-Q4_K_M.gguf"),
    "base_url": os.environ.get("AGENT_BASE", "http://127.0.0.1:8080/v1"),
    "history_turns": 4,        # сколько результатов инструментов держим в контексте
    "history_item_chars": 1200,
    "context_tokens": 8192,    # бюджет промпта, токенов
    "max_steps": 3,            # максимум действий на один запрос
    "temperature": 0.3,
    "cmd_timeout": 20,
    "output_chars": 1500,
    "debug_log": True,         # писать jsonl каждого шага
    "confirm_all": False,      # подтверждать даже команды из белого списка
    "dialog_turns": 6,         # сколько сообщений диалога помнить между запросами
    "answer_tokens": 700,      # максимум токенов на ответ/содержимое файла
    "window_tokens": 0,        # окно контекста модели; 0 = определить автоматически
    "auto_actions": True,      # быстрые файловые правила (создай/прочитай/выполни) без кликов
    "disable_thinking": True,  # не тратить токены на reasoning (Qwen3.5: enable_thinking=false)
    "llama_ctx": 65536,        # контекст llama-server при переключении модели
    "short_system": False,     # короткий системный промпт (авто для моделей < 400 МБ)
    "system_prompt": "",       # свой системный промпт; пусто = встроенный
}

ALLOWLIST = {
    "ls", "cat", "head", "tail", "wc", "grep", "find", "date", "echo",
    "pwd", "du", "file", "sort", "uniq", "stat", "python3",
}

PY_LANGS = {"python", "py", "python3"}
SH_LANGS = {"bash", "sh", "shell", "zsh"}


# ---------- настройки ----------

def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        for k, v in data.items():
            if k in DEFAULTS:
                s[k] = v
    except Exception:
        pass
    return s


def save_settings(new):
    cur = load_settings()
    for k, v in (new or {}).items():
        if k not in DEFAULTS:
            continue
        try:
            if isinstance(DEFAULTS[k], bool):
                cur[k] = bool(v)
            elif isinstance(DEFAULTS[k], int):
                cur[k] = int(float(v))
            elif isinstance(DEFAULTS[k], float):
                cur[k] = float(v)
            else:
                cur[k] = str(v).strip()
        except Exception:
            continue
    # границы
    cur["max_steps"] = max(1, min(8, cur["max_steps"]))
    cur["history_turns"] = max(0, min(20, cur["history_turns"]))
    cur["context_tokens"] = max(1000, min(128000, cur["context_tokens"]))
    cur["temperature"] = max(0.0, min(1.5, cur["temperature"]))
    cur["cmd_timeout"] = max(3, min(300, cur["cmd_timeout"]))
    cur["output_chars"] = max(200, min(50000, cur["output_chars"]))
    cur["system_prompt"] = (cur.get("system_prompt") or "")[:8000]
    with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
        json.dump(cur, f, ensure_ascii=False, indent=2)
    return cur


S = load_settings()

# ---- сессии (диалоги на диске) ----
SESS_DIR = os.path.join(HERE, "sessions")
SESSION = {"id": None}
CONV = []
CONV_LOCK = threading.Lock()


def sess_file(sid):
    if not re.fullmatch(r"[\w\-]+", sid or ""):
        return None
    return os.path.join(SESS_DIR, sid + ".json")


def sess_new(clear=True):
    os.makedirs(SESS_DIR, exist_ok=True)
    sid = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
    if clear:
        with CONV_LOCK:
            CONV.clear()
        thread_clear()          # новый чат — новая нить задачи
        pending_clear()
    SESSION["id"] = sid
    SESSION["created"] = int(time.time())
    sess_save()
    return sid


def sess_save():
    sid = SESSION.get("id")
    path = sess_file(sid) if sid else None
    if not path:
        return
    with CONV_LOCK:
        msgs = list(CONV)
    title = ""
    for m in msgs:
        if m.get("role") == "user" and (m.get("text") or "").strip():
            title = m["text"].strip().replace("\n", " ")[:70]
            break
    data = {"id": sid, "title": title or "новая сессия",
            "created": SESSION.get("created") or int(time.time()),
            "updated": int(time.time()), "messages": msgs}
    SESSION.setdefault("created", data["created"])
    try:
        os.makedirs(SESS_DIR, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    except OSError:
        pass


def sess_list():
    items = []
    if not os.path.isdir(SESS_DIR):
        return items
    for name in os.listdir(SESS_DIR):
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(SESS_DIR, name), "r", encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        items.append({"id": d.get("id") or name[:-5], "title": d.get("title") or "без названия",
                      "updated": d.get("updated", 0), "count": len(d.get("messages") or [])})
    items.sort(key=lambda x: x.get("updated") or 0, reverse=True)
    return items[:200]


def sess_open(sid):
    path = sess_file(sid)
    if not path or not os.path.isfile(path):
        return {"ok": False, "error": "сессии нет"}
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError) as e:
        return {"ok": False, "error": str(e)}
    with CONV_LOCK:
        CONV[:] = [m for m in (d.get("messages") or []) if isinstance(m, dict)]
    thread_clear()          # нить задачи у каждой сессии своя
    pending_clear()
    SESSION["id"] = d.get("id") or sid
    SESSION["created"] = d.get("created") or int(time.time())
    return {"ok": True, "id": SESSION["id"], "messages": list(CONV)}


def sess_delete(sid):
    path = sess_file(sid)
    if not path:
        return {"ok": False, "error": "плохой id"}
    try:
        if os.path.isfile(path):
            os.remove(path)
    except OSError as e:
        return {"ok": False, "error": str(e)}
    if SESSION.get("id") == sid:
        SESSION["id"] = None
        with CONV_LOCK:
            CONV.clear()
    return {"ok": True}


def sess_clear(sid):
    path = sess_file(sid)
    if not path or not os.path.isfile(path):
        return {"ok": False, "error": "сессии нет"}
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        d["messages"] = []
        d["updated"] = int(time.time())
        with open(path, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
    except (OSError, ValueError) as e:
        return {"ok": False, "error": str(e)}
    if SESSION.get("id") == sid:
        with CONV_LOCK:
            CONV.clear()
        thread_clear()
        pending_clear()
    return {"ok": True}


def conv_snapshot():
    with CONV_LOCK:
        return list(CONV)


def conv_append(role, text):
    text = (text or "").strip()
    if not text:
        return
    with CONV_LOCK:
        CONV.append({"role": role, "text": text[:4000], "ts": int(time.time())})
    if not SESSION.get("id"):
        sess_new(clear=False)   # не терять первое сообщение новой сессии
    sess_save()


def conv_append_bot_merge(text):
    """Дописать продолжение к последнему ответу ассистента, а не новым сообщением.

    Так история на сервере совпадает с тем, что видно в интерфейсе после склейки.
    """
    text = (text or "").strip()
    if not text:
        return
    with CONV_LOCK:
        for m in reversed(CONV):
            if m.get("role") == "bot":
                m["text"] = ((m.get("text") or "") + "\n" + text)[:20000]
                break
        else:
            CONV.append({"role": "bot", "text": text[:20000], "ts": int(time.time())})
    sess_save()


def conv_reset():
    with CONV_LOCK:
        CONV.clear()
    thread_clear()
    pending_clear()
    sess_save()


def last_bot_text(prior):
    for m in reversed(prior or []):
        if m.get("role") == "bot" and (m.get("text") or "").strip():
            return m["text"].strip()
    return ""


# ---- нить задачи: «сделай», «создай то, что просил», «используй index.html» ----
# 1B не удерживает задачу в голове, поэтому продолжатели помним детерминированно:
# THREAD — последняя явная рабочая задача сессии, PENDING — задача, ждущая уточнения.

THREAD = {"task": "", "sid": None, "ts": 0.0}
PENDING = {"task": "", "sid": None, "wait": ""}
TASK_LOCK = threading.Lock()

_AFFIRM_RE = re.compile(
    r"^\s*(?:ну\s+)?(?:да|ага|ок|ok|окей|конечно|хорошо|давай|так|можешь|продолжай|поехали)\b|"
    r"\bто,? что (?:я )?просил\b|\bсам[аи]?\s+(?:сделай|создай|напиши)\b|"
    r"\bсделай (?:это|сам)\b|\bсоздай (?:это|сам)\b",
    re.IGNORECASE,
)
_ACTION_VERB_RE = re.compile(
    r"(?:созда|сдела|напиш|сохран|запиш|добав|сгенерир|сверста|"
    r"\bcreate|\bmake|\bwrite|\badd|\bbuild|\bgenerate|\bsave)\w*",
    re.IGNORECASE,
)
_FILE_REF_RE = re.compile(
    r"файл|папк|каталог|директори|страниц|лендинг|сайт|\bhtml\b|\.\w{1,6}\b|"
    r"\b(?:file|page|html|landing|site|website)\b",
    re.IGNORECASE,
)


def is_page_task(t):
    return bool(re.search(
        r"лендинг|landing|\bhtml\b|\bвеб[\s-]?страниц|страниц\w*\s*(?:сайт|html)|"
        r"\bсайт|\bwebsite\b|\bwebpage\b|\bpage\b|\bsite\b",
        (t or "").lower()))


def is_affirmation(q):
    return bool(_AFFIRM_RE.search((q or "").strip()[:140]))


def is_bare_filename(q):
    """«index.html» или «можно использовать index.html» — ответ на просьбу об имени."""
    q = (q or "").strip()
    if not q or len(q) > 140:
        return False
    if not extract_path(q):
        return False
    words = re.sub(r"[^\w\s.\-]", " ", q).split()
    return len(words) <= 5


def _sid_match(d):
    return bool(d.get("sid")) and d["sid"] == SESSION.get("id")


def thread_set(task):
    with TASK_LOCK:
        THREAD.update({"task": (task or "").strip()[:4000], "sid": SESSION.get("id"),
                       "ts": time.time()})


def thread_get():
    with TASK_LOCK:
        return THREAD["task"] if _sid_match(THREAD) else ""


def thread_clear():
    with TASK_LOCK:
        THREAD.update({"task": "", "sid": None, "ts": 0.0})


def pending_set(task, wait=""):
    with TASK_LOCK:
        PENDING.update({"task": (task or "").strip()[:4000], "sid": SESSION.get("id"),
                        "wait": wait})


def pending_get():
    with TASK_LOCK:
        return dict(PENDING) if _sid_match(PENDING) and PENDING["task"] else None


def pending_clear():
    with TASK_LOCK:
        PENDING.update({"task": "", "sid": None, "wait": ""})


def _with_filename(task, name):
    """Вставить имя файла в задачу так, чтобы оно не попало в продиктованный текст."""
    m = re.search(r"(файл\w*\s+)", task, re.IGNORECASE)
    if m:
        return task[:m.end()] + name + " " + task[m.end():]
    return task + " в файл " + name


def resolve_task(q):
    """Склеить уточнение с исходной задачей: «создай» после «лендинг» — это продолжение."""
    q = (q or "").strip()
    if not q:
        return q
    pend = pending_get()
    if pend:
        if is_affirmation(q):
            pending_clear()
            return pend["task"]
        if is_bare_filename(q):
            f = extract_path(q)
            pending_clear()
            return _with_filename(pend["task"], f)
        if _ACTION_VERB_RE.search(q):
            pending_clear()
            return pend["task"] + ". " + q
        return q
    thr = thread_get()
    if thr:
        if is_affirmation(q):
            return thr
        if is_bare_filename(q):
            return thr if is_page_task(thr) else _with_filename(thr, extract_path(q))
    return q

CHAT_SYSTEM = ("Ты локальный помощник в песочнице. Отвечай по-русски, кратко. "
               "Опирайся на предыдущие реплики диалога: не задавай вопросы, ответ "
               "на которые уже есть выше. Ты сам не имеешь доступа к файлам и не "
               "выполняешь команды — пользователь сохранит или запустит твой ответ "
               "кнопками под сообщением. Если спрашивают о содержимом файлов или о "
               "командах, которых ты не видишь, честно скажи об этом и предложи "
               "открыть 📁 или нажать «Выполнить».")
CHAT_SYSTEM_ACTIONS = ("Ты локальный агент-помощник в песочнице, умеешь читать и создавать файлы. "
                       "Отвечай по-русски, кратко. Опирайся на предыдущие реплики диалога: не задавай "
                       "вопросы, ответ на которые уже есть выше. Если ниже даны результаты "
                       "инструментов — опирайся на них и не повторяй команды дословно.")
# совсем маленькие модели (270M) с длинным system-промптом замолкают — им нужен короткий
CHAT_SYSTEM_SHORT = "Ты помощник. Отвечай по-русски, кратко и по делу."
CHAT_SYSTEM_ACTIONS_SHORT = "Ты помощник в песочнице. Отвечай по-русски, кратко."


def chat_system(actions=False):
    custom = (S.get("system_prompt") or "").strip()
    if custom:
        return custom
    if S.get("short_system"):
        return CHAT_SYSTEM_ACTIONS_SHORT if actions else CHAT_SYSTEM_SHORT
    return CHAT_SYSTEM_ACTIONS if actions else CHAT_SYSTEM
WRITE_SYSTEM = ("Ты генератор содержимого файла. Выведи ТОЛЬКО тот текст, который должен "
                "оказаться внутри файла. Никаких пояснений, заголовков, кавычек и markdown.")
PAGE_SYSTEM = ("Ты верстальщик. Выведи ТОЛЬКО готовый HTML-документ целиком: <!DOCTYPE html>, "
               "<html>, <head>, <style> внутри документа, <body>. Никаких пояснений и markdown, "
               "без ```. Дизайн современный и аккуратный, адаптивный под телефон, текст по-русски. "
               "Все данные выдумай правдоподобно (демо-данные), если их не дали.")


# ---------- вспомогательное ----------

def approx_tokens(text):
    """Грубая оценка токенов: для русского ~3 символа на токен."""
    return max(1, len(text or "") // 3)


def clean_content(text):
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else ""
        if t.rstrip().endswith("```"):
            t = t.rstrip()[:-3]
    out = []
    for line in t.splitlines():
        low = line.strip().lower()
        if low.startswith(("запрос:", "задание:", "файл:", "содержимое файла:", "вот содержимое")):
            continue
        out.append(line)
    return "\n".join(out).strip()


_CODE_FENCE_RE = re.compile(r"```([\w+.-]*)[ \t]*\n(.*?)(?:\n```|$)", re.DOTALL)

_EXT_BY_LANG = {
    "html": "index.html", "htm": "index.html", "xml": "document.xml",
    "python": "script.py", "py": "script.py", "python3": "script.py",
    "bash": "script.sh", "sh": "script.sh", "shell": "script.sh", "zsh": "script.sh",
    "javascript": "script.js", "js": "script.js", "typescript": "script.ts",
    "json": "data.json", "yaml": "config.yaml", "yml": "config.yaml",
    "css": "style.css", "sql": "query.sql", "markdown": "заметка.md", "md": "заметка.md",
    "text": "ответ.txt", "txt": "ответ.txt",
}


def extract_blocks(text):
    """Блоки кода в ответе модели: [{lang, code}]. Незакрытый хвост тоже считается."""
    out = []
    for m in _CODE_FENCE_RE.finditer(text or ""):
        code = (m.group(2) or "").rstrip()
        if code.strip():
            out.append({"lang": (m.group(1) or "").lower(), "code": code})
    return out


def looks_like_html(code):
    low = (code or "").lstrip().lower()
    return low.startswith(("<!doctype", "<html", "<head", "<body"))


def suggest_filename(blocks, text=""):
    """Имя файла для кнопки «Сохранить»: по языку блока, иначе нейтральное."""
    for b in blocks:
        lang = b.get("lang") or ""
        if looks_like_html(b.get("code")):
            return "index.html"
        if lang in _EXT_BY_LANG:
            return _EXT_BY_LANG[lang]
    if looks_like_html(text):
        return "index.html"
    return "ответ.txt"


_PAYLOAD_RE = re.compile(
    r"(?:с\s+текстом|с\s+содержимым|текст|содержимое|со\s+строками)\s*[:—-]?\s*(.+)$",
    re.IGNORECASE | re.DOTALL,
)


def extract_payload(task):
    t = (task or "").strip()
    m = _PAYLOAD_RE.search(t)
    if not m:
        return ""
    body = m.group(1).strip()
    body = body.strip().strip("«»\"'`").strip()
    if not body or len(body) > 4000:
        return ""
    return body


def is_echo(content, task):
    c = " ".join((content or "").lower().split())
    t = " ".join((task or "").lower().split())
    if not c:
        return True
    if c and c in t:
        return True
    return c.startswith(("создай ", "запиши ", "сделай ", "напиши ", "файл ")) or "с текстом" in c


_FILENAME_RE = re.compile(r"([\w\-]{1,64}\.[A-Za-zА-Яа-я0-9]{1,6})\b")
_SKIP_NAMES = {"т.д", "т.п", "и.т.д", "д.р", "г.д", "п.с", "т.е"}
_CMD_RE = re.compile(
    r"(?:выполни|запусти|выполнить|запустить)\s+(?:команду\s+)?[«\"'`]?([^»\"'`]+?)[»\"'`]?\s*$",
    re.IGNORECASE,
)


def extract_path(task):
    for m in _FILENAME_RE.finditer(task or ""):
        name = m.group(1)
        if name.lower() in _SKIP_NAMES:
            continue
        if name.lower().endswith((".д", ".п")) and len(name) <= 4:
            continue
        return name
    return ""


def rule_route(task):
    """Детерминированный роутер: 1B-модель путает инструменты, правила надёжнее."""
    t = (task or "").strip()
    low = t.lower()
    if not t:
        return None

    m = re.match(r"^\s*(?:выполни|запусти|выполнить|запустить)\s+(?:команду\s+)?", t, re.IGNORECASE)
    if m:
        cmd = t[m.end():].strip()
        if cmd[:1] in "«\"'`" and cmd[-1:] in "»\"'`" and len(cmd) > 1:
            cmd = cmd[1:-1].strip()
        if cmd and "файл" not in cmd.lower():
            return ("run_cmd", "", cmd)

    if re.search(r"(созда|сдела)\w*\s+(?:папк|каталог|директори)", low) and not re.search(r"файл", low):
        m2 = re.search(r"(?:папку|папка|каталог|директори\w*)\s+[«\"'`]?([^»\"'`,;]+)", t, re.IGNORECASE)
        folder = m2.group(1).strip().strip("«»\"'`").strip() if m2 else ""
        return ("make_dir", folder, "")

    if re.search(r"(созда|запиш|записа|сохрани|напиш)\w*\s+.{0,40}?файл|файл\w*\s+.{0,20}?\bтекст", low):
        return ("write_file", extract_path(t), "")

    # страница/лендинг/сайт — тоже файл, но с генерируемым содержимым
    if re.search(r"(созда|сдела|напиш|сохран|запиш|сверста|сгенерир)\w*.{0,80}"
                 r"(лендинг|страниц\w*|сайт\w*|\bhtml\b)", low) or \
       re.search(r"(лендинг|страниц\w*|сайт\w*|\bhtml\b).{0,40}"
                 r"(созда|сдела|сохран|запиш|напиш)", low):
        return ("write_file", extract_path(t), "")

    # то же по-английски: "create landing page and save as html file"
    if re.search(r"\b(create|make|write|build|generate|save|add)\b", low) and \
       re.search(r"\b(file|page|html|landing|site|website|document)\b", low):
        return ("write_file", extract_path(t), "")

    if re.search(r"(прочита|прочти|прочесть|сколько\s+строк|содержим\w*\s+файл|покажи\s+файл)", low):
        return ("read_file", extract_path(t), "")

    if re.search(r"(что\s+(лежит|есть|находит)\w*\s+в\s+(папке|каталоге|директори)|список\s+файлов|"
                 r"перечисли\s+файл|какие\s+файлы|^ls$)", low):
        return ("list_dir", "", "")

    if not re.search(r"файл|папк|каталог|директори|команд|прочита|прочти|прочесть|запиш|записа|созда|"
                     r"удали|сколько|запусти|выполни|\bls\b|\bcat\b|\bgrep\b|\bwc\b|\bfind\b|строк", low):
        return ("chat", "", "")

    return None


def extract_folder(task):
    """Имя папки из «в папке X» / «в каталоге X» (обрезаем «и файл …»)."""
    m = re.search(r"(?:в|во)\s+(?:папк\w*|каталог\w*|директори\w*)\s+[«\"'`]?([^»\"'`,;]+)",
                  task or "", re.IGNORECASE)
    if not m:
        return ""
    name = m.group(1).strip().strip("«»\"'`").strip()
    name = re.split(r"\s+и\s+|\s+файл\b|\s+с\s+текстом\b", name, flags=re.IGNORECASE)[0].strip()
    return name.rstrip("?!. ")


def rule_combo(task):
    """«Создай папку X и файл Y с текстом Z» — два действия в одном запросе."""
    low = (task or "").lower()
    if not re.search(r"папк|каталог|директори", low) or "файл" not in low:
        return None
    m = re.search(r"(?:папку|папка|папке|каталог\w*|директори\w*)\s+[«\"'`]?([^»\"'`,;]+?)[»\"'`]?(?:\s+и\b|,|$)",
                  task, re.IGNORECASE)
    folder = (extract_folder(task) or (m.group(1).strip() if m else ""))
    fname = extract_path(task)
    payload = extract_payload(task)
    if folder and fname and payload:
        return (folder, fname, payload)
    return None


def deterministic_answer(tool, out, question, path):
    if out.startswith(("ОШИБКА", "ОТКАЗ")):
        return None
    low = (question or "").lower()

    if tool == "list_dir":
        items = [x.strip() for x in out.splitlines() if x.strip()]
        if not items or items == ["папка пуста"]:
            return "В папке пусто."
        return "В папке: " + ", ".join(items) + "."

    if tool == "read_file" and re.search(r"сколько\s+(строк|строчек)", low):
        n = len([x for x in out.splitlines() if x.strip()])
        return "В файле %s строк: %d." % (path or "файл", n)

    if tool == "run_cmd":
        return "Команда выполнена (%s). Вывод показан выше." % out.split("\n", 1)[0]

    if tool == "write_file" or tool == "make_dir":
        return "Готово: " + out + "."

    return None


# ---------- путь ----------

def safe_path(p):
    p = (p or "").strip().strip('"').strip("'")
    if not p:
        return SANDBOX
    full = os.path.realpath(p) if os.path.isabs(p) else os.path.realpath(os.path.join(SANDBOX, p))
    if full != SANDBOX and not full.startswith(SANDBOX + os.sep):
        return None
    return full


def rel_path(full):
    return os.path.relpath(full, SANDBOX)


# ---------- llama.cpp ----------

def _post(payload, base_url):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=data, headers={"Content-Type": "application/json"},
    )
    return urllib.request.urlopen(req, timeout=600)


def llm(messages, schema=None, max_tokens=120, temperature=0.2):
    payload = {"model": S["model"], "messages": messages,
               "max_tokens": max_tokens, "temperature": temperature}
    if S.get("disable_thinking"):
        payload["chat_template_kwargs"] = {"enable_thinking": False}
    if schema is not None:
        payload["response_format"] = schema
    with _post(payload, S["base_url"]) as r:
        d = json.loads(r.read().decode("utf-8"))
    u = d.get("usage") or {}
    if isinstance(u.get("prompt_tokens"), int):
        LAST_USAGE["prompt_tokens"] = u["prompt_tokens"]
        LAST_USAGE["model"] = d.get("model") or S["model"]
        LAST_USAGE["ts"] = int(time.time())
    return (d["choices"][0]["message"].get("content") or "").strip()


def llm_stream(messages, max_tokens=500, temperature=0.4):
    payload = {"model": S["model"], "messages": messages, "max_tokens": max_tokens,
               "temperature": temperature, "stream": True,
               "stream_options": {"include_usage": True}}
    if S.get("disable_thinking"):
        payload["chat_template_kwargs"] = {"enable_thinking": False}
    with _post(payload, S["base_url"]) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            chunk = line[5:].strip()
            if chunk == "[DONE]":
                break
            try:
                obj = json.loads(chunk)
            except Exception:
                continue
            u = obj.get("usage") or {}
            if isinstance(u.get("prompt_tokens"), int):
                LAST_USAGE["prompt_tokens"] = u["prompt_tokens"]
                LAST_USAGE["model"] = obj.get("model") or S["model"]
                LAST_USAGE["ts"] = int(time.time())
            for ch in obj.get("choices", []):
                piece = (ch.get("delta") or {}).get("content") or ""
                if piece:
                    yield piece


def list_models(base_url):
    """Список моделей у сервера (для страницы настроек)."""
    url = base_url.rstrip("/") + "/models"
    try:
        with urllib.request.urlopen(url, timeout=6) as r:
            d = json.loads(r.read().decode("utf-8"))
        items = d.get("data") or d.get("models") or []
        out = []
        for it in items:
            name = it.get("id") or it.get("model") or it.get("name")
            if name:
                out.append(str(name))
        return sorted(set(out)), ""
    except Exception as e:
        return [], "%s: %s" % (type(e).__name__, e)


# ---------- инструменты ----------

def files_list():
    try:
        names = []
        for name in sorted(os.listdir(SANDBOX)):
            p = os.path.join(SANDBOX, name)
            if name.startswith("."):
                continue
            names.append(name + "/" if os.path.isdir(p) else name)
        return names[:100]
    except Exception:
        return []


def t_read_file(path):
    full = safe_path(path)
    if not full:
        return "ОШИБКА: недопустимый путь"
    if not os.path.isfile(full):
        return "ОШИБКА: файла нет. Доступные файлы: " + ", ".join(files_list()[:20])
    try:
        with open(full, "r", encoding="utf-8", errors="replace") as f:
            txt = f.read(4000)
    except Exception as e:
        return "ОШИБКА чтения: %s" % e
    if os.path.getsize(full) > 4000:
        txt += "\n[...обрезано]"
    return txt


def t_list_dir(path):
    full = safe_path(path)
    if not full:
        return "ОШИБКА: недопустимый путь"
    if not os.path.isdir(full):
        return "ОШИБКА: папки нет. В корне песочницы: " + ", ".join(files_list()[:20])
    try:
        items = []
        for name in sorted(os.listdir(full))[:60]:
            p = os.path.join(full, name)
            items.append(name + ("/" if os.path.isdir(p) else ""))
    except Exception as e:
        return "ОШИБКА: %s" % e
    return "\n".join(items) if items else "папка пуста"


def t_make_dir(path):
    path = (path or "").strip().strip('"').strip("'")
    if not path:
        return "ОШИБКА: не указано имя папки"
    full = safe_path(path)
    if not full:
        return "ОШИБКА: недопустимый путь"
    if os.path.isdir(full):
        return "папка уже есть: %s" % rel_path(full)
    try:
        os.makedirs(full, exist_ok=True)
    except OSError as e:
        return "ОШИБКА создания папки: %s" % e
    return "создана папка %s" % rel_path(full)


def t_write_file(path, content):
    path = (path or "").strip().strip('"').strip("'")
    if not path:
        return "ОШИБКА: не указано имя файла"
    full = safe_path(path)
    if not full:
        return "ОШИБКА: недопустимый путь"
    if os.path.isdir(full):
        return "ОШИБКА: «%s» — это папка, укажи имя файла внутри неё" % rel_path(full)
    try:
        os.makedirs(os.path.dirname(full) or SANDBOX, exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(content)
    except OSError as e:
        if getattr(e, "errno", None) == 21:
            return "ОШИБКА: «%s» — это папка, укажи имя файла" % rel_path(full)
        return "ОШИБКА записи: %s" % e
    return "записано %d символов в %s" % (len(content), rel_path(full))


# ---------- редактор и запуск файлов из файлового менеджера ----------

MAX_EDIT = 2 * 1024 * 1024
RUN_EXTS = {".py": "python3", ".sh": "bash", ".bash": "bash", ".js": "node"}


def save_text_file(rel, text):
    """Сохранить текст из редактора (пустой файл разрешён, в отличие от /api/save)."""
    if not isinstance(text, str):
        return {"ok": False, "error": "нужен текст"}
    if len(text.encode("utf-8")) > MAX_EDIT:
        return {"ok": False, "error": "файл больше 2 МБ"}
    rel = (rel or "").strip().strip('"').strip("'")
    if not rel:
        return {"ok": False, "error": "не указан путь"}
    full = safe_path(rel)
    if not full:
        return {"ok": False, "error": "недопустимый путь"}
    if os.path.isdir(full):
        return {"ok": False, "error": "это папка, укажи файл"}
    try:
        os.makedirs(os.path.dirname(full) or SANDBOX, exist_ok=True)
        with open(full, "w", encoding="utf-8", newline="") as f:
            f.write(text)
    except OSError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "path": rel_path(full), "size": os.path.getsize(full)}


def run_file(rel):
    """Запустить .py/.sh/.js из песочницы: интерпретатор + таймаут + лимит вывода."""
    full = safe_path(rel)
    if not full or not os.path.isfile(full):
        return {"ok": False, "error": "файла нет"}
    ext = os.path.splitext(full)[1].lower()
    interp = RUN_EXTS.get(ext)
    if not interp:
        return {"ok": False, "error": "запускать можно только: " + ", ".join(sorted(RUN_EXTS))}
    if not shutil.which(interp):
        return {"ok": False, "error": "нет интерпретатора %s" % interp}
    timeout = max(20, int(S.get("cmd_timeout") or 20))
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    try:
        p = subprocess.Popen([interp, os.path.basename(full)],
                             cwd=os.path.dirname(full) or SANDBOX,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, text=True, env=env)
    except Exception as e:
        return {"ok": False, "error": "не запустилось: %s" % e}
    timed_out = False
    try:
        out, _ = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        out, _ = p.communicate()
        timed_out = True
    out = (out or "").strip() or "(пусто)"
    if len(out) > S["output_chars"]:
        out = out[:S["output_chars"]] + "\n[...обрезано]"
    res = {"ok": p.returncode == 0 and not timed_out, "exit": p.returncode,
           "output": out, "file": rel_path(full), "interp": interp}
    if timed_out:
        res["error"] = "таймаут %d с" % timeout
    return res


def cmd_allowed(cmd):
    try:
        argv = shlex.split(cmd)
    except ValueError:
        return False
    return bool(argv) and os.path.basename(argv[0]) in ALLOWLIST


def t_run_cmd(cmd, should_stop=None):
    cmd = (cmd or "").strip()
    if not cmd:
        return "ОШИБКА: пустая команда"
    try:
        argv = shlex.split(cmd)
    except ValueError as e:
        return "ОШИБКА разбора команды: %s" % e
    timeout = S["cmd_timeout"]
    try:
        p = subprocess.Popen(argv, cwd=SANDBOX, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, stdin=subprocess.DEVNULL)
    except Exception as e:
        return "ОШИБКА запуска: %s" % e

    deadline = time.time() + timeout
    cancelled = timed_out = False
    while p.poll() is None:
        if should_stop and should_stop():
            cancelled = True
            p.kill()
            break
        if time.time() > deadline:
            timed_out = True
            p.kill()
            break
        time.sleep(0.2)

    try:
        stdout, stderr = p.communicate(timeout=5)
    except Exception:
        p.kill()
        stdout, stderr = "", ""
    if cancelled:
        return "ОТМЕНЕНО: остановлено пользователем"
    if timed_out:
        return "ОШИБКА: таймаут %d сек" % timeout

    out = (stdout or "") + (("STDERR: " + stderr) if stderr else "")
    out = out.strip() or "(пусто)"
    if len(out) > S["output_chars"]:
        out = out[:S["output_chars"]] + "\n[...обрезано]"
    return "exit=%d\n%s" % (p.returncode, out)


MAX_UPLOAD = 50 * 1024 * 1024


def upload_name(raw):
    """Безопасное имя загружаемого файла: без путей и спецсимволов."""
    name = os.path.basename((raw or "").replace("\\", "/")).strip()
    name = re.sub(r"[^\w\-. ()\[\]А-Яа-яЁё]", "_", name)
    if not name or name in (".", ".."):
        name = "file-%d" % int(time.time())
    return name[:120]


# ---------- файловый менеджер ----------

def tree_list(rel):
    full = safe_path(rel)
    if not full or not os.path.isdir(full):
        return None
    dirs, files = [], []
    try:
        for name in sorted(os.listdir(full)):
            if name.startswith("."):
                continue
            p = os.path.join(full, name)
            item_path = os.path.relpath(p, SANDBOX)
            if os.path.isdir(p):
                dirs.append({"name": name, "path": item_path})
            else:
                try:
                    st = os.stat(p)
                    size, mtime = st.st_size, int(st.st_mtime)
                except OSError:
                    size, mtime = 0, 0
                files.append({"name": name, "path": item_path, "size": size, "mtime": mtime})
    except OSError as e:
        return {"error": str(e)}
    return {"path": (os.path.relpath(full, SANDBOX) if full != SANDBOX else ""),
            "dirs": dirs, "files": files}


def read_text_file(rel, limit=200_000):
    full = safe_path(rel)
    if not full or not os.path.isfile(full):
        return {"ok": False, "error": "файла нет"}
    try:
        with open(full, "rb") as f:
            data = f.read(limit)
    except OSError as e:
        return {"ok": False, "error": str(e)}
    if b"\x00" in data[:1024]:
        return {"ok": False, "error": "похоже на бинарный файл — открой его напрямую"}
    return {"ok": True, "text": data.decode("utf-8", "replace")}


def t_new_file(rel):
    rel = (rel or "").strip().strip('"').strip("'")
    if not rel:
        return "ОШИБКА: не указано имя файла"
    full = safe_path(rel)
    if not full:
        return "ОШИБКА: недопустимый путь"
    if os.path.exists(full):
        return "ОШИБКА: уже существует"
    try:
        os.makedirs(os.path.dirname(full) or SANDBOX, exist_ok=True)
        open(full, "w", encoding="utf-8").close()
    except OSError as e:
        return "ОШИБКА: %s" % e
    return "создан файл %s" % rel_path(full)


def trash_add(rel):
    """Удаление в корзину: перемещение в ~/miniagent/.trash/<id>/ (восстановимо)."""
    rel = (rel or "").strip().strip('"').strip("'")
    full = safe_path(rel)
    if not full or full == SANDBOX:
        return {"ok": False, "error": "недопустимый путь"}
    if not os.path.exists(full):
        return {"ok": False, "error": "нет такого файла или папки"}
    tid = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
    box = os.path.join(TRASH, tid)
    os.makedirs(box, exist_ok=True)
    dest = os.path.join(box, os.path.basename(full))
    try:
        shutil.move(full, dest)
    except OSError as e:
        return {"ok": False, "error": str(e)}
    meta = {"rel": rel_path(full), "name": os.path.basename(full),
            "ts": int(time.time()), "is_dir": os.path.isdir(dest)}
    try:
        with open(os.path.join(box, "meta.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False)
    except OSError:
        pass
    return {"ok": True, "id": tid, "name": meta["rel"]}


def trash_list():
    items = []
    if not os.path.isdir(TRASH):
        return items
    for tid in sorted(os.listdir(TRASH), reverse=True):
        box = os.path.join(TRASH, tid)
        try:
            with open(os.path.join(box, "meta.json"), "r", encoding="utf-8") as f:
                meta = json.load(f)
        except (OSError, ValueError):
            continue
        items.append({"id": tid, "name": meta.get("rel") or meta.get("name") or tid,
                      "ts": meta.get("ts", 0), "is_dir": bool(meta.get("is_dir"))})
    return items[:200]


def trash_restore(tid):
    if not re.fullmatch(r"[\w\-]+", tid or ""):
        return {"ok": False, "error": "плохой id"}
    box = os.path.join(TRASH, tid)
    try:
        with open(os.path.join(box, "meta.json"), "r", encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, ValueError):
        return {"ok": False, "error": "запись корзины не найдена"}
    src = os.path.join(box, meta.get("name") or "")
    if not os.path.exists(src):
        return {"ok": False, "error": "элемент в корзине отсутствует"}
    target = safe_path(meta.get("rel") or meta.get("name") or "restored")
    if not target:
        return {"ok": False, "error": "недопустимый путь"}
    if os.path.exists(target):
        base, ext = os.path.splitext(target)
        target = base + "-restored" + ext
    try:
        os.makedirs(os.path.dirname(target) or SANDBOX, exist_ok=True)
        shutil.move(src, target)
    except OSError as e:
        return {"ok": False, "error": str(e)}
    shutil.rmtree(box, ignore_errors=True)
    return {"ok": True, "path": os.path.relpath(target, SANDBOX)}


# ---------- локальные модели ----------

MODELS_DIR = os.environ.get("AGENT_MODELS", os.path.expanduser("~/models"))
MODEL_LOCK = threading.Lock()


def local_models():
    """*.gguf в папке моделей — для выбора в настройках."""
    items = []
    try:
        for name in sorted(os.listdir(MODELS_DIR)):
            if not name.lower().endswith(".gguf"):
                continue
            p = os.path.join(MODELS_DIR, name)
            try:
                items.append({"name": name, "size": os.path.getsize(p)})
            except OSError:
                continue
    except OSError:
        pass
    return items


# ---------- Hugging Face: поиск и скачивание моделей ----------

HF_ROOT = "https://huggingface.co"
HF_API = HF_ROOT + "/api"
HF_CACHE = {}
HF_CACHE_TTL = 600
HF_DL = {}
HF_DL_LOCK = threading.Lock()


def hf_json(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": "miniagent/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def hf_gguf_files(repo, refresh=False):
    """Список .gguf в репозитории: [{path,size}] из дерева ветки main."""
    now = time.time()
    hit = HF_CACHE.get(repo)
    if hit and not refresh and now - hit[0] < HF_CACHE_TTL:
        return hit[1]
    url = "%s/models/%s/tree/main?recursive=true" % (HF_API, quote(repo, safe="/"))
    try:
        items = hf_json(url, timeout=12)
    except Exception:
        # неудачу не кэшируем: иначе временный сбой/лимит HF прячет репозиторий на 10 минут
        return []
    files = []
    if isinstance(items, list):
        for it in items:
            if not isinstance(it, dict) or it.get("type") != "file":
                continue
            path = it.get("path") or ""
            if not path.lower().endswith(".gguf"):
                continue
            lfs = it.get("lfs") if isinstance(it.get("lfs"), dict) else {}
            try:
                size = int(lfs.get("size") or it.get("size") or 0)
            except (TypeError, ValueError):
                size = 0
            files.append({"path": path, "size": size})
    files.sort(key=lambda x: (x["size"] or 0, x["path"]))
    HF_CACHE[repo] = (now, files)
    return files


def _mb(n):
    return round((n or 0) / 1048576.0, 1)


# шарды (-00001-of-00007) и служебные файлы по одному не скачать/не запустить
_HF_SHARD_RE = re.compile(r"-\d{5}-of-\d{5}\.gguf$", re.I)
_HF_SKIP_RE = re.compile(r"mmproj|imatrix|(^|/)(mtp|patch)[-_]", re.I)


def hf_usable(f):
    """Одиночный .gguf, который можно скачать и сразу запустить."""
    path = f.get("path") or ""
    if not f.get("size"):
        return False
    if _HF_SHARD_RE.search(path) or _HF_SKIP_RE.search(path):
        return False
    return True


def hf_search(q, min_mb=0, max_mb=0, limit=20, workers=8, budget=25):
    """Поиск GGUF-репозиториев на HuggingFace; размер фильтруется по файлам модели."""
    q = (q or "").strip()
    params = {"search": q or "gguf", "filter": "gguf", "sort": "downloads",
              "direction": "-1", "limit": 30}
    try:
        items = hf_json(HF_API + "/models?" + urlencode(params))
    except Exception as e:
        return {"ok": False, "error": "HuggingFace не ответил: %s" % e}
    repos = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        rid = it.get("id") or it.get("modelId")
        if not rid:
            continue
        repos.append({"repo": rid, "downloads": it.get("downloads") or 0,
                      "likes": it.get("likes") or 0,
                      "updated": str(it.get("lastModified") or "")[:10]})
    if not repos:
        return {"ok": True, "items": [], "query": q, "checked": 0}
    # дерево каждого репозитория — отдельный запрос; ограничиваем общее время поиска,
    # иначе на медленной сети браузер успевает отвалиться с «Failed to fetch»
    deadline = time.time() + budget

    def tree(repo):
        if time.time() > deadline:
            return []
        try:
            return hf_gguf_files(repo)
        except Exception:
            return []

    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            trees = list(pool.map(tree, [r["repo"] for r in repos]))
    except Exception as e:
        return {"ok": False, "error": "поиск прервался: %s: %s" % (type(e).__name__, e)}
    out = []
    for repo, files in zip(repos, trees):
        usable = [f for f in files if hf_usable(f)]
        if not usable:
            continue
        pick = [f for f in usable
                if (not min_mb or f["size"] >= min_mb * 1048576)
                and (not max_mb or f["size"] <= max_mb * 1048576)]
        if not pick:
            continue
        repo["files"] = [{"path": f["path"], "size": f["size"], "size_mb": _mb(f["size"])}
                         for f in pick[:8]]
        repo["total_files"] = len(usable)
        out.append(repo)
        if len(out) >= limit:
            break
    return {"ok": True, "items": out, "query": q, "checked": len(repos)}


def hf_progress():
    with HF_DL_LOCK:
        items = []
        for st in HF_DL.values():
            pct = int(st["got"] * 100 / st["total"]) if st.get("total") else 0
            items.append({"id": st["id"], "name": st["name"], "repo": st["repo"],
                          "file": st["file"], "got": st["got"], "total": st["total"],
                          "pct": pct, "status": st["status"], "error": st["error"]})
    items.sort(key=lambda x: x["id"])
    return items


def hf_cancel(dl_id):
    with HF_DL_LOCK:
        st = HF_DL.get(dl_id)
        if not st:
            return {"ok": False, "error": "нет такой загрузки"}
        st["cancel"] = True
        return {"ok": True}


def hf_download(repo, file):
    """Скачать один .gguf в ~/models в фоне, прогресс — в HF_DL."""
    repo = (repo or "").strip().strip("/")
    file = (file or "").strip().lstrip("/")
    parts = repo.split("/")
    if (len(parts) != 2 or any(p in ("", ".", "..") for p in parts)
            or not re.fullmatch(r"[\w.\-]+/[\w.\-]+", repo)):
        return {"ok": False, "error": "плохой репозиторий"}
    if not file.lower().endswith(".gguf") or ".." in file.split("/"):
        return {"ok": False, "error": "нужен .gguf внутри репозитория"}
    name = os.path.basename(file)
    dest = os.path.join(MODELS_DIR, name)
    if os.path.exists(dest):
        return {"ok": False, "error": "файл уже есть: %s" % name}
    try:
        os.makedirs(MODELS_DIR, exist_ok=True)
        free = shutil.disk_usage(MODELS_DIR).free
    except OSError as e:
        return {"ok": False, "error": str(e)}
    if free < 300 * 1048576:
        return {"ok": False, "error": "мало места в %s: свободно %d МБ" % (MODELS_DIR, free // 1048576)}
    dl_id = uuid.uuid4().hex[:8]
    state = {"id": dl_id, "repo": repo, "file": file, "name": name, "dest": dest,
             "got": 0, "total": 0, "status": "качаю", "error": "", "cancel": False}
    with HF_DL_LOCK:
        HF_DL[dl_id] = state

    def worker():
        tmp = dest + ".part"
        url = "%s/%s/resolve/main/%s?download=true" % (HF_ROOT, repo, quote(file))
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "miniagent/1.0"})
            with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
                state["total"] = int(r.headers.get("Content-Length") or 0)
                while True:
                    if state.get("cancel"):
                        raise RuntimeError("отменено пользователем")
                    chunk = r.read(262144)
                    if not chunk:
                        break
                    f.write(chunk)
                    state["got"] += len(chunk)
            if state["total"] and state["got"] < state["total"] * 0.99:
                raise RuntimeError("оборвалось: %d из %d байт" % (state["got"], state["total"]))
            os.replace(tmp, dest)
            state["status"] = "готово"
            HF_CACHE.pop(repo, None)
        except Exception as e:
            try:
                os.remove(tmp)
            except OSError:
                pass
            state["status"] = "ошибка"
            state["error"] = str(e)

    threading.Thread(target=worker, daemon=True).start()
    return {"ok": True, "id": dl_id, "name": name, "dest": dest}


def llama_port():
    m = re.search(r":(\d+)", S.get("base_url") or "")
    return int(m.group(1)) if m else 8080


def llama_pids(port):
    pids = []
    try:
        for d in os.listdir("/proc"):
            if not d.isdigit():
                continue
            try:
                with open("/proc/%s/cmdline" % d, "rb") as f:
                    cmd = f.read().decode("utf-8", "replace").replace("\0", " ")
            except OSError:
                continue
            if "llama-server" in cmd and ("--port %d" % port) in cmd:
                pids.append(int(d))
    except OSError:
        pass
    return pids


def switch_model(name):
    """Остановить llama-server на порту агента и поднять его с выбранным .gguf."""
    global S
    name = os.path.basename((name or "").strip())
    if not name.lower().endswith(".gguf"):
        return {"ok": False, "error": "нужен файл .gguf"}
    path = os.path.join(MODELS_DIR, name)
    if not os.path.isfile(path):
        return {"ok": False, "error": "файла нет в %s" % MODELS_DIR}
    binary = shutil.which("llama-server")
    if not binary:
        return {"ok": False, "error": "llama-server не установлен"}
    if not MODEL_LOCK.acquire(blocking=False):
        return {"ok": False, "error": "переключение уже идёт"}
    try:
        port = llama_port()
        for pid in llama_pids(port):
            try:
                os.kill(pid, 15)
            except OSError:
                pass
        time.sleep(2)
        for pid in llama_pids(port):
            try:
                os.kill(pid, 9)
            except OSError:
                pass
        # ждём, пока порт освободится, иначе новый сервер упадёт с «address in use»
        free_at = time.time() + 10
        while time.time() < free_at:
            try:
                urllib.request.urlopen(S["base_url"].rstrip("/") + "/models", timeout=1).close()
                time.sleep(0.5)      # ещё кто-то отвечает — старый сервер жив
            except Exception:
                break
        os.makedirs(LOGDIR, exist_ok=True)
        if llama_pids(port):
            return {"ok": False, "error": "не удалось остановить старый llama-server на порту %d" % port}
        args = [binary, "-m", path, "-c", str(int(S.get("llama_ctx") or 65536)),
                "--parallel", "1",
                "--threads", str(max(1, os.cpu_count() or 4)),
                "--host", "127.0.0.1", "--port", str(port)]
        with open(os.path.join(LOGDIR, "llama.log"), "ab") as lf:
            subprocess.Popen(args, stdout=lf, stderr=lf, stdin=subprocess.DEVNULL,
                             start_new_session=True)
        deadline = time.time() + 90
        ids = []
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(S["base_url"].rstrip("/") + "/models", timeout=2) as r:
                    d = json.loads(r.read().decode("utf-8"))
                ids = [str(x.get("id") or x.get("model") or x.get("name") or "")
                       for x in (d.get("data") or d.get("models") or [])]
                if any(name in i for i in ids):
                    break
            except Exception:
                pass
            time.sleep(1)
        if not ids:
            return {"ok": False, "error": "модель не поднялась за 90 с — смотри logs/llama.log",
                    "port": port}
        small = os.path.getsize(path) < 400 * 1024 * 1024
        S = save_settings({"model": name, "short_system": small})
        _WIN_CACHE.clear()
        LAST_USAGE.update({"prompt_tokens": 0, "model": name, "ts": 0})
        return {"ok": True, "model": name, "port": port, "ids": ids[:3],
                "short_system": small}
    finally:
        MODEL_LOCK.release()


# ---------- окно контекста и заполнение ----------

LAST_USAGE = {"prompt_tokens": 0, "model": "", "ts": 0}
_WIN_CACHE = {}


def _server_root(base_url):
    return re.sub(r"/v1/?$", "", (base_url or "").rstrip("/"))


def model_window():
    """Окно контекста активной модели: ручной оверрайд → /props → /v1/models → бюджет."""
    override = int(S.get("window_tokens") or 0)
    if override > 0:
        return override
    key = (S["base_url"], S["model"])
    hit = _WIN_CACHE.get(key)
    if hit and time.time() - hit[1] < 60:
        return hit[0]

    win = 0
    root = _server_root(S["base_url"])
    try:
        with urllib.request.urlopen(root + "/props", timeout=5) as r:
            props = json.loads(r.read().decode("utf-8"))
        win = int(((props.get("default_generation_settings") or {}).get("n_ctx") or 0))
    except Exception:
        win = 0
    if not win:
        try:
            with urllib.request.urlopen(S["base_url"].rstrip("/") + "/models", timeout=5) as r:
                data = json.loads(r.read().decode("utf-8"))
            for it in (data.get("data") or data.get("models") or []):
                mid = str(it.get("id") or it.get("model") or it.get("name") or "")
                if mid and mid != S["model"]:
                    continue
                meta = it.get("meta") or {}
                win = int(meta.get("n_ctx") or 0) or int(it.get("context_length") or 0)
                if win:
                    break
        except Exception:
            win = 0
    if not win:
        win = int(S.get("context_tokens") or 8192)
    _WIN_CACHE[key] = (win, time.time())
    return win


def expected_prompt_tokens():
    """Сколько токенов займёт СЛЕДУЮЩИЙ промпт: система + память диалога."""
    turns = max(0, int(S.get("dialog_turns", 6)))
    msgs = conv_snapshot()
    if turns:
        msgs = msgs[-turns:]
    used = approx_tokens(chat_system()) + 90   # системный промпт + служебные поля
    for m in msgs:
        used += approx_tokens((m.get("text") or "")[:900]) + 12
    return used


def usage_payload():
    used = expected_prompt_tokens()
    last = int(LAST_USAGE.get("prompt_tokens") or 0)
    fresh = last and (time.time() - (LAST_USAGE.get("ts") or 0) < 180)
    win = model_window()
    budget = int(S.get("context_tokens") or 0)
    pct = round(100.0 * used / win, 1) if win else 0
    pct_budget = round(100.0 * used / budget, 1) if budget else 0
    # риск считается по самому узкому ограничению: окно модели или бюджет промпта
    worst = max(pct, pct_budget)
    limit = min(win, budget) if (win and budget) else (win or budget)
    pct_limit = round(100.0 * used / limit, 1) if limit else 0
    if worst >= 100:
        risk = "over"
    elif worst >= 85:
        risk = "crit"
    elif worst >= 60:
        risk = "warn"
    else:
        risk = "ok"
    return {
        "type": "usage",
        "used": used,
        "used_last": last if fresh else 0,
        "window": win,
        "budget": budget,
        "model": S["model"],
        "pct": pct,
        "pct_budget": pct_budget,
        "limit": limit,
        "pct_limit": pct_limit,
        "risk": risk,
        "messages": len(conv_snapshot()),
    }


# ---------- прогон ----------

class Run:
    def __init__(self, question, cont=False):
        self.cont = bool(cont)
        self.question = (question or "").strip() or ("продолжи" if cont else "")
        if not SESSION.get("id"):
            sess_new(clear=False)      # нить задачи привязывается к сессии
        self.task = self.question if self.cont else resolve_task(self.question)
        self.q = queue.Queue()
        self.stop_flag = False
        self.finished = False
        self.approvals = {}
        self.lock = threading.Lock()
        self.cfg = load_settings()      # снимок настроек на момент запроса
        self.max_steps = self.cfg["max_steps"]
        turns = max(0, int(self.cfg.get("dialog_turns", 6)))
        full = conv_snapshot()
        self.prior = full[-turns:] if turns else []   # в промпт — только последние реплики
        self.final_text = ""
        self.started = time.time()

    def emit(self, **kw):
        self.q.put(kw)

    def log(self, rec):
        if not self.cfg.get("debug_log"):
            return
        try:
            os.makedirs(LOGDIR, exist_ok=True)
            path = os.path.join(LOGDIR, "run-%s.jsonl" % time.strftime("%Y-%m-%d"))
            rec["ts"] = time.strftime("%H:%M:%S")
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def _messages(self, system, hist):
        """Промпт как настоящий диалог: system + прошлые реплики + текущая задача.

        Раньше история клалась текстовым блоком внутрь одного user-сообщения — 1B её
        пролистывала. Роль-в-роль сообщения модель читает заметно лучше.
        """
        budget = max(600, self.cfg["context_tokens"] // 2)   # половина бюджета — на диалог
        msgs, used = [], 0
        for m in reversed(self.prior):
            t = (m.get("text") or "").strip()[:900]
            if not t:
                continue
            if used + len(t) > budget and msgs:
                break
            role = "user" if m.get("role") == "user" else "assistant"
            if msgs and msgs[-1]["role"] == role:
                msgs[-1]["content"] += "\n" + t
            else:
                msgs.append({"role": role, "content": t})
            used += len(t)
        msgs.reverse()
        # шаблон gemma требует, чтобы диалог начинался с user: обрезанная
        # история может начинаться с assistant — такие реплики отбрасываем
        while msgs and msgs[0]["role"] != "user":
            msgs.pop(0)
        user = ""
        if hist:
            user += "Результаты предыдущих шагов:\n" + "\n".join(hist) + "\n\n"
        user += "Запрос пользователя: " + self.task
        if msgs and msgs[-1]["role"] == "user":
            msgs[-1]["content"] += "\n\n" + user
        else:
            msgs.append({"role": "user", "content": user})
        return [{"role": "system", "content": system}] + msgs

    def _derive_filename(self):
        for src in (self.question, self.task):
            p = extract_path(src)
            if p:
                return p
        if is_page_task(self.task):
            return "index.html"
        skip = {"напиши", "создай", "запиши", "дай", "расскажи", "составь", "сделай",
                "сохрани", "прочитай", "прочти", "покажи", "подскажи"}
        for m in list(reversed(self.prior)) + [{"role": "user", "text": self.task}]:
            if m.get("role") == "user":
                words = re.sub(r"[^\w\s\-]", " ", m.get("text", "")).split()
                while words and words[0].lower() in skip:
                    words.pop(0)
                words = words[:4]
                if words:
                    return " ".join(words) + ".txt"
        return "ответ.txt"

    def _fit_context(self, hist):
        """Держим промпт в пределах бюджета context_tokens, вытесняя старое."""
        budget = self.cfg["context_tokens"]
        base = approx_tokens(self.question) + 500
        while hist and base + sum(approx_tokens(h) for h in hist) > budget:
            hist.pop(0)
        return hist

    def _stream_text(self, messages, max_tokens=500):
        acc = []
        for piece in llm_stream(messages, max_tokens=max_tokens,
                                temperature=self.cfg["temperature"]):
            if self.stop_flag:
                break
            acc.append(piece)
            self.emit(type="delta", text=piece)
        return "".join(acc)

    def _confirm(self, cmd):
        rid = uuid.uuid4().hex[:8]
        entry = {"ev": threading.Event(), "ok": False}
        with self.lock:
            self.approvals[rid] = entry
        self.emit(type="confirm", id=rid, cmd=cmd)
        entry["ev"].wait(180)
        with self.lock:
            self.approvals.pop(rid, None)
        return bool(entry["ok"])

    def _answer(self, hist):
        self.emit(type="answer_start")
        system = chat_system(bool(hist))
        text = self._stream_text(self._messages(system, hist),
                                 max_tokens=self.cfg.get("answer_tokens", 700))
        self.log({"kind": "answer", "text": text, "src": "model"})
        self.emit(type="answer_end")
        self.final_text = text
        return text

    def _continue_answer(self):
        """Продолжение длинного ответа: дать модели её же хвост и попросить дописать.

        Шаблон gemma требует чередования user/assistant и начинает с user,
        поэтому хвост кладём в user-сообщение, а не отдельной ролью assistant.
        """
        prev = last_bot_text(self.prior)
        tail = prev[-1500:]
        system = (chat_system() + " Продолжи текст с того места, где он оборвался. "
                  "Не повторяй уже написанное, выведи только продолжение.")
        if tail:
            user = ("Вот начало текста:\n\n" + tail +
                    "\n\nПродолжи его с места, где он оборвался, без повторений.")
        else:
            user = "Продолжи предыдущий ответ с места, где он оборвался."
        msgs = [{"role": "system", "content": system},
                {"role": "user", "content": user}]
        self.emit(type="answer_start", label="продолжение")
        text = self._stream_text(msgs, max_tokens=self.cfg.get("answer_tokens", 700))
        self.log({"kind": "answer", "text": text, "src": "continue"})
        self.emit(type="answer_end")
        self.final_text = text
        return text

    def run(self):
        hist = []
        answered = False
        seen_outputs = set()
        try:
            self.emit(type="start", model=self.cfg["model"], steps=self.max_steps)
            self.emit(**usage_payload())
            if self.cont:
                self._continue_answer()
                return
            if not self.cfg.get("auto_actions", True):
                # режим чистого чата: никакого пре-роутинга, модель просто отвечает
                self._answer([])
                return
            if _ACTION_VERB_RE.search(self.task) or _FILE_REF_RE.search(self.task):
                thread_set(self.task)       # запомнили нить: к ней клеятся уточнения
                if self.task != self.question:
                    self.emit(type="note", text="продолжаю задачу: " + self.task[:160])
            combo = rule_combo(self.task)
            if combo:
                folder, fname, payload = combo
                target = fname if os.path.dirname(fname) else os.path.join(folder, fname)
                self.emit(type="step", n=1, tool="make_dir", path=folder, cmd="", src="rule")
                o1 = t_make_dir(folder)
                self.emit(type="result", tool="make_dir", output=o1)
                self.log({"kind": "result", "tool": "make_dir", "output": o1})
                self.emit(type="step", n=2, tool="write_file", path=target, cmd="", src="rule")
                o2 = t_write_file(target, payload)
                self.emit(type="result", tool="write_file", output=o2)
                self.log({"kind": "result", "tool": "write_file", "output": o2})
                txt = "Готово: %s; %s." % (o1, o2)
                self.emit(type="answer_start", label="ответ")
                self.emit(type="delta", text=txt)
                self.emit(type="answer_end")
                self.final_text = txt
                answered = True
            for step in range(1, self.max_steps + 1):
                if self.stop_flag or answered:
                    break
                hist = self._fit_context(hist)

                rr = rule_route(self.task) if not hist else None
                if not rr:
                    # никакого модельного роутинга: не файловая просьба — просто ответ
                    self._answer(hist)
                    answered = True
                    break
                tool, path, cmd = rr
                src = "rule"
                self.emit(type="step", n=step, tool=tool, path=path, cmd=cmd, src=src)
                self.log({"kind": "step", "n": step, "tool": tool, "path": path, "cmd": cmd, "src": src})
                self.emit(**usage_payload())

                if tool == "chat":
                    self._answer(hist)
                    answered = True
                    break

                if tool == "read_file":
                    out = t_read_file(path)
                elif tool == "list_dir":
                    out = t_list_dir(path)
                elif tool == "make_dir":
                    out = t_make_dir(path)
                elif tool == "run_cmd":
                    if self.cfg.get("confirm_all") or not cmd_allowed(cmd):
                        if not self._confirm(cmd):
                            out = "ОТКАЗ: пользователь не разрешил команду"
                            self.emit(type="result", tool=tool, output=out)
                            hist.append("run_cmd(%s) → %s" % (cmd, out))
                            continue
                    out = t_run_cmd(cmd, should_stop=lambda: self.stop_flag)
                elif tool == "write_file":
                    folder = extract_folder(self.task)
                    page = is_page_task(self.task)
                    if not path and re.search(r"(запиш|записа|сохран)", self.task.lower()):
                        # продолжение диалога: «запиши в файл» после ответа ассистента
                        path = self._derive_filename()
                    if not path and page:
                        path = "index.html"     # страница без имени — привычный index.html
                    if not path:
                        pending_set(self.task, wait="path")
                        txt = ("Уточни имя файла — например: «создай файл index.html с текстом: …». "
                               "Имена файлов я не выдумываю.")
                        self.emit(type="answer_start", label="нужно уточнение")
                        self.emit(type="delta", text=txt)
                        self.emit(type="answer_end")
                        self.log({"kind": "answer", "text": txt, "src": "rule"})
                        self.final_text = txt
                        answered = True
                        break
                    if folder and not os.path.dirname(path):
                        t_make_dir(folder)
                        path = os.path.join(folder, path)
                    payload = extract_payload(self.task)
                    if payload:
                        payload = re.sub(r"\s+в\s+файл\s+\S+\s*$", "", payload).strip()
                    if not payload and re.search(r"(запиш|записа|сохран)", self.task.lower()) \
                            and not page:
                        payload = clean_content(last_bot_text(self.prior))
                    if payload:
                        self.emit(type="answer_start", label="содержимое файла (дословно)")
                        self.emit(type="delta", text=payload)
                        self.emit(type="answer_end")
                        content = payload
                    else:
                        system = PAGE_SYSTEM if page else WRITE_SYSTEM
                        label = "html-страница" if page else "содержимое файла"
                        self.emit(type="answer_start", label=label)
                        msgs = self._messages(system, [])
                        msgs[-1]["content"] += ("\n\nНужен файл %s. Выведи только его содержимое."
                                                % (path or "файл"))
                        raw = self._stream_text(msgs,
                                                max_tokens=self.cfg.get("answer_tokens", 700))
                        self.emit(type="answer_end")
                        content = clean_content(raw)
                        if is_echo(content, self.task):
                            content = extract_payload(self.task) or content
                    out = t_write_file(path, content) if not self.stop_flag else "ОТМЕНЕНО"
                    if page and not self.stop_flag and not content.rstrip().lower().endswith("</html>"):
                        self.emit(type="note", text="страница обрезана лимитом answer_tokens — "
                                                     "подними его в настройках или попроси «доделай»")
                    if not out.startswith(("ОШИБКА", "ОТКАЗ")):
                        pending_clear()
                else:
                    out = "ОШИБКА: неизвестный инструмент"

                self.emit(type="result", tool=tool, output=out)
                self.log({"kind": "result", "tool": tool, "output": out[:600]})
                hist.append("%s(%s) → %s" % (tool, path or cmd, out[:self.cfg["history_item_chars"]]))
                hist = hist[-max(1, self.cfg["history_turns"]):]

                det = deterministic_answer(tool, out, self.task, path)
                if det:
                    self.emit(type="answer_start", label="ответ")
                    self.emit(type="delta", text=det)
                    self.emit(type="answer_end")
                    self.log({"kind": "answer", "text": det, "src": "rule"})
                    self.final_text = det
                    answered = True
                    break

                if out.startswith(("ОШИБКА", "ОТКАЗ")):
                    if out in seen_outputs:
                        self.emit(type="note", text="ошибка повторяется — отвечаю тем, что есть")
                        break
                    seen_outputs.add(out)
                    continue
                break

            if not answered and not self.stop_flag:
                self._answer(hist)
        except Exception as e:
            self.log({"kind": "error", "error": repr(e)})
            self.emit(type="error", text="%s: %s" % (type(e).__name__, e))
        finally:
            if self.final_text and not self.stop_flag:
                if self.cont:
                    conv_append_bot_merge(self.final_text)
                else:
                    conv_append("user", self.question)
                    conv_append("bot", self.final_text)
            self.log({"kind": "finish", "answered": answered, "stopped": self.stop_flag})
            self.emit(**usage_payload())
            self.emit(type="end")
            self.finished = True


CURRENT = {"run": None}
CURRENT_LOCK = threading.Lock()


def current_busy():
    """Занят ли прогон. Зависшие (завершённые, но не убранные) — сбрасываем."""
    with CURRENT_LOCK:
        run = CURRENT.get("run")
        if run is None:
            return False
        idle = time.time() - (getattr(run, "started", 0) or 0)
        if getattr(run, "finished", False) or idle > 900:
            CURRENT["run"] = None
            return False
        return True


# ---------- HTTP ----------

class Handler(BaseHTTPRequestHandler):
    server_version = "miniagent"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    # --- config ---

    def _config_payload(self):
        models, err = list_models(S["base_url"])
        note = ""
        if err:
            note = "сервер моделей не ответил (%s)" % err
        return {
            "ok": True,
            "models": models,
            "ctx_note": note,
            **{k: S[k] for k in DEFAULTS},
        }

    def _handle_confirm(self, qs):
        rid = (qs.get("id") or [""])[0]
        ok = (qs.get("ok") or ["0"])[0] in ("1", "true", "yes")
        run = CURRENT.get("run")
        if run:
            with run.lock:
                entry = run.approvals.get(rid)
            if entry:
                entry["ok"] = ok
                entry["ev"].set()
        return self._send(200, json.dumps({"ok": True}))

    def do_GET(self):
        # любое исключение в обработчике иначе рвёт соединение, и браузер пишет
        # «TypeError: Failed to fetch» вместо понятной ошибки
        try:
            self._route_get()
        except (BrokenPipeError, ConnectionResetError):
            raise
        except Exception as e:
            self._server_error(e)

    def do_POST(self):
        try:
            self._route_post()
        except (BrokenPipeError, ConnectionResetError):
            raise
        except Exception as e:
            self._server_error(e)

    def _server_error(self, e):
        traceback.print_exc()
        try:
            self._send(500, json.dumps({"ok": False,
                                        "error": "%s: %s" % (type(e).__name__, e)},
                                       ensure_ascii=False))
        except Exception:
            pass

    def _route_get(self):
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            try:
                with open(UI_PATH, "r", encoding="utf-8") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            except Exception as e:
                return self._send(500, "ui.html не найден: %s" % e, "text/plain; charset=utf-8")
        if u.path == "/files":
            try:
                with open(FILES_UI_PATH, "r", encoding="utf-8") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            except Exception as e:
                return self._send(500, "files.html не найден: %s" % e, "text/plain; charset=utf-8")
        if u.path == "/models":
            try:
                with open(MODELS_UI_PATH, "r", encoding="utf-8") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            except Exception as e:
                return self._send(500, "models.html не найден: %s" % e, "text/plain; charset=utf-8")
        if u.path == "/api/config":
            return self._send(200, json.dumps(self._config_payload(), ensure_ascii=False))
        if u.path == "/api/history/reset":
            conv_reset()
            return self._send(200, json.dumps({"ok": True}))
        if u.path == "/api/sessions":
            return self._send(200, json.dumps({"items": sess_list(), "current": SESSION.get("id")},
                                              ensure_ascii=False))
        if u.path == "/api/session":
            return self._send(200, json.dumps({"id": SESSION.get("id"), "messages": conv_snapshot()},
                                              ensure_ascii=False))
        if u.path == "/api/files":
            return self._send(200, json.dumps({"files": files_list()}, ensure_ascii=False))
        if u.path == "/api/models/local":
            return self._send(200, json.dumps({"items": local_models(), "current": S["model"]},
                                              ensure_ascii=False))
        if u.path == "/api/system/default":
            return self._send(200, json.dumps({"chat": CHAT_SYSTEM,
                                               "chat_actions": CHAT_SYSTEM_ACTIONS,
                                               "short": CHAT_SYSTEM_SHORT,
                                               "short_actions": CHAT_SYSTEM_ACTIONS_SHORT},
                                              ensure_ascii=False))
        if u.path == "/api/hf/search":
            qs = parse_qs(u.query)
            q = (qs.get("q") or [""])[0]
            try:
                min_mb = float((qs.get("min") or ["0"])[0] or 0)
                max_mb = float((qs.get("max") or ["0"])[0] or 0)
            except ValueError:
                min_mb = max_mb = 0
            res = hf_search(q, min_mb, max_mb)
            return self._send(200 if res.get("ok") else 502,
                              json.dumps(res, ensure_ascii=False))
        if u.path == "/api/hf/progress":
            return self._send(200, json.dumps({"items": hf_progress(),
                                               "dir": MODELS_DIR,
                                               "current": S["model"],
                                               "local": local_models()},
                                              ensure_ascii=False))
        if u.path == "/api/tree":
            rel = (parse_qs(u.query).get("path") or [""])[0]
            data = tree_list(rel)
            if data is None:
                return self._send(404, json.dumps({"ok": False, "error": "папки нет"}))
            return self._send(200, json.dumps(data, ensure_ascii=False))
        if u.path == "/api/text":
            rel = (parse_qs(u.query).get("path") or [""])[0]
            return self._send(200, json.dumps(read_text_file(rel), ensure_ascii=False))
        if u.path == "/api/raw":
            rel = (parse_qs(u.query).get("path") or [""])[0]
            full = safe_path(rel)
            if not full or not os.path.isfile(full):
                return self._send(404, json.dumps({"ok": False, "error": "файла нет"}))
            try:
                with open(full, "rb") as f:
                    data = f.read(8 * 1024 * 1024)
            except OSError as e:
                return self._send(500, json.dumps({"ok": False, "error": str(e)}))
            ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/json", "application/javascript"):
                ctype += "; charset=utf-8"
            return self._send(200, data, ctype)
        if u.path == "/api/trash":
            return self._send(200, json.dumps({"items": trash_list()}, ensure_ascii=False))
        if u.path == "/api/stream":
            return self._stream(parse_qs(u.query))
        if u.path == "/api/confirm":
            return self._handle_confirm(parse_qs(u.query))
        if u.path == "/api/usage":
            return self._send(200, json.dumps(usage_payload(), ensure_ascii=False))
        if u.path == "/api/state":
            run = CURRENT.get("run")
            return self._send(200, json.dumps({"busy": current_busy(),
                                               "finished": getattr(run, "finished", None)}))
        if u.path == "/api/reset":
            with CURRENT_LOCK:
                run = CURRENT.get("run")
                CURRENT["run"] = None
            if run:
                run.stop_flag = True
            return self._send(200, json.dumps({"ok": True, "was_busy": run is not None}))
        if u.path == "/api/stop":
            run = CURRENT.get("run")
            if run:
                run.stop_flag = True
            return self._send(200, json.dumps({"ok": True}))
        self._send(404, json.dumps({"error": "not found"}))

    def _route_post(self):
        u = urlparse(self.path)
        if u.path == "/api/config":
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            except Exception as e:
                return self._send(400, json.dumps({"ok": False, "error": "bad json: %s" % e}))
            global S
            S = save_settings(body)
            return self._send(200, json.dumps({"ok": True, "settings": S}, ensure_ascii=False))
        if u.path == "/api/confirm":
            return self._handle_confirm(parse_qs(u.query))
        if u.path == "/api/upload":
            qs = parse_qs(u.query)
            raw = (qs.get("name") or ["file"])[0]
            sub = (qs.get("dir") or [""])[0]
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if length <= 0:
                return self._send(400, json.dumps({"ok": False, "error": "пустой файл"}))
            if length > MAX_UPLOAD:
                return self._send(413, json.dumps({"ok": False, "error": "файл больше 50 МБ"}))
            name = upload_name(raw)
            base = safe_path(sub) if sub else SANDBOX
            if not base or not os.path.isdir(base):
                base = SANDBOX
            dest = os.path.join(base, name)
            try:
                os.makedirs(base, exist_ok=True)
                left = length
                with open(dest, "wb") as f:
                    while left > 0:
                        chunk = self.rfile.read(min(65536, left))
                        if not chunk:
                            break
                        f.write(chunk)
                        left -= len(chunk)
                size = os.path.getsize(dest)
            except Exception as e:
                return self._send(500, json.dumps({"ok": False, "error": str(e)}))
            return self._send(200, json.dumps({"ok": True, "name": name,
                                               "path": os.path.relpath(dest, SANDBOX),
                                               "size": size}, ensure_ascii=False))
        if u.path == "/api/trash":
            rel = (parse_qs(u.query).get("path") or [""])[0]
            res = trash_add(rel)
            return self._send(200 if res.get("ok") else 400, json.dumps(res, ensure_ascii=False))
        if u.path == "/api/restore":
            tid = (parse_qs(u.query).get("id") or [""])[0]
            res = trash_restore(tid)
            return self._send(200 if res.get("ok") else 400, json.dumps(res, ensure_ascii=False))
        if u.path == "/api/mkdir":
            rel = (parse_qs(u.query).get("path") or [""])[0]
            out = t_make_dir(rel)
            ok = not out.startswith("ОШИБКА")
            return self._send(200 if ok else 400, json.dumps({"ok": ok, "message": out}, ensure_ascii=False))
        if u.path == "/api/newfile":
            rel = (parse_qs(u.query).get("path") or [""])[0]
            out = t_new_file(rel)
            ok = not out.startswith("ОШИБКА")
            return self._send(200 if ok else 400, json.dumps({"ok": ok, "message": out}, ensure_ascii=False))
        if u.path == "/api/file/save":
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            except Exception as e:
                return self._send(400, json.dumps({"ok": False, "error": "bad json: %s" % e}))
            res = save_text_file(str(body.get("path") or ""), body.get("text"))
            return self._send(200 if res.get("ok") else 400, json.dumps(res, ensure_ascii=False))
        if u.path == "/api/file/run":
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            except Exception as e:
                return self._send(400, json.dumps({"ok": False, "error": "bad json: %s" % e}))
            res = run_file(str(body.get("path") or ""))
            return self._send(200 if res.get("ok") else 400, json.dumps(res, ensure_ascii=False))
        if u.path == "/api/hf/download":
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            except Exception as e:
                return self._send(400, json.dumps({"ok": False, "error": "bad json: %s" % e}))
            res = hf_download(str(body.get("repo") or ""), str(body.get("file") or ""))
            return self._send(200 if res.get("ok") else 400, json.dumps(res, ensure_ascii=False))
        if u.path == "/api/hf/cancel":
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            except Exception as e:
                return self._send(400, json.dumps({"ok": False, "error": "bad json: %s" % e}))
            res = hf_cancel(str(body.get("id") or ""))
            return self._send(200 if res.get("ok") else 400, json.dumps(res, ensure_ascii=False))
        if u.path == "/api/sessions/new":
            sid = sess_new()
            return self._send(200, json.dumps({"ok": True, "id": sid}))
        if u.path == "/api/sessions/open":
            sid = (parse_qs(u.query).get("id") or [""])[0]
            res = sess_open(sid)
            return self._send(200 if res.get("ok") else 400, json.dumps(res, ensure_ascii=False))
        if u.path == "/api/sessions/delete":
            sid = (parse_qs(u.query).get("id") or [""])[0]
            res = sess_delete(sid)
            return self._send(200 if res.get("ok") else 400, json.dumps(res, ensure_ascii=False))
        if u.path == "/api/sessions/clear":
            sid = (parse_qs(u.query).get("id") or [""])[0]
            res = sess_clear(sid)
            return self._send(200 if res.get("ok") else 400, json.dumps(res, ensure_ascii=False))
        if u.path == "/api/model/switch":
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            except Exception as e:
                return self._send(400, json.dumps({"ok": False, "error": "bad json: %s" % e}))
            res = switch_model(str(body.get("file") or ""))
            return self._send(200 if res.get("ok") else 400, json.dumps(res, ensure_ascii=False))
        if u.path == "/api/save":
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            except Exception as e:
                return self._send(400, json.dumps({"ok": False, "error": "bad json: %s" % e}))
            path = str(body.get("path") or "").strip().strip('"').strip("'")
            content = body.get("content")
            mode = str(body.get("mode") or "write").lower()
            if not path:
                return self._send(400, json.dumps({"ok": False, "error": "укажи имя файла"},
                                                  ensure_ascii=False))
            if not isinstance(content, str) or not content:
                return self._send(400, json.dumps({"ok": False, "error": "нечего сохранять"},
                                                  ensure_ascii=False))
            if len(content) > 500_000:
                return self._send(413, json.dumps({"ok": False, "error": "текст больше 500 КБ"},
                                                  ensure_ascii=False))
            full = safe_path(path)
            if not full:
                return self._send(400, json.dumps({"ok": False, "error": "недопустимый путь"},
                                                  ensure_ascii=False))
            if os.path.isdir(full):
                return self._send(400, json.dumps({"ok": False, "error": "это папка, укажи файл"},
                                                  ensure_ascii=False))
            append = mode == "append"
            try:
                os.makedirs(os.path.dirname(full) or SANDBOX, exist_ok=True)
                sep = "\n" if append and os.path.exists(full) and os.path.getsize(full) > 0 else ""
                with open(full, "a" if append else "w", encoding="utf-8") as f:
                    if sep:
                        f.write(sep)
                    f.write(content)
            except OSError as e:
                return self._send(500, json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
            return self._send(200, json.dumps({"ok": True, "path": rel_path(full),
                                               "size": os.path.getsize(full),
                                               "appended": append}, ensure_ascii=False))
        if u.path == "/api/exec":
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            except Exception as e:
                return self._send(400, json.dumps({"ok": False, "error": "bad json: %s" % e}))
            cmd = str(body.get("cmd") or "").strip()
            lang = str(body.get("lang") or "").strip().lower()
            force = (parse_qs(u.query).get("force") or ["0"])[0] in ("1", "true", "yes")
            if not cmd:
                return self._send(400, json.dumps({"ok": False, "error": "пустая команда"},
                                                  ensure_ascii=False))
            if lang in PY_LANGS:
                # блок кода из ответа модели: запускаем интерпретатором, а не как shell
                cmd = "python3 -c " + shlex.quote(cmd)
            elif lang in SH_LANGS:
                # многострочный bash: пайпы и && должны работать
                cmd = "bash -c " + shlex.quote(cmd)
            elif not force and not cmd_allowed(cmd):
                return self._send(403, json.dumps({"ok": False, "need_confirm": True,
                                                   "error": "команда не в белом списке"},
                                                  ensure_ascii=False))
            out = t_run_cmd(cmd)
            ok = not out.startswith(("ОШИБКА", "ОТКАЗ"))
            return self._send(200 if ok else 400,
                              json.dumps({"ok": ok, "output": out, "cmd": cmd}, ensure_ascii=False))
        self._send(404, json.dumps({"error": "not found"}))

    def _stream(self, qs):
        text = (qs.get("q") or [""])[0].strip()
        cont = (qs.get("cont") or ["0"])[0] in ("1", "true", "yes")
        if not text and not cont:
            return self._send(400, json.dumps({"error": "empty q"}))
        if current_busy():
            return self._send(409, json.dumps({"error": "занято, дождись ответа"}))

        run = Run(text, cont=cont)
        with CURRENT_LOCK:
            if CURRENT.get("run") is not None:
                return self._send(409, json.dumps({"error": "занято, дождись ответа"}))
            CURRENT["run"] = run
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        threading.Thread(target=run.run, daemon=True).start()
        try:
            while True:
                try:
                    ev = run.q.get(timeout=5)
                except queue.Empty:
                    if run.finished:
                        break
                    try:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError):
                        run.stop_flag = True
                        break
                    continue
                self.wfile.write(("data: " + json.dumps(ev, ensure_ascii=False) + "\n\n").encode("utf-8"))
                self.wfile.flush()
                if ev.get("type") == "end":
                    break
        except (BrokenPipeError, ConnectionResetError):
            run.stop_flag = True
        finally:
            with CURRENT_LOCK:
                if CURRENT.get("run") is run:
                    CURRENT["run"] = None


def main():
    os.makedirs(SANDBOX, exist_ok=True)
    os.makedirs(LOGDIR, exist_ok=True)
    if not os.path.exists(SETTINGS_PATH):
        save_settings(dict(DEFAULTS))
    # после перезапуска продолжаем последний диалог: иначе UI покажет историю из
    # localStorage, а модель будет знать пустую сессию — «не помнит диалог»
    items = sess_list()
    if items:
        sess_open(items[0]["id"])
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    srv.daemon_threads = True
    print("mini agent")
    print("  модель : %s" % S["model"])
    print("  сервер : %s" % S["base_url"])
    print("  песочн.: %s" % SANDBOX)
    print("  открыть: http://127.0.0.1:%d/" % PORT)
    print("  Ctrl+C — стоп")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nстоп")


if __name__ == "__main__":
    main()
