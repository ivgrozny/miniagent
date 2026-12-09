#!/usr/bin/env python3
"""Тестовый клиент к мини-агенту: печатает события потока.

    python3 client_test.py "что лежит в папке?"
"""
import json
import sys
import urllib.parse
import urllib.request

q = " ".join(sys.argv[1:]) or "что лежит в папке?"
url = "http://127.0.0.1:8090/api/stream?q=" + urllib.parse.quote(q)
ans = ""
try:
    with urllib.request.urlopen(url, timeout=600) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            d = json.loads(line[5:].strip())
            t = d.get("type")
            if t == "delta":
                ans += d.get("text", "")
            elif t == "answer_start":
                ans = ""
            elif t == "answer_end":
                print("ANSWER:", " ".join(ans.split())[:600])
            elif t == "end":
                print("[end]")
            elif t in ("step", "result", "note", "error", "start", "confirm"):
                print(t, "|", {k: v for k, v in d.items() if k != "type"})
except Exception as e:
    print("ОШИБКА клиента:", type(e).__name__, e)
