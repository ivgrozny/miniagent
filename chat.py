#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Терминальный интерфейс мини-агента (stdlib, без зависимостей).

Работает поверх уже запущенного agent_web.py по HTTP: чат со стримом,
действия над последним ответом (сохранить / выполнить / продолжить / копировать),
команды для сессий, файлов и настроек.

    python3 chat.py                  # интерактивно
    python3 chat.py "вопрос"         # один запрос и выход
    python3 chat.py --url http://127.0.0.1:8090
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

try:                      # история ввода стрелками, если модуль есть
    import readline  # noqa: F401
except Exception:
    pass

DEFAULT_URL = os.environ.get("AGENT_URL", "http://127.0.0.1:8090")


# ---------- цвет ----------

class C:
    on = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None
    dim = "\033[2m" if on else ""
    bold = "\033[1m" if on else ""
    cyan = "\033[36m" if on else ""
    green = "\033[32m" if on else ""
    yellow = "\033[33m" if on else ""
    red = "\033[31m" if on else ""
    off = "\033[0m" if on else ""


# ---------- блоки кода (как в ui.html) ----------

import re  # noqa: E402

FENCE = re.compile(r"```([\w+.-]*)[ \t]*\n(.*?)(?:\n```|$)", re.S)
EXEC_LANGS = {"bash", "sh", "shell", "zsh", "console", "python", "py", "python3"}
EXT = {"html": "index.html", "htm": "index.html", "python": "script.py", "py": "script.py",
       "bash": "script.sh", "sh": "script.sh", "shell": "script.sh", "zsh": "script.sh",
       "javascript": "script.js", "js": "script.js", "json": "data.json", "yaml": "config.yaml",
       "css": "style.css", "sql": "query.sql", "md": "заметка.md", "markdown": "заметка.md"}


def parse_blocks(text):
    out = []
    for m in FENCE.finditer(text or ""):
        code = (m.group(2) or "").rstrip()
        if code.strip():
            out.append({"lang": (m.group(1) or "").lower(), "code": code})
    return out


def is_html_block(b):
    return b["lang"] in ("html", "htm") or re.match(r"\s*<(!doctype|html|head|body)", b["code"], re.I)


def suggest_name(blocks, text=""):
    for b in blocks:
        if is_html_block(b):
            return "index.html"
        if EXT.get(b["lang"]):
            return EXT[b["lang"]]
    return "index.html" if re.match(r"\s*<(!doctype|html)", text or "", re.I) else "ответ.txt"


# ---------- HTTP ----------

class Agent:
    def __init__(self, base):
        self.base = base.rstrip("/")

    def _req(self, path, data=None):
        body = json.dumps(data).encode("utf-8") if data is not None else None
        req = urllib.request.Request(self.base + path, data=body,
                                     headers={"Content-Type": "application/json"} if body else {})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))

    def get(self, path):
        return self._req(path)

    def post(self, path, data=None):
        return self._req(path, data if data is not None else {})

    def stream(self, q=None, cont=False):
        params = {"cont": "1"} if cont else {"q": q or ""}
        url = self.base + "/api/stream?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={"Accept": "text/event-stream"})
        with urllib.request.urlopen(req, timeout=1800) as r:
            for raw in r:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                try:
                    yield json.loads(line[5:].strip())
                except ValueError:
                    continue


# ---------- печать ----------

def say(s=""):
    print(s)


def hr():
    print(C.dim + "─" * min(shutil.get_terminal_size((80, 20)).columns, 72) + C.off)


def short(text, n=140):
    t = " ".join((text or "").split())
    return t if len(t) <= n else t[:n - 1] + "…"


def show_usage(u):
    pct = u.get("pct_limit") or u.get("pct") or 0
    return "контекст %s%% (%s / %s)" % (round(pct), u.get("used", 0), u.get("limit", 0))


# ---------- действия ----------

