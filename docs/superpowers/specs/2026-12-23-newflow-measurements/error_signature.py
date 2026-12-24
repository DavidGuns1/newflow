# Throwaway measurement: can a failed command bring the right lesson and stay silent otherwise?
# The error recorded in a note is looked up inside the command output, not the other way round.
# usage: python -I error_signature.py blind_notes.json blind_questions.json
import json
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")
notes = json.load(open(sys.argv[1], encoding="utf-8"))
questions = json.load(open(sys.argv[2], encoding="utf-8"))

# Failures no note is about. Written after the notes, so this list is not blind.
UNRELATED = r"""npm ERR! code ERESOLVE\nnpm ERR! ERESOLVE unable to resolve dependency tree\nnpm ERR! Found: react@18.2.0\nnpm ERR! Could not resolve dependency: peer react@"^17.0.0" from some-lib@2.1.0
error TS2322: Type 'string | undefined' is not assignable to type 'string'.\n  src/cart/total.ts(14,5)
FAIL src/cart.test.ts\n  Expected: 1200\n  Received: 1190\n  at Object.<anonymous> (src/cart.test.ts:22:19)
Error: listen EADDRINUSE: address already in use :::3000\n    at Server.setupListenHandle [as _listen2] (node:net:1463:16)
ModuleNotFoundError: No module named 'requests'\n  File "bot.py", line 3, in <module>
fatal: refusing to merge unrelated histories
error: failed to push some refs to 'origin'\nhint: Updates were rejected because the remote contains work that you do not have locally.
CONFLICT (content): Merge conflict in src/app.tsx\nAutomatic merge failed; fix conflicts and then commit the result.
KeyError: 'user_id'\n  File "/app/handlers/order.py", line 88, in create_order
psycopg2.errors.UniqueViolation: duplicate key value violates unique constraint "users_email_key"\nDETAIL:  Key (email)=(a@b.ru) already exists.
psycopg2.errors.UndefinedColumn: column "discount" of relation "orders" does not exist
ERROR: relation "sessions" does not exist
TypeError: Cannot read properties of undefined (reading 'map')\n    at ProductList (ProductList.tsx:31:22)
Error: Request failed with status code 401\n    at createError (axios/lib/core/createError.js:16:15)
Error: connect ETIMEDOUT 10.0.0.5:6379\n    at TCPConnectWrap.afterConnect [as oncomplete] (node:net:1555:16) {\n  errno: -110,\n  code: 'ETIMEDOUT',\n  syscall: 'connect'\n}
Error: getaddrinfo ENOTFOUND db.internal
docker: Error response from daemon: Ports are not available: listen tcp 0.0.0.0:5432: bind: address already in use
java.lang.NullPointerException: Attempt to invoke virtual method 'int java.lang.String.length()' on a null object reference
java.lang.IllegalStateException: Fragment not attached to a context.
UnicodeDecodeError: 'utf-8' codec can't decode byte 0xd0 in position 10: invalid continuation byte
Timeout 30000ms exceeded.\nwaiting for getByRole('button', { name: 'Pay' })
error[E0382]: borrow of moved value: `order`
404 Not Found: The requested URL was not found on the server
500 Internal Server Error
502 Bad Gateway nginx/1.24.0
Access to script at 'http://localhost:3000/app.js' from origin 'null' has been blocked by CORS policy: Cross origin requests are only supported for protocol schemes: http, https.
PermissionError: [Errno 13] Permission denied: '/var/log/app.log'
MemoryError: Unable to allocate 1.2 GiB for an array
Module parse failed: Unexpected token (12:4)\nYou may need an appropriate loader to handle this file type.
telegram.error.BadRequest: Bad Request: message is not modified""".split("\n")
UNRELATED = [x.replace("\\n", "\n") for x in UNRELATED]
# The lines a real command prints around its error.
NOISE = "\n".join(f"[{i:02}:10:{i * 7 % 60:02}] step {i} ok  src/module_{i}/index.ts compiled in {i * 13} ms, request GET /api/items/{i} 200" for i in range(1, 41))


