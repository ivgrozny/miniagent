"""Офлайн-проверки: редактор файлов, запуск, свой системный промпт, поиск по HuggingFace."""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BOX = tempfile.mkdtemp(prefix="minibox-")
os.environ["AGENT_SANDBOX"] = BOX
sys.path.insert(0, HERE)
import agent_web as A

fails = []


def ok(name, cond, info=""):
    print(("OK  " if cond else "FAIL"), name, "" if cond else info)
    if not cond:
        fails.append(name)


def eq(name, got, want):
    cond = got == want
    print(("OK  " if cond else "FAIL"), name, "->", repr(got), "" if cond else ("(ждали %r)" % (want,)))
    if not cond:
        fails.append(name)


# ---------- редактор ----------
r = A.save_text_file("заметка.txt", "привет\nмир")
ok("сохранение текста", r.get("ok") and r.get("size") == len("привет\nмир".encode("utf-8")), r)
eq("перечитывание", A.read_text_file("заметка.txt").get("text"), "привет\nмир")
ok("пустой файл разрешён", A.save_text_file("пусто.txt", "").get("ok")
   and os.path.getsize(os.path.join(BOX, "пусто.txt")) == 0)
ok("выход из песочницы закрыт", not A.save_text_file("../вне.txt", "x").get("ok"))
os.makedirs(os.path.join(BOX, "папка"), exist_ok=True)
ok("папка не перезаписывается", not A.save_text_file("папка", "x").get("ok"))

# ---------- запуск ----------
A.save_text_file("hi.py", "print('привет из python')\n")
r = A.run_file("hi.py")
ok("python запускается", r.get("ok") and "привет из python" in r.get("output", ""), r)
A.save_text_file("hi.sh", "echo shell-ok\n")
r = A.run_file("hi.sh")
ok("bash запускается", r.get("ok") and "shell-ok" in r.get("output", ""), r)
A.save_text_file("err.py", "raise SystemExit(3)\n")
r = A.run_file("err.py")
ok("ненулевой код возврата", r.get("exit") == 3 and not r.get("ok"), r)
A.save_text_file("note.txt", "x")
ok("txt не запускается", not A.run_file("note.txt").get("ok"))
ok("нет файла — понятная ошибка", "нет" in A.run_file("нет.py").get("error", ""))

# ---------- системный промпт ----------
A.S["system_prompt"] = "Ты пират. Отвечай коротко."
eq("свой промпт используется", A.chat_system(), "Ты пират. Отвечай коротко.")
A.S["system_prompt"] = ""
ok("пустое поле возвращает встроенный", A.chat_system().startswith("Ты локальный"), A.chat_system()[:30])

# ---------- HuggingFace: сеть подменяется ----------
orig = A.hf_json


def fake(url, timeout=25):
    if "/models?" in url:
        return [{"id": "org/small-gguf", "downloads": 10, "likes": 1,
                 "lastModified": "2026-01-01T00:00:00Z"},
                {"id": "org/big-gguf", "downloads": 5, "likes": 0,
                 "lastModified": "2026-01-01T00:00:00Z"}]
    if "small-gguf" in url:
        return [{"type": "file", "path": "m-Q4.gguf", "size": 300 * 1048576},
                {"type": "file", "path": "m-Q8.gguf", "size": 900 * 1048576},
                {"type": "file", "path": "README.md", "size": 1000}]
    return [{"type": "directory", "path": "sub"},
            {"type": "file", "path": "big-Q4.gguf", "size": 4 * 1024 * 1048576}]


A.hf_json = fake
A.HF_CACHE.clear()
res = A.hf_search("test", 0, 1024)
eq("фильтр «до 1 ГБ»", [i["repo"] for i in res.get("items", [])], ["org/small-gguf"])
eq("в выдаче только .gguf", [f["path"] for f in res["items"][0]["files"]], ["m-Q4.gguf", "m-Q8.gguf"])
res = A.hf_search("test", 3 * 1024, 0)
eq("фильтр «от 3 ГБ»", [i["repo"] for i in res.get("items", [])], ["org/big-gguf"])
res = A.hf_search("test", 0, 100)
eq("узкий диапазон — пусто", res.get("items"), [])
A.hf_json = orig

# ---------- загрузка: защита ----------
eq("не .gguf отклоняется", A.hf_download("org/repo", "README.md").get("ok"), False)
eq("плохой repo отклоняется", A.hf_download("../etc", "x.gguf").get("ok"), False)
os.makedirs(A.MODELS_DIR, exist_ok=True)
dup = os.path.join(A.MODELS_DIR, "test-dup.gguf")
existed = os.path.exists(dup)
open(dup, "a").close()
eq("существующий файл не качается", A.hf_download("org/repo", "test-dup.gguf").get("ok"), False)
if not existed:
    os.remove(dup)

shutil.rmtree(BOX, ignore_errors=True)

# ---------- исключение в обработчике не рвёт соединение ----------
import contextlib
import io
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

srv = ThreadingHTTPServer(("127.0.0.1", 0), A.Handler)
srv.daemon_threads = True
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
orig_search = A.hf_search
A.hf_search = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("бум"))
try:
    with contextlib.redirect_stderr(io.StringIO()):
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/api/hf/search?q=x" % port, timeout=10)
            ok("исключение обработчика → ответ, а не обрыв", False, "ответ 200 без ошибки")
        except urllib.error.HTTPError as e:
            body = json.loads(e.read().decode("utf-8"))
            ok("исключение обработчика → JSON 500", e.code == 500 and "бум" in body.get("error", ""), body)
        except Exception as e:
            ok("исключение обработчика → ответ, а не обрыв", False, repr(e))
finally:
    A.hf_search = orig_search
    srv.shutdown()

print()
if fails:
    print("ИТОГ: FAIL", len(fails), fails)
    sys.exit(1)
print("ИТОГ: всё ок")
