# Throwaway measurement: what does one hook call cost, Python start-up included?
# usage: python -I hook_speed.py   (other jobs on the machine raise the numbers, so note the CPU load)
import pathlib
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time

# The hook imports only what it needs: every extra module adds to each call.
HOOK = """
import sys, json, sqlite3, re, hashlib
json.loads(sys.stdin.read())
found = sqlite3.connect(sys.argv[1]).execute("select rowid from b where b match ? limit 3", ('"case77"',)).fetchall()
print(json.dumps({"found": len(found)}))
"""

with tempfile.TemporaryDirectory() as tmp:
    path = str(pathlib.Path(tmp, "notes.db"))
    db = sqlite3.connect(path)
    db.execute("create virtual table b using fts5(title,error,kw,files)")
    db.executemany("insert into b values(?,?,?,?)", [(f"title {i}", f"KeyError case{i}", f"word{i % 211}", f"src/m{i % 300}.py") for i in range(1000)])
    db.commit()
    db.close()
    for name, code in (("start-up only", "pass"), ("whole hook call", HOOK)):
        spent = []
        for _ in range(16):
            t0 = time.perf_counter()
            subprocess.run([sys.executable, "-I", "-c", code, path], input=b'{"tool": "x"}', capture_output=True, check=True)
            spent.append((time.perf_counter() - t0) * 1000)
        print(f"Python {sys.version_info.major}.{sys.version_info.minor}, {name}: median {statistics.median(spent[1:]):.0f} ms, slowest {max(spent[1:]):.0f} ms")
