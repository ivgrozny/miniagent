#!/usr/bin/env python3
"""Проверка файлового менеджера и сессий (страница /files и /api/sessions)."""
import json
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:8090"
ok_count = fail_count = 0


def req(path, method="GET", data=None, ctype=None):
    r = urllib.request.Request(BASE + path, method=method, data=data)
    if ctype:
        r.add_header("Content-Type", ctype)
    with urllib.request.urlopen(r, timeout=60) as resp:
        body = resp.read().decode("utf-8", "replace")
        return resp.status, body


def check(name, cond, extra=""):
    global ok_count, fail_count
    if cond:
        ok_count += 1
        print("PASS", name, extra)
    else:
        fail_count += 1
        print("FAIL", name, extra)


def stream(q):
    url = BASE + "/api/stream?q=" + urllib.parse.quote(q)
    types = []
    with urllib.request.urlopen(url, timeout=120) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if line.startswith("data:"):
                types.append(json.loads(line[5:])["type"])
    return types


def q(s):
    return urllib.parse.quote(s)


# --- страница файлов ---
st, body = req("/files")
check("/files отдаётся", st == 200 and "Файлы" in body)

st, body = req("/api/tree")
tree = json.loads(body)
check("/api/tree корень", "dirs" in tree and "files" in tree, "файлов: %d" % len(tree.get("files", [])))

# --- создание ---
st, body = req("/api/mkdir?path=" + q("Тест Папка"), "POST")
check("создание папки", st == 200 and json.loads(body).get("ok"), body[:80])

st, body = req("/api/newfile?path=" + q("Тест Папка/файл.txt"), "POST")
check("создание файла", st == 200 and json.loads(body).get("ok"), body[:80])

st, body = req("/api/tree?path=" + q("Тест Папка"))
inner = json.loads(body)
check("файл виден в папке", any(f["name"] == "файл.txt" for f in inner.get("files", [])))

# --- содержимое ---
st, body = req("/api/text?path=" + q("notes.txt"))
check("/api/text читает", json.loads(body).get("ok") is True)

st, body = req("/api/raw?path=" + q("notes.txt"))
check("/api/raw отдаёт", st == 200 and "первая строка" in body)

# --- корзина ---
st, body = req("/api/trash?path=" + q("Тест Папка/файл.txt"), "POST")
d = json.loads(body)
check("в корзину", st == 200 and d.get("ok"), body[:80])
tid = d.get("id")

st, body = req("/api/tree?path=" + q("Тест Папка"))
inner = json.loads(body)
check("файла больше нет в папке", not any(f["name"] == "файл.txt" for f in inner.get("files", [])))

st, body = req("/api/trash")
items = json.loads(body).get("items", [])
check("корзина содержит запись", any(i["id"] == tid for i in items), "записей: %d" % len(items))

st, body = req("/api/restore?id=" + q(tid), "POST")
d = json.loads(body)
check("восстановление", st == 200 and d.get("ok"), body[:80])

st, body = req("/api/tree?path=" + q("Тест Папка"))
check("файл вернулся", any(f["name"] == "файл.txt" for f in json.loads(body).get("files", [])))

# уборка
req("/api/trash?path=" + q("Тест Папка"), "POST")

# --- сессии ---
st, body = req("/api/sessions/new", "POST")
sid = json.loads(body)["id"]
check("новая сессия", st == 200 and bool(sid), sid)

stream("Что лежит в папке?")

st, body = req("/api/session")
d = json.loads(body)
check("сессия сохранила сообщения", len(d.get("messages") or []) >= 2,
      "сообщений: %d" % len(d.get("messages") or []))

st, body = req("/api/sessions")
items = json.loads(body).get("items", [])
check("сессия в списке", any(i["id"] == sid for i in items), "сессий: %d" % len(items))

st, body = req("/api/sessions/open?id=" + q(sid), "POST")
d = json.loads(body)
check("открытие сессии", st == 200 and d.get("ok") and len(d.get("messages") or []) >= 2)

st, body = req("/api/sessions/clear?id=" + q(sid), "POST")
st2, body2 = req("/api/session")
check("очистка сессии", json.loads(body).get("ok") and not (json.loads(body2).get("messages") or []))

st, body = req("/api/sessions/delete?id=" + q(sid), "POST")
st2, body2 = req("/api/sessions")
check("удаление сессии", json.loads(body).get("ok")
      and not any(i["id"] == sid for i in json.loads(body2).get("items", [])))

print("\nИТОГО: PASS %d, FAIL %d" % (ok_count, fail_count))
