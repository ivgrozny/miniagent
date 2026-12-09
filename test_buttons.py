"""Офлайн-проверка разбора блоков и имён файлов для кнопок под ответом."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agent_web as A

fails = []

def eq(name, got, want):
    ok = got == want
    print(("OK  " if ok else "FAIL"), name, "->", repr(got), "" if ok else ("(ждали %r)" % (want,)))
    if not ok:
        fails.append(name)

t = "Вот:\n```html\n<!DOCTYPE html>\n<html></html>\n```"
b = A.extract_blocks(t)
eq("block html lang", b[0]["lang"], "html")
eq("block html code", b[0]["code"], "<!DOCTYPE html>\n<html></html>")
eq("name html", A.suggest_filename(b, t), "index.html")

b2 = A.extract_blocks("```python\nprint(1)\n```\n```bash\nls\n```")
eq("langs", [x["lang"] for x in b2], ["python", "bash"])
eq("name python", A.suggest_filename(b2, ""), "script.py")

eq("name bash", A.suggest_filename(A.extract_blocks("```bash\nls\n```")), "script.sh")
eq("name text", A.suggest_filename([], "просто текст"), "ответ.txt")
eq("name html без блока", A.suggest_filename([], "<!DOCTYPE html><html>"), "index.html")
eq("незакрытый блок", A.extract_blocks("```bash\nls\n-e"), [{"lang": "bash", "code": "ls\n-e"}])
eq("пустой блок", A.extract_blocks("```\n\n```"), [])

# настройка есть в умолчаниях
eq("auto_actions default", A.DEFAULTS.get("auto_actions"), True)

print("\nИТОГ:", "всё ок" if not fails else "провалено: %d" % len(fails))
sys.exit(1 if fails else 0)
