# Throwaway measurement: can a cutoff stay silent when the vault has no relevant note?
# usage: python -I no_match.py blind_notes.json blind_questions.json
import importlib.util
import math
import pathlib
import re
import sys

spec = importlib.util.spec_from_file_location("blind", pathlib.Path(__file__).with_name("blind_recall.py"))
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)

NEUTRAL = """сделай коммит и запушь|добавь страницу контактов|спасибо, давай дальше|переименуй кнопку в меню на Купить|что ты сейчас сделал?
напиши текст для главной|поменяй цвет шапки на синий|покажи план на завтра|объясни как у нас работает оплата|добавь тёмную тему
сделай выгрузку заказов в эксель|подключи второй телеграм бот|обнови зависимости|почему так дорого стоит хостинг?|сколько у нас пользователей?
сделай фильтр по цене|добавь поле телефон в форму|напиши тесты на корзину|задеплой на прод|переведи сайт на английский
давай сделаем админку|удали старые картинки|поставь аналитику|сделай красивее карточку товара|добавь логин через гугл
придумай название|как подключить домен?|сделай резервную копию базы|разбей файл на части|проверь что всё работает""".replace("\n", "|").split("|")


def search(db, total, q):
    words = [w for w in dict.fromkeys(b.stem(q)) if w not in b.STOP and len(w) > 1]
    score, all_idf = {}, 0.0
    for w in words:
        rows = db.execute("select rowid,bm25(b,5,4,6,1,1,6,6) from b where b match ?", ('"%s"' % w,)).fetchall()
        idf = math.log(1 + (total - len(rows) + 0.5) / (len(rows) + 0.5))
        all_idf += idf
        for i, r in rows:
            e = score.setdefault(i - 1, [0.0, 0, 0.0])
            e[0] -= r
            e[1] += 1
            e[2] += idf
    # (note, rank score, words matched, share of the question's weight that matched)
    return sorted(((i, s * m, m, c / all_idf) for i, (s, m, c) in score.items()), key=lambda x: -x[1])


is_error = lambda q: bool(re.search(r"[A-Za-z]{4,}.*[A-Za-z]{4,}.*[A-Za-z]{4,}", q))
for size in (100, 1000):
    db = b.build(b.notes + [b.filler(i) for i in range(size - len(b.notes))])
    res = [(q, search(db, size, q["q"])) for q in b.questions]
    neutral = [search(db, size, q) for q in NEUTRAL]
    print(f"--- {size} notes. shown = right note in the top 3 and above the cutoff; false = something shown although nothing relevant exists")
    for need, cut in ((1, 0.0), (2, 0.0), (2, 0.25), (2, 0.35), (2, 0.45), (2, 0.55), (3, 0.35), (3, 0.45)):
        ok = lambda x: x[2] >= need and x[3] >= cut
        out = []
        for label, part in (("words", [r for r in res if not is_error(r[0]["q"])]), ("errors", [r for r in res if is_error(r[0]["q"])])):
            shown = sum(any(x[0] == q["n"] - 1 and ok(x) for x in r[:3]) for q, r in part)
            false = sum(any(ok(x) for x in [x for x in r if x[0] != q["n"] - 1][:3]) for q, r in part)
            out.append(f"{label}: shown {shown}/{len(part)}, false {false}/{len(part)}")
        noise = sum(any(ok(x) for x in r[:3]) for r in neutral)
        print(f"words>={need} share>={cut:.2f} | " + " | ".join(out) + f" | ordinary requests: false {noise}/{len(NEUTRAL)}")