class App:
    def __init__(self, agent, quiet=False):
        self.a = agent
        self.quiet = quiet
        self.last = ""          # последний ответ ассистента
        self.last_blocks = []

    # --- один запрос ---
    def ask(self, text, cont=False):
        self.last_blocks = []
        acc = []
        started = False
        try:
            for ev in self.a.stream(q=None if cont else text, cont=cont):
                t = ev.get("type")
                if t == "step":
                    if not self.quiet and ev.get("tool") != "chat":
                        args = " ".join(x for x in (
                            ("path=" + ev["path"]) if ev.get("path") else "",
                            ("cmd=" + ev["cmd"]) if ev.get("cmd") else "") if x)
                        sys.stdout.write(C.yellow + "· шаг: %s %s%s\n" % (
                            ev.get("tool"), args, " [правило]" if ev.get("src") == "rule" else "") + C.off)
                elif t == "note":
                    sys.stdout.write(C.yellow + "· " + str(ev.get("text")) + "\n" + C.off)
                elif t == "error":
                    sys.stdout.write(C.red + "! " + str(ev.get("text")) + "\n" + C.off)
                elif t == "answer_start":
                    started = True
                    label = ev.get("label")
                    if label and not cont:
                        sys.stdout.write(C.dim + "⟳ " + label + "\n" + C.off)
                elif t == "delta":
                    piece = ev.get("text") or ""
                    acc.append(piece)
                    sys.stdout.write(piece)
                    sys.stdout.flush()
                elif t == "result":
                    if not self.quiet:
                        out = (ev.get("output") or "").strip()
                        if out:
                            sys.stdout.write(C.dim + "  → " + short(out, 300) + "\n" + C.off)
                elif t == "usage":
                    pass
            if acc:
                sys.stdout.write("\n")
            new = "".join(acc).strip()
            if cont and new:
                self.last = (self.last + "\n" + new).strip()
                print(C.dim + "· дописано к ответу" + C.off)
            else:
                self.last = new
            self.last_blocks = parse_blocks(self.last)
            if self.last:
                self.hints()
            return self.last
        except urllib.error.HTTPError as e:
            if e.code == 409:
                print(C.red + "! сервер занят: дождись конца текущего ответа" + C.off)
            else:
                try:
                    detail = e.read().decode("utf-8", "replace")
                except Exception:
                    detail = ""
                print(C.red + "! HTTP %d %s" % (e.code, detail[:200]) + C.off)
        except KeyboardInterrupt:
            print(C.yellow + "\n· останавливаю…" + C.off)
            try:
                self.a.post("/api/stop")
            except Exception:
                pass
        except urllib.error.URLError as e:
            print(C.red + "! сервер недоступен (%s). Запусти: bash ~/miniagent/start.sh" % e.reason + C.off)
        return ""

    def hints(self):
        acts = []
        if self.last:
            acts.append("s сохранить")
        if any(b["lang"] in EXEC_LANGS for b in self.last_blocks):
            acts.append("r выполнить")
        if self.last:
            acts.append("c продолжить")
            acts.append("y копировать")
        if acts:
            print(C.dim + "  " + " · ".join(acts) + " · /help" + C.off)

    # --- сохранить ---
    def save(self):
        if not self.last:
            print("нечего сохранять"); return
        opts = []
        for i, b in enumerate(self.last_blocks):
            opts.append(("блок %d%s" % (i + 1, " (%s)" % b["lang"] if b["lang"] else ""), b["code"]))
        opts.append(("весь ответ", self.last))
        if len(opts) > 1:
            for i, (label, code) in enumerate(opts, 1):
                print("  %d) %s — %s" % (i, label, short(code, 70)))
            choice = input("что сохранить? [%d]: " % len(opts)).strip()
            idx = int(choice) - 1 if choice.isdigit() else len(opts) - 1
            if not 0 <= idx < len(opts):
                idx = len(opts) - 1
        else:
            idx = 0
        content = opts[idx][1]
        default = suggest_name(self.last_blocks, self.last)
        name = input("имя файла [%s]: " % default).strip() or default
        append = input("дописать в конец, если файл есть? [y/N]: ").strip().lower() in ("y", "д")
        try:
            d = self.a.post("/api/save", {"path": name, "content": content,
                                          "mode": "append" if append else "write"})
        except urllib.error.HTTPError as e:
            print(C.red + "! " + e.read().decode("utf-8", "replace")[:200] + C.off); return
        if d.get("ok"):
            print(C.green + ("дописано: " if d.get("appended") else "сохранено: ") +
                  d["path"] + " (%d Б)" % d["size"] + C.off)
        else:
            print(C.red + "! " + str(d.get("error")) + C.off)

    # --- выполнить ---
    def run(self):
        blocks = [b for b in self.last_blocks if b["lang"] in EXEC_LANGS]
        if not blocks:
            print("в ответе нет bash/python-блока для выполнения"); return
        b = blocks[0]
        if len(blocks) > 1:
            for i, x in enumerate(blocks, 1):
                print("  %d) %s — %s" % (i, x["lang"], short(x["code"], 70)))
            c = input("какой блок выполнить? [1]: ").strip()
            b = blocks[int(c) - 1] if c.isdigit() and 0 < int(c) <= len(blocks) else blocks[0]
        print(C.yellow + b["code"] + C.off)
        if input("выполнить в песочнице? [y/N]: ").strip().lower() not in ("y", "д"):
            return
        try:
            d = self.a.post("/api/exec", {"cmd": b["code"], "lang": b["lang"]})
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            try:
                d = json.loads(body)
            except ValueError:
                print(C.red + "! " + body[:200] + C.off); return
            if e.code == 403 and d.get("need_confirm"):
                if input("команда не в белом списке. Всё равно выполнить? [y/N]: ").strip().lower() not in ("y", "д"):
                    return
                d = self.a.post("/api/exec?force=1", {"cmd": b["code"], "lang": b["lang"]})
            else:
                print(C.red + "! " + str(d.get("error")) + C.off); return
        print(C.dim + (d.get("output") or "") + C.off)

    # --- копировать ---
    def copy(self):
        if not self.last:
            return
        tool = shutil.which("termux-clipboard-set")
        if tool:
            p = subprocess.run([tool], input=self.last.encode("utf-8"))
            print(C.green + ("скопировано в буфер" if p.returncode == 0 else "не удалось скопировать") + C.off)
        else:
            print("termux-clipboard-set не найден (pkg install termux-api). Текст выше можно выделить самому.")


