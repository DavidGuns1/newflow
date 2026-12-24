# Throwaway measurement: notes and questions were written by two agents that did not see each other's text.
# usage: python -I blind.py notes.json questions.json
import json, random, re, sqlite3, sys, time

sys.stdout.reconfigure(encoding="utf-8")
random.seed(5)
notes = sorted(json.load(open(sys.argv[1], encoding="utf-8")), key=lambda x: x["n"])
questions = json.load(open(sys.argv[2], encoding="utf-8"))

END = re.compile(
    r"(иями|ями|ами|иях|ого|его|ому|ему|ыми|ими|ешь|ишь|ются|утся|ится|ется|аются|ать|ять|ить|еть|ает|яет|ует|ают|яют"
    r"|ий|ый|ой|ая|яя|ое|ее|ые|ие|ов|ев|ей|ам|ям|ах|ях|ом|ем|ую|юю|ы|и|а|я|о|е|у|ю|ь)$"
)


def stem(text):
    out = []
    for w in re.findall(r"[a-zа-яё0-9]+", text.lower().replace("ё", "е")):
        if re.match(r"[а-я]", w) and len(w) > 4:
            w = END.sub("", w)[:7]
        out.append(w)
    return out


STOP = set(
    stem(
        "не на в во с со и а но у к ко по за то нет всех всю все всё два при это этот почему после опять снова что как когда "
        "уже ещё еще бы же ли мне меня мы вы он она они там тут где из до от для или если только просто сейчас "
        "the a an of to in is at from has been by on error and or for with that this"
    )
)

N = [("menu button", "кнопка меню"), ("support bot", "бот поддержки"), ("order list", "список заказов"), ("database migration", "миграция базы"),
     ("project build", "сборка проекта"), ("login session", "сессия входа"), ("process memory", "память процесса"), ("server request", "запрос к серверу"),
     ("payment test", "тест оплаты"), ("server console", "консоль сервера"), ("product image", "картинка товара"), ("payment form", "форма оплаты"),
     ("cart", "корзина"), ("report", "отчёт"), ("search", "поиск"), ("file upload", "загрузка файла"), ("price table", "таблица цен"),
     ("notification", "уведомление"), ("admin page", "админка"), ("email letter", "письмо на почту"), ("mobile app", "приложение на телефоне"), ("chat window", "окно чата")]
V = [("does not open", "не открывается"), ("crashes", "падает"), ("is duplicated", "дублируется"), ("shows stale data", "показывает старые данные"),
     ("hangs", "зависает"), ("is slow", "медленно работает"), ("loses settings", "теряет настройки"), ("does not save", "не сохраняется"),
     ("returns nothing", "ничего не находит"), ("jumps around", "прыгает"), ("shows a wrong number", "показывает неправильную цифру")]
E = ["TypeError: Cannot read properties of undefined", "KeyError: 'id'", "500 Internal Server Error", "connect ETIMEDOUT 10.0.0.5:6379",
     'column "name" does not exist', "Module not found: Can't resolve './Card'", "timeout of 5000ms exceeded", "", "", ""]


def filler(i):
    n, v = random.choice(N), random.choice(V)
    return dict(title=f"{n[0]} {v[0]}", symptom=f"{n[0]} {v[0]}, case {i}", error=random.choice(E), cause=f"stale cache in module {random.randint(1, 400)}",
                fix="reset the cache", ru=f"{n[1]} {v[1]}", keywords=[n[1], v[1], n[0]])


def build(rows):
    db = sqlite3.connect(":memory:")
    db.execute("create virtual table b using fts5(title,symptom,error,cause,fix,ru,kw,tokenize='unicode61')")
    f = lambda t: " ".join(stem(t))
    db.executemany("insert into b values(?,?,?,?,?,?,?)",
                   [(f(r["title"]), f(r["symptom"]), f(r["error"]), f(r["cause"]), f(r["fix"]), f(r["ru"]), f(" ".join(r["keywords"]))) for r in rows])
    return db


def search(db, q, k=3):
    score = {}
    for w in [w for w in dict.fromkeys(stem(q)) if w not in STOP and len(w) > 1]:
        for i, r in db.execute("select rowid,bm25(b,5,4,6,1,1,6,6) from b where b match ?", ('"%s"' % w,)):
            e = score.setdefault(i, [0.0, 0])
            e[0] -= r
            e[1] += 1
    return [i - 1 for i, e in sorted(score.items(), key=lambda z: -z[1][0] * z[1][1])[:k]]


if __name__ == "__main__":
    print("notes", len(notes), "questions", len(questions))
    is_error = lambda q: bool(re.search(r"[A-Za-z]{4,}.*[A-Za-z]{4,}.*[A-Za-z]{4,}", q))
    for size in (30, 1000, 10000):
        db = build(notes + [filler(i) for i in range(size - len(notes))])
        t0 = time.perf_counter()
        hits = [(q, search(db, q["q"])) for q in questions]
        ms = (time.perf_counter() - t0) * 1000 / len(questions)
        for label, part in (("plain words", [h for h in hits if not is_error(h[0]["q"])]), ("pasted error", [h for h in hits if is_error(h[0]["q"])])):
            first = sum(r[:1] == [q["n"] - 1] for q, r in part)
            top = sum(q["n"] - 1 in r for q, r in part)
            print(f"{size:>6} notes | {label:<12} | first {first}/{len(part)} | top 3 {top}/{len(part)} = {top / max(1, len(part)):.0%} | {ms:.0f} ms")
    print("missed at 10 000 notes:")
    for q, r in hits:
        if q["n"] - 1 not in r:
            print("  ", q["n"], q["q"][:110])
