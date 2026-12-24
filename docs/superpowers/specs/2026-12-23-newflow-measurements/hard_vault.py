# Throwaway measurement: recall accuracy when the other notes look like real ones.
# blind_recall.py fills the vault with notes that carry 3 keywords from a small vocabulary, which flatters the score. Here:
# - each extra note is about a common web-project bug, in everyday Russian, with 10 to 14 keywords;
# - its English part is cut from real technical texts (the ECC skills), so English queries meet competition too;
# - with "siblings", every hand-written note also gets 3 notes about the same trouble with another cause.
# usage: python -I hard_vault.py blind_notes.json blind_questions.json <ECC checkout> <notes in the vault> <plain|siblings> [way of asking]
import importlib.util
import json
import pathlib
import random
import re
import sys

spec = importlib.util.spec_from_file_location("blind", pathlib.Path(__file__).with_name("blind_recall.py"))
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)

THINGS = """pay button|кнопка оплаты, оплатить, купить, заплатить
telegram bot|телеграм бот, бот, телега, сообщения бота
order time|время заказа, часы, дата, часовой пояс
migration|миграция, база, таблица, колонка
build|сборка, билд, деплой, сервер
login|вход, логин, авторизация, сессия
server process|сервер, процесс, память, нода
api request|запрос, апи, поддомен, сеть
payment|платёж, оплата, деньги, списание
test|тест, автотест, проверка, пайплайн
console script|скрипт, консоль, винда, питон
photos|фото, картинки, изображения, товары
emails|письма, почта, рассылка, спам
search|поиск, найти, строка поиска, товары
page|страница, сайт, загрузка, вёрстка
file upload|загрузка файла, файл, видео, залить
site version|сайт, обновление, версия, кэш
database|база данных, подключения, запросы, нагрузка
cart|корзина, цена, сумма, итог
admin page|админка, права, доступ, админ
report|отчёт, статистика, выгрузка, расписание
mobile app|приложение, телефон, андроид, айфон
dialog|окно, диалог, форма, тема
excel|эксель, таблица, импорт, артикул
docker|докер, контейнер, локально, порт
record editing|запись, карточка, правки, менеджер
order list|список заказов, заказы, страница заказов, клиенты
notifications|уведомления, пуши, сообщения, напоминание
secrets|ключ, пароль, токен, репозиторий
chat|чат, клавиатура, поле ввода, сообщение
filters|фильтр, каталог, категория, сортировка
delivery|доставка, адрес, курьер, карта
promo codes|промокод, скидка, акция, бонусы
profile|профиль, аккаунт, телефон, имя
menu|меню, шапка, кнопка, ссылка
video|видео, плеер, звук, просмотр
booking|запись, бронь, расписание, время
reviews|отзывы, рейтинг, комментарии, звёзды
translations|перевод, язык, тексты, русский
analytics|аналитика, счётчик, метрика, цифры""".split("\n")
TROUBLES = """does not react|не нажимается, не реагирует, ничего не происходит, мёртвая
is doubled|дублируется, два раза, дважды, повторяется
is wrong|неправильно, не то показывает, ошибка, неверно
crashes|падает, вылетает, крашится, ломается
is slow|медленно, тормозит, долго грузится, висит
hangs|зависает, крутится, не отвечает, висит
disappears|пропадает, исчезает, теряется, нет данных
does not arrive|не приходит, не отправляется, не доходит, тишина
is empty|пусто, ничего не находит, не показывает, белый экран
is stale|старое, не обновляется, прошлые данные, кэш
jumps|прыгает, дёргается, съезжает, скачет
is invisible|не видно, сливается, перекрывает, не читается
is open to everyone|доступ у всех, чужие видят, без прав, дыра
fails now and then|иногда, через раз, то работает то нет, случайно
fails after deploy|после деплоя, после обновления, на проде, на сервере
fails on the phone|на телефоне, на мобильном, с мобилы, на айфоне
fails under load|под нагрузкой, много людей, в час пик, не хватает
does not save|не сохраняется, сбрасывается, слетает, затирается
is off by a little|на копейку, на час, на единицу, расходится
comes at a wrong time|ночью, рано, поздно, не вовремя""".split("\n")
CAUSES = ["a missing null check", "a stale cache entry", "a race between two requests", "a wrong time zone", "a missing index", "an unawaited promise",
          "a wrong CSS stacking order", "a missing environment variable", "a rounding step", "an expired token", "a duplicate event listener", "a case-sensitive path"]
T = [(x.split("|")[0], x.split("|")[1].split(", ")) for x in THINGS]
P = [(x.split("|")[0], x.split("|")[1].split(", ")) for x in TROUBLES]


sections = []
for f in sorted(pathlib.Path(sys.argv[3], "skills").rglob("*.md")):
    for part in re.split(r"\n#{1,4} ", f.read_text(encoding="utf-8", errors="replace"))[1:]:
        w = re.findall(r"[A-Za-z][\w'./-]*", part)
        if len(w) > 60:
            sections.append(w)


def note(i):
    (en1, ru1), (en2, ru2) = random.choice(T), random.choice(P)
    w = random.choice(sections)
    at = random.randrange(len(w) - 58)
    cut = lambda start, size: " ".join(w[at + start:at + start + size])
    terms = random.sample([x for x in w if len(x) > 4], 4) if sum(len(x) > 4 for x in w) > 4 else w[:4]
    return dict(title=f"{en1} {en2}: " + " ".join(w[:5]), symptom=f"The {en1} {en2}. " + cut(0, 14), error=random.choice(b.E), cause=cut(14, 22), fix=cut(36, 20),
                ru=f"{ru1[0]} {ru2[0]}, {random.choice(ru2[1:])}", keywords=ru1 + ru2 + random.sample(random.choice(T)[1], 2) + terms)


here = pathlib.Path(__file__).parent
load = lambda name: json.load(open(here / name, encoding="utf-8"))
ai, size, kind, only = load("blind_queries.json"), int(sys.argv[4]), sys.argv[5], sys.argv[6:]
known = b.notes + (load("blind_siblings.json") if kind == "siblings" else [])
owner = [q["q"] for q in b.questions]
ways = {"owner's words": owner,
        "owner + English, small": [o + " " + m["en"] for o, m in zip(owner, ai["small"])],
        "owner + English, medium": [o + " " + m["en"] for o, m in zip(owner, ai["medium"])],
        "rule line only, small": ai["rule line only"],
        "rule line + owner, small": [o + " " + m for o, m in zip(owner, ai["rule line only"])]}
vaults = []
for seed in range(3 if size <= 1000 else 1):
    random.seed(seed)
    vaults.append(b.build(known + [note(i) for i in range(size - len(known))]))
for name, queries in ways.items():
    if only and name not in only:
        continue
    found = [b.search(db, q, 10) for db in vaults for q in queries]
    right = [q["n"] - 1 for _ in vaults for q in b.questions]
    share = lambda k: sum(r in f[:k] for r, f in zip(right, found)) / len(right)
    print(f"{size:>6} notes, {kind:<8} | {name:<25} | first {share(1):4.0%} | top 3 {share(3):4.0%} | top 5 {share(5):4.0%}")
