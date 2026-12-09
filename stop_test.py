#!/usr/bin/env python3
"""Проверка кнопки-стоп: шлём запрос, через N секунд дёргаем /api/stop."""
import json
import sys
import threading
import time
import urllib.parse
import urllib.request

q = " ".join(sys.argv[1:]) or "Расскажи подробно, что такое осень"
after = 5.0
url = "http://127.0.0.1:8090/api/stream?q=" + urllib.parse.quote(q)


def stopper():
    time.sleep(after)
    print("--> отправляю /api/stop")
    with urllib.request.urlopen("http://127.0.0.1:8090/api/stop", timeout=10) as r:
        print("--> ответ:", r.read().decode().strip())


threading.Thread(target=stopper, daemon=True).start()
t0 = time.time()
first_delta = None
try:
    with urllib.request.urlopen(url, timeout=600) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            d = json.loads(line[5:].strip())
            t = d.get("type")
            if t == "delta" and first_delta is None:
                first_delta = time.time() - t0
                print("[%.1fs] первые токены" % first_delta)
            elif t in ("start", "step", "end"):
                print("[%.1fs] %s" % (time.time() - t0, t))
            if t == "end":
                print("--> поток закрыт через %.1f с после старта" % (time.time() - t0))
                break
except Exception as e:
    print("ОШИБКА:", type(e).__name__, e)
finally:
    print("--> занятость после теста:", urllib.request.urlopen("http://127.0.0.1:8090/api/state", timeout=5).read().decode())