# ---------- команды ----------

WELCOME = """\
мини-агент в терминале. Обычный текст — вопрос; действия после ответа:
  s сохранить · r выполнить · c продолжить · y копировать
  /help — команды, /exit — выход
"""

HELP = """\
действия над последним ответом:
  s              сохранить блок/ответ в песочницу
  r              выполнить bash/python-блок
  c              продолжить ответ с места обрыва
  y              скопировать ответ в буфер

команды:
  /new           новая сессия
  /sessions      список сессий
  /open <id>     открыть сессию
  /files         файлы в песочнице
  /cat <путь>    показать файл
  /models        модели в ~/models
  /model         выбрать модель для llama-server
  /config        текущие настройки
  /set k=v       изменить настройку (например /set answer_tokens=400)
  /usage         заполнение контекста
  /stop          остановить текущий прогон
  /help          эта справка
  /exit          выход
"""


def show_session(app, n=3):
    d = app.a.get("/api/session")
    msgs = d.get("messages") or []
    if not msgs:
        print(C.dim + "новая сессия" + C.off)
        return
    print(C.dim + "сессия %s, сообщений %d:" % (d.get("id"), len(msgs)) + C.off)
    for m in msgs[-n:]:
        mark = "вы" if m.get("role") == "user" else "бот"
        print(C.dim + "  %s: %s" % (mark, short(m.get("text"), 110)) + C.off)