def words(text):
    # paths, names in quotes and plain numbers change from case to case; codes such as 413 stay
    text = re.sub(r"['\"][^'\"\s]*[./\\][^'\"\s]*['\"]", " ", text)
    text = re.sub(r"\d+\.\d+\.\d+\.\d+|:\d{2,5}\b|0x[0-9a-f]+", " ", text)
    return [w for w in re.findall(r"[a-zа-яё_]{2,}|\b[45]\d\d\b", text.lower())]


def best_window(sig, out, slack=2):
    """Largest share of the signature found inside one short stretch of the output."""
    need, span, best = set(sig), len(sig) * slack, 0.0
    for i in range(max(1, len(out) - span + 1)):
        best = max(best, len(need & set(out[i:i + span])) / len(need))
        if best == 1:
            break
    return best


signed = {n["n"]: words(n["error"]) for n in notes if n["error"]}
print("words left in each recorded error:", {k: v for k, v in signed.items()})
is_error = lambda q: bool(re.search(r"[A-Za-z]{4,}.*[A-Za-z]{4,}.*[A-Za-z]{4,}", q))
related = [q for q in questions if is_error(q["q"])]
rel = [(q["n"], {k: best_window(s, words(NOISE + "\n" + q["q"] + "\n" + NOISE)) for k, s in signed.items()}) for q in related]
unr = [(u, {k: best_window(s, words(NOISE + "\n" + u + "\n" + NOISE)) for k, s in signed.items()}) for u in UNRELATED]
print(f"{len(signed)} notes with an error, {len(rel)} outputs with a matching note, {len(unr)} without; each output is wrapped in 80 lines of noise")
for cut in (0.5, 0.6, 0.7, 0.8, 0.9, 1.0):
    hit = sum(s[n] >= cut for n, s in rel)
    cross = sum(any(v >= cut for k, v in s.items() if k != n) for n, s in rel)
    false = [(u.split("\n")[0][:70], k) for u, s in unr for k, v in s.items() if v >= cut]
    print(f"share >= {cut:.1f}: right note {hit}/{len(rel)}, extra wrong note {cross}/{len(rel)}, shown for unrelated failures {len({f[0] for f in false})}/{len(unr)}", false[:4] if false else "")

# A year-old vault also holds many notes with everyday errors. Rule: an error recorded in more than
# 3 notes is shown only when the file matches too, so on text alone it stays silent.
COMMON = ["TypeError: Cannot read properties of undefined", "KeyError: 'id'", "500 Internal Server Error", "connect ETIMEDOUT 10.0.0.5:6379",
          'column "name" does not exist', "Module not found: Can't resolve './Card'", "Timeout 5000ms exceeded", "ModuleNotFoundError: No module named 'x'"]
cut = 0.7
crowd = {tuple(words(c)): 40 for c in COMMON}
for s in signed.values():
    crowd[tuple(s)] = crowd.get(tuple(s), 0) + 1


def shown(output, rule):
    out = words(NOISE + "\n" + output + "\n" + NOISE)
    return [s for s, count in crowd.items() if best_window(list(s), out) >= cut and not (rule and count > 3)]


for rule in (False, True):
    right = sum(tuple(signed[q["n"]]) in shown(q["q"], rule) for q in related)
    noisy = sum(bool(shown(u, rule)) for u in UNRELATED)
    print(f"with 320 notes about 8 everyday errors, crowd rule {'on ' if rule else 'off'}: right note {right}/{len(related)}, shown for unrelated failures {noisy}/{len(UNRELATED)}")

# Cost with a big vault. Two tricks keep it flat: read only the tail of the output, and take candidates from an index.
# If 70% of the words must match, at most 30% can be missing, so one of the (30% + 1) rarest words is always present:
# indexing just those words loses nothing.
import collections
import random
import sqlite3
import time


