import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agent_web as A

A.SESSION["id"] = "test-session"
fails = []

def eq(name, got, want):
    ok = got == want
    print(("OK  " if ok else "FAIL"), name, "->", repr(got), "" if ok else ("(ждали %r)" % (want,)))
    if not ok:
        fails.append(name)

# --- extraction
eq("путь: и т.д.", A.extract_path("создай файл с текстом: привет и т.д."), "")
eq("путь: index.html", A.extract_path("Можно использовать index.html"), "index.html")
eq("путь: нет имени", A.extract_path("Create landing page and save as html file"), "")

# --- английский роутинг
eq("route en landing",
   A.rule_route("Create beautiful lading page for psyhologist Ivan and save ass html file"),
   ("write_file", "", ""))
eq("route en html", A.rule_route("create demo page index.html"), ("write_file", "index.html", ""))
eq("route en vague -> chat",
   A.rule_route("Create sample with demo data"), ("chat", "", ""))
eq("route ru landing",
   A.rule_route("Создай красивый лендинг для психолога Ивана"), ("write_file", "", ""))
eq("route ru файл", A.rule_route("создай файл a.txt с текстом: привет"),
   ("write_file", "a.txt", ""))

# --- страница
eq("page landing", A.is_page_task("Create beautiful landing page"), True)
eq("page neg", A.is_page_task("посчитай строки"), False)

# --- подтверждения/продолжения
for s in ["Можешь сам сделать", "Так создай то что я просил", "да, давай", "продолжай"]:
    eq("affirm: " + s, A.is_affirmation(s), True)
eq("affirm neg", A.is_affirmation("сколько строк в файле?"), False)
eq("bare filename", A.is_bare_filename("Можно использовать index.html"), True)
eq("bare filename neg", A.is_bare_filename("создай лендинг для Ивана"), False)

# --- нить задачи
A.thread_set("Create beautiful landing page for Ivan and save as html file")
eq("нить: продолжение",
   A.resolve_task("Можешь сам сделать"),
   "Create beautiful landing page for Ivan and save as html file")
eq("нить: уточнение имени",
   A.resolve_task("Можно использовать index.html"),
   "Create beautiful landing page for Ivan and save as html file")
eq("нить: новый содержательный запрос не клеится",
   A.resolve_task("напиши python-код print(2+2)"),
   "напиши python-код print(2+2)")
eq("нить: сброс на вопрос", A.resolve_task("Что такое HTML?"), "Что такое HTML?")

# --- pending: ждём имя файла
A.thread_set("")
A.pending_set("создай отчёт", wait="path")
eq("pending: имя", A.resolve_task("отчёт.txt"), "создай отчёт в файл отчёт.txt")
eq("pending очищен", A.pending_get(), None)
A.pending_set("создай файл с текстом: проверка", wait="path")
merged = A.resolve_task("проверка.txt")
eq("pending: имя внутрь задачи", merged, "создай файл проверка.txt с текстом: проверка")
eq("pending: имя не в тексте", A.extract_payload(merged), "проверка")
A.pending_set("создай отчёт", wait="path")
eq("pending: да", A.resolve_task("да"), "создай отчёт")
A.pending_clear()

# --- сообщения для модели: история как роли
r = A.Run("Как меня зовут?")
r.prior = [{"role": "user", "text": "Меня зовут Алексей"},
           {"role": "bot", "text": "Запомнил, Алексей."}]
msgs = r._messages("SYS", [])
roles = [m["role"] for m in msgs]
eq("роли сообщений", roles, ["system", "user", "assistant", "user"])
eq("имя в истории", msgs[1]["content"], "Меня зовут Алексей")
eq("задача в конце", msgs[-1]["content"].splitlines()[-1], "Запрос пользователя: Как меня зовут?")

print("\nИТОГ:", "всё ок" if not fails else "провалено: %d" % len(fails))
sys.exit(1 if fails else 0)
