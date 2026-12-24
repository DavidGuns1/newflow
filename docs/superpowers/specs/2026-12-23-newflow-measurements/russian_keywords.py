# Throwaway measurement: notes in English, owner writes in Russian. Do Russian keywords in the note bridge the gap?
import random,re,sqlite3,time
random.seed(11)
L=[("Pay button does not react on phones","tapping pay on iPhone does nothing","","transparent header layer covered the button; pointer-events none","оплатить мобильный тап клик не нажимается кнопка"),
("Bot replies twice","one message gets two answers","409 Conflict: terminated by other getUpdates request","webhook and polling ran together; deleteWebhook before start","дубль повтор двойной ответ бот сообщение"),
("Order times are three hours off","times in the order list lag behind","","timestamp without time zone, server in UTC; timestamptz","часовой пояс неправильное время заказ"),
("Migration fails on a table with rows","NOT NULL cannot be added",'column "price" contains null values',"fill old rows first, then NOT NULL","миграция база данных пустые значения"),
("Build fails only on the server","builds locally, not on Linux","Module not found: Can't resolve './Header'","file name case: header.tsx and Header","сборка регистр букв импорт сервер"),
("Sessions are lost after deploy","users have to sign in again","","signing secret was generated at start; SESSION_SECRET in env","разлогин выкидывает из аккаунта сессия выкладка деплой"),
("Memory grows during long runs","the system kills the process","JavaScript heap out of memory","setInterval was never cleared; clearInterval on close","утечка оперативка память процесс"),
("CORS blocks requests from a subdomain","frontend gets no answer","No 'Access-Control-Allow-Origin' header is present on the requested resource","subdomain missing from the allow list; add origin","поддомен запрос блокирует заголовок"),
("Double charge on request retry","customer pays twice","","no idempotency key; Idempotency-Key","деньги списались дважды оплата платёж двойное списание"),
("Test fails in CI now and then","green locally","","row order without ORDER BY; sort explicitly","нестабильный тест то проходит то нет"),
("Garbled text and crash in the Windows console","script dies on print","UnicodeEncodeError: 'charmap' codec can't encode character","cp1251 encoding; PYTHONIOENCODING=utf-8","кракозябры кодировка символы консоль"),
("Images load slowly","page takes 10 seconds to open","","8 MB originals; webp and sizes","картинки изображения фото долго сжатие грузятся")]
Q1=[("не нажимается кнопка оплатить с мобильного",0),("почему бот шлёт дубли сообщений",1),("в заказах неправильное время, отстаёт на 3 часа",2),('psycopg2.errors.NotNullViolation: column "price" of relation "orders" contains null values',3),("ERROR in ./src/App.tsx Module not found: Error: Can't resolve './Header' in '/app/src'",4),("после выкладки всех разлогинивает",5),("приложение со временем съедает всю оперативку",6),("blocked by CORS policy: No 'Access-Control-Allow-Origin' header is present on the requested resource.",7),("у клиента списались деньги два раза",8),("тест то проходит, то нет",9),("UnicodeEncodeError: 'charmap' codec can't encode character '\\u2192' in position 8314",10),("фотографии на сайте долго открываются",11)]
Q2=[("на айфоне не могу нажать оплатить",0),("бот отвечает два раза на одно сообщение",1),("время заказа показывает не по Москве",2),("миграция на проде упала, ругается на null",3),("локально билд проходит, а на сервере нет",4),("почему после обновления сайта выкидывает из аккаунта",5),("утечка памяти, сервер падает через пару часов",6),("запросы с поддомена блокируются",7),("двойная оплата у клиента",8),("нестабильный тест в CI",9),("скрипт на винде падает из-за кодировки",10),("долго грузятся фото товаров",11)]
N=[("menu button","кнопка меню"),("support bot","бот поддержки"),("order list","список заказов"),("database migration","миграция базы"),("project build","сборка проекта"),("login session","сессия входа"),("process memory","память процесса"),("server request","запрос к серверу"),("payment test","тест оплаты"),("server console","консоль сервера"),("product image","картинка товара"),("payment form","форма оплаты"),("cart","корзина"),("report","отчёт"),("search","поиск"),("file upload","загрузка файла"),("price table","таблица цен"),("notification","уведомление")]
V=[("does not open","не открывается"),("crashes","падает"),("is duplicated","дублируется"),("shows stale data","показывает старые данные"),("hangs","зависает"),("is slow","медленно отвечает"),("loses settings","теряет настройки"),("does not save","не сохраняется"),("returns nothing","возвращает пустой ответ")]
E="TypeError: Cannot read properties of undefined|KeyError: 'id'|500 Internal Server Error|ECONNREFUSED 127.0.0.1:5432|column \"name\" does not exist|Module not found: Can't resolve './Card'|timeout of 5000ms exceeded||".split('|')
F=[]
for i in range(10000):
    n,v=random.choice(N),random.choice(V); F.append((f"{n[0]} {v[0]}".capitalize(),f"{n[0]} {v[0]}, case {i}",random.choice(E),f"stale cache in module {random.randint(1,400)}",f"{n[1]} {v[1]}"))
def stem(t):
    o=[]
    for w in re.findall(r"[a-zа-яё0-9]+",t.lower().replace('ё','е')):
        if re.match(r'[а-я]',w) and len(w)>4: w=re.sub(r'(иями|ями|ами|иях|ого|его|ому|ему|ыми|ими|ешь|ишь|ются|утся|ится|ется|аются|ать|ять|ить|еть|ает|яет|ует|ают|яют|ий|ый|ой|ая|яя|ое|ее|ые|ие|ов|ев|ей|ам|ям|ах|ях|ом|ем|ую|юю|ы|и|а|я|о|е|у|ю|ь)$','',w)[:7]
        o.append(w)
    return ' '.join(o)
STOP=set(stem('не на в с и у к по за то нет всех всю два при это почему после the a of in to is at from has been by on error').split())
def run(label,notes,Q):
    db=sqlite3.connect(':memory:'); db.execute("create virtual table b using fts5(title,symptom,err,cause,kw,tokenize='unicode61')")
    db.executemany('insert into b values(?,?,?,?,?)',[tuple(map(stem,n)) for n in notes]); ok1=ok3=0; miss=[]
    for q,want in Q:
        s={}
        for x in [x for x in dict.fromkeys(stem(q).split()) if x not in STOP and len(x)>1]:
            for i,r in db.execute("select rowid,bm25(b,6,4,5,1,5) from b where b match ?",('"%s"'%x,)): e=s.setdefault(i,[0,0]); e[0]-=r; e[1]+=1
        top=[i-1 for i,e in sorted(s.items(),key=lambda z:-z[1][0]*z[1][1])[:3]]
        ok1+=top[:1]==[want]; ok3+=want in top
        if want not in top: miss.append(q)
    print(f"{label}: first {ok1}/{len(Q)}, top 3 {ok3}/{len(Q)}",('| missed: '+'; '.join(miss)) if miss else '')
full=L+F[:9988]; nokw=[n[:4]+('',) for n in full]
run('with Russian keywords,    old questions',full,Q1); run('with Russian keywords,    new questions',full,Q2)
run('without Russian keywords, old questions',nokw,Q1); run('without Russian keywords, new questions',nokw,Q2)
ru="Кнопка оплаты не реагирует на телефоне: прозрачный слой шапки перекрывал кнопку, поставили pointer-events none"; en="Pay button does not react on phones: transparent header layer covered the button, set pointer-events none"
print('same lesson, characters: Russian',len(ru),'English',len(en),'| UTF-8 bytes: Russian',len(ru.encode()),'English',len(en.encode()))