def positions(out):
    where = collections.defaultdict(list)
    for i, w in enumerate(out):
        where[w].append(i)
    return where


def fast_window(sig, where, slack=2):
    """Same answer as best_window, but it only visits the places where a word of the signature stands."""
    need, span = set(sig), len(sig) * slack
    places = sorted((i, w) for w in need for i in where.get(w, ()))
    inside, left, best = collections.Counter(), 0, 0
    for i, w in places:
        inside[w] += 1
        while i - places[left][0] >= span:
            gone = places[left][1]
            inside[gone] -= 1
            if not inside[gone]:
                del inside[gone]
            left += 1
        best = max(best, len(inside))
    return best / len(need)


outputs = [words(NOISE + "\n" + x + "\n" + NOISE) for x in [q["q"] for q in related] + UNRELATED]
same = all(fast_window(s, positions(o)) == best_window(s, o) for s in signed.values() for o in outputs)
print("fast window gives the same shares as the slow one:", same)

random.seed(3)
name = lambda: random.choice("order user cart price report photo login session token chat menu product invoice filter coupon address".split()) + "_" + "".join(random.choices("abcdefghijklmnopqrstuvwxyz", k=3))
TEMPLATES = ["TypeError: Cannot read properties of undefined reading {0} in {1}", "KeyError in {0} while loading {1} for {2}", "column {0} of relation {1} does not exist",
             "duplicate key value violates unique constraint {0} on {1}", "Module not found: Can't resolve {0} imported by {1}", "timeout of 5000 ms exceeded waiting for {0} in {1}",
             "AssertionError: expected {0} to equal {1} in {2}", "connect ECONNREFUSED while calling {0} from {1}"]
sigs = list(signed.values()) + [words(random.choice(TEMPLATES).format(name(), name(), name())) for _ in range(10000)]
freq = collections.Counter(w for s in sigs for w in set(s))
# The crowd rule counts errors of one kind: the same text apart from the names in it (here, words with an underscore).
kind = lambda s: tuple(w for w in s if "_" not in w)
kinds = collections.Counter(map(kind, sigs))
db = sqlite3.connect(":memory:")
db.execute("create table anchor(word text, id integer)")
for i, s in enumerate(sigs):
    rare = sorted(set(s), key=lambda w: (freq[w], w))
    db.executemany("insert into anchor values(?,?)", [(w, i) for w in rare[:int(len(rare) * 0.3 + 1e-9) + 1]])
db.execute("create index by_word on anchor(word)")


def lookup(text, tail=300):
    out = words("\n".join(text.split("\n")[-tail:]))
    seen = sorted(set(out))
    ids = set()
    for at in range(0, len(seen), 500):
        part = seen[at:at + 500]
        ids.update(r[0] for r in db.execute(f"select id from anchor where word in ({','.join('?' * len(part))})", part))
    where = positions(out)
    hits = [i for i in ids if fast_window(sigs[i], where) >= cut]
    return [i for i in hits if kinds[kind(sigs[i])] <= 3], len(ids)


long_log = "\n".join(f"step {i} compiled src/module_{i}/index.ts for {name()} in {i % 90} ms" for i in range(5000))
spent, right, tried = [], 0, []
order = list(signed)
for q in related:
    text = long_log + "\n" + q["q"] + "\n" + "\n".join(NOISE.split("\n")[:20])
    t0 = time.perf_counter()
    found, candidates = lookup(text)
    spent.append((time.perf_counter() - t0) * 1000)
    tried.append(candidates)
    right += order.index(q["n"]) in found
silent = sum(not lookup(long_log + "\n" + u)[0] for u in UNRELATED)
print(f"{len(sigs)} recorded errors, 5,000-line output: right note {right}/{len(related)}, silent on unrelated failures {silent}/{len(UNRELATED)}, {min(spent):.0f} to {max(spent):.0f} ms, candidates checked {min(tried)} to {max(tried)}")
