"""The interface of two trees of a real repository."""

import subprocess
from functools import partial

from newflow import gitx
from newflow.checks.contract import snapshot, step

API = '''\
from fastapi import FastAPI

app = FastAPI()


@app.get("/orders/{id}")
def order(id: int):
    """One order."""
    return id
'''


def look(root, tree):
    return snapshot(partial(gitx.read, root, tree), gitx.files(root, tree))


def test_the_working_folder_against_the_last_commit(project):
    folder = project / "src" / "мой магазин"
    folder.mkdir()
    (folder / "api.py").write_text(API, encoding="utf-8", newline="\r\n")
    (project / "db").mkdir()
    (project / "db" / "1.sql").write_text("create table заказы (id int);", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=project, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "shop"], cwd=project, check=True)
    old = look(project, "HEAD")
    assert set(old) == {"python function app.add", "http GET /orders/{id}", "table заказы", "table заказы.id"}
    assert old["http GET /orders/{id}"].where == "src/мой магазин/api.py:9-9"
    assert step(old, look(project, gitx.work_tree(project))).ok

    (folder / "api.py").write_text(API.replace("id: int", "id: str"), encoding="utf-8")
    (project / "db" / "2.sql").write_text("alter table заказы add итог int;", encoding="utf-8")
    new = look(project, gitx.work_tree(project))
    result = step(old, new)
    assert (result.ok, result.facts["changed"], result.facts["added"]) == (False, ["http GET /orders/{id}"], ["table заказы.итог"])
    assert step(old, new, executed={"src/мой магазин/api.py": {9}}).ok
    assert step(old, new, tests=["client.get('/orders/1')"]).ok


def test_the_empty_tree_of_a_repository_without_commits(project):
    assert look(project, "") == {}
