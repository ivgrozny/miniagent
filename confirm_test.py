#!/usr/bin/env python3
"""Проверка ветки подтверждения: ловит confirm, отвечает approve/reject."""
import json
import sys
import urllib.parse
import urllib.request

q = " ".join(sys.argv[1:]) or "выполни команду uname -a"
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
                print("ANSWER:", " ".join(ans.split())[:300])
            elif t == "confirm":
                print("CONFIRM:", d.get("cmd"))
                with urllib.request.urlopen("http://127.0.0.1:8090/api/confirm?id=%s&ok=1" % d["id"], timeout=10) as ok:
                    print("approved:", ok.read().decode())
            elif t == "end":
                print("[end]")
            elif t in ("step", "result", "note", "error"):
                print(t, "|", {k: v for k, v in d.items() if k != "type"})
except Exception as e:
    print("ОШИБКА клиента:", type(e).__name__, e)