def main():
    ap = argparse.ArgumentParser(description="терминальный клиент мини-агента")
    ap.add_argument("prompt", nargs="*", help="один запрос; без него — интерактивный режим")
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--quiet", action="store_true", help="не печатать шаги и заметки")
    args = ap.parse_args()

    agent = Agent(args.url)
    app = App(agent, quiet=args.quiet)

    try:
        cfg = agent.get("/api/config")
    except Exception:
        print(C.red + "! агент не отвечает на %s\n  запусти: bash ~/miniagent/start.sh" % args.url + C.off)
        return 2

    if args.prompt:
        app.ask(" ".join(args.prompt))
        return 0

    print(C.bold + WELCOME + C.off)
    print(C.dim + "модель: %s · авто-правила: %s" % (
        cfg.get("model", "?"), "вкл" if cfg.get("auto_actions") else "выкл") + C.off)
    show_session(app)
    hr()

    while True:
        try:
            line = input(C.bold + "› " + C.off).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line:
            continue
        low = line.lower()
        try:
            if low in ("/exit", "/quit", "exit", "quit"):
                break
            elif low == "/help":
                print(HELP)
            elif low == "/new":
                agent.post("/api/sessions/new")
                app.last = ""; app.last_blocks = []
                print(C.green + "новая сессия" + C.off)
            elif low == "/sessions":
                d = agent.get("/api/sessions")
                for it in d.get("items") or []:
                    print("  %s  %-40s %d сообщ." % (it["id"], short(it.get("title"), 40), it.get("count", 0)))
            elif low.startswith("/open"):
                sid = line.split(maxsplit=1)[1] if len(line.split()) > 1 else ""
                if not sid:
                    print("укажи id: /open 20261208-175441-4636"); continue
                d = agent.post("/api/sessions/open?id=" + urllib.parse.quote(sid))
                if d.get("ok"):
                    app.last = ""; app.last_blocks = []
                    show_session(app, 4)
                else:
                    print(C.red + "! " + str(d.get("error")) + C.off)
            elif low == "/files":
                for f in agent.get("/api/files").get("files") or []:
                    print("  " + f)
            elif low in ("/models", "/model"):
                d = agent.get("/api/models/local")
                items = d.get("items") or []
                cur = d.get("current") or ""
                if not items:
                    print("в ~/models нет .gguf"); continue
                for i, it in enumerate(items, 1):
                    mark = "  ← текущая" if it["name"] == cur else ""
                    print("  %d) %s (%d МБ)%s" % (i, it["name"], it["size"] // 1048576, mark))
                if low == "/models":
                    continue
                c = input("номер модели для переключения (Enter — отмена): ").strip()
                if not c:
                    continue
                if not c.isdigit() or not 0 < int(c) <= len(items):
                    print("нет такого номера"); continue
                print("переключаю, это до 90 секунд…")
                res = agent.post("/api/model/switch", {"file": items[int(c) - 1]["name"]})
                if res.get("ok"):
                    cfg["model"] = res.get("model", "")
                    print(C.green + "готово: " + str(res.get("model")) + C.off)
                else:
                    print(C.red + "! " + str(res.get("error")) + C.off)
            elif low.startswith("/cat"):
                path = line.split(maxsplit=1)[1] if len(line.split()) > 1 else ""
                d = agent.get("/api/text?path=" + urllib.parse.quote(path))
                print(d.get("text") if d.get("ok") else C.red + str(d.get("error")) + C.off)
            elif low == "/config":
                keys = ("model", "base_url", "auto_actions", "answer_tokens", "dialog_turns",
                        "context_tokens", "window_tokens", "temperature", "cmd_timeout",
                        "system_prompt")
                shown = {k: cfg.get(k) for k in keys}
                sp = (shown.get("system_prompt") or "").strip()
                shown["system_prompt"] = (sp[:70] + "…") if len(sp) > 70 else sp
                print(json.dumps(shown, ensure_ascii=False, indent=2))
            elif low.startswith("/set"):
                arg = line.split(maxsplit=1)[1] if len(line.split()) > 1 else ""
                if "=" not in arg:
                    print("формат: /set answer_tokens=400"); continue
                k, v = [x.strip() for x in arg.split("=", 1)]
                if v.lower() in ("true", "false"):
                    v = v.lower() == "true"
                elif re.fullmatch(r"-?\d+", v):
                    v = int(v)
                else:
                    try:
                        v = float(v)
                    except ValueError:
                        pass
                cfg = agent.post("/api/config", {k: v}).get("settings") or cfg
                print(C.green + "%s = %s" % (k, cfg.get(k)) + C.off)
            elif low == "/usage":
                print(show_usage(agent.get("/api/usage")))
            elif low == "/stop":
                agent.post("/api/stop")
                print("остановлено")
            elif low in ("s", "r", "c", "y"):
                if not app.last:
                    print("сначала задай вопрос"); continue
                if low == "s":
                    app.save()
                elif low == "r":
                    app.run()
                elif low == "c":
                    app.ask("", cont=True)
                elif low == "y":
                    app.copy()
            elif line.startswith("/"):
                print("неизвестная команда, /help")
            else:
                app.ask(line)
        except urllib.error.HTTPError as e:
            print(C.red + "! HTTP %d: %s" % (e.code, e.read().decode("utf-8", "replace")[:200]) + C.off)
        except urllib.error.URLError as e:
            print(C.red + "! нет связи с агентом: %s" % e.reason + C.off)
        except KeyboardInterrupt:
            print()
        hr()
    return 0


if __name__ == "__main__":
    sys.exit(main())
