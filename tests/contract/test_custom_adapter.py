"""An IDE described in one file: `~/.newflow/adapters/<name>.toml`, the format of docs/adapters.md."""

import json
import re
from pathlib import Path

import pytest

from newflow.errors import NewflowError
from newflow.ides import Event, Piece, Reply, custom

DOCS = Path(__file__).parents[2] / "docs" / "adapters.md"
MINIMAL = """
title = "Acme"
[events]
start = "begin"
after = ["done", "tool.done"]
stop = "end"
[fields]
event = "name"
session = "chat.id"
cwd = "folders.0"
again = "more"
[answers]
after = '{"note": "{text}", "list": ["{text}", 1]}'
stop = '{"again": true, "why": "{text}"}'
"""
FILE = '[[files]]\npath = ".acme/a.json"\nhow = "json"\nbody = "{}"\n'


def load(tmp_path, text, name="acme"):
    file = tmp_path / f"{name}.toml"
    file.write_text(text, encoding="utf-8")
    return custom.load(file)


@pytest.fixture
def example(tmp_path):
    [text] = re.findall(r"```toml\n(.*?)```", DOCS.read_text(encoding="utf-8"), re.S)
    return load(tmp_path, text)


def test_the_documentation_is_short_and_its_example_works(example):
    assert len(DOCS.read_text(encoding="utf-8").splitlines()) <= 60
    assert (example.name, example.title, example.checked) == ("acme", "Acme Code", "")
    assert "Acme" in example.manual_ru
    assert [(piece.path, piece.how) for piece in example.pieces()] == [
        (".acme/hooks.json", "json"), (".acme/rules.md", "block"), (".acme/agents/newflow.md", "own")]
    hooks, rules, _ = example.pieces()
    assert "newflow hook acme" in json.dumps(hooks.body) and rules.start and rules.end

    common = {"session_id": "s1", "cwd": "/project"}
    assert example.parse({**common, "event": "session_start"}) == Event("acme", "start", "s1", "/project")
    edit = example.parse({**common, "event": "tool_end", "tool": "write_file", "args": {"path": "src/a.py"}})
    assert edit == Event("acme", "after", "s1", "/project", "edit", (str(Path("/project/src/a.py")),))
    shell = example.parse({**common, "event": "tool_end", "tool": "run", "args": {"command": "pytest"},
                           "result": {"text": "boom", "code": 1}})
    assert shell == Event("acme", "failed", "s1", "/project", "shell", command="pytest", output="boom")
    search = example.parse({**common, "event": "tool_end", "tool": "search", "args": {"pattern": "price"}})
    assert (search.kind, search.tool, search.query) == ("after", "search", "price")
    stop = example.parse({**common, "event": "turn_end", "continued": True})
    assert (stop.kind, stop.first_stop) == ("stop", False)
    assert json.loads(example.answer(stop, Reply(block='Run "newflow done"'))) == {"continue": True, "message": 'Run "newflow done"'}
    assert json.loads(example.answer(shell, Reply(context="line 1\nline 2"))) == {"context": "line 1\nline 2"}


def test_what_the_file_does_not_name_stays_empty(tmp_path):
    adapter = load(tmp_path, MINIMAL)
    payload = {"name": "tool.done", "chat": {"id": 7}, "folders": ["/project", "/other"]}
    assert adapter.parse(payload) == Event("acme", "after", "7", "/project", "other")
    assert adapter.parse({**payload, "name": "end"}) == Event("acme", "stop", "7", "/project")
    assert not adapter.parse({**payload, "name": "end", "more": 1}).first_stop
    for silent in ({}, {"name": "unknown"}, {"name": ["begin"]}):
        assert adapter.parse(silent) == Event("acme", "ignore", "", "")
    assert (adapter.manual_ru, adapter.pieces()) == ("", [])


def test_a_known_event_without_chat_or_folder_is_an_error(tmp_path):
    with pytest.raises(NewflowError, match=r"chat\.id"):
        load(tmp_path, MINIMAL).parse({"name": "begin", "folders": ["/project"]})
    with pytest.raises(NewflowError, match=r"folders\.0"):
        load(tmp_path, MINIMAL).parse({"name": "begin", "chat": {"id": "s"}, "folders": []})


@pytest.mark.parametrize("text", ['quote " and \\ back', "two\nlines\tand tab", "по-русски", "{text}", "%s {0}"])
def test_an_answer_carries_any_text(tmp_path, text):
    adapter = load(tmp_path, MINIMAL)
    for kind in ("after", "failed"):
        assert json.loads(adapter.answer(Event("acme", kind, "s", "."), Reply(context=text))) == {"note": text, "list": [text, 1]}
    assert json.loads(adapter.answer(Event("acme", "stop", "s", "."), Reply(block=text))) == {"again": True, "why": text}
    assert [adapter.answer(Event("acme", kind, "s", "."), Reply()) for kind in ("after", "stop")] == ["", ""]


@pytest.mark.parametrize("template", ["{text}", "Hint: {text}!", " {text}"])
def test_a_template_without_json_is_plain_text(tmp_path, template):
    adapter = load(tmp_path, re.sub(r"after = '.*'", f"after = '{template}'", MINIMAL))
    assert adapter.answer(Event("acme", "after", "s", "."), Reply(context='a "b"\nв')) == template.replace("{text}", 'a "b"\nв')


def test_without_a_template_there_is_no_answer(tmp_path):
    adapter = load(tmp_path, MINIMAL.split("[answers]")[0])
    assert [adapter.answer(Event("acme", kind, "s", "."), Reply(context="a", block="b")) for kind in ("start", "after", "stop")] == [""] * 3
    assert load(tmp_path, MINIMAL).answer(Event("acme", "start", "s", "."), Reply(context="a")) == ""


def test_an_ide_without_hooks(tmp_path):
    adapter = load(tmp_path, 'title = "Acme"\n' + FILE)
    assert (len(adapter.pieces()), adapter.parse({"event": "stop"}).kind) == (1, "ignore")


def test_several_edited_files_and_a_flag_for_failure(tmp_path):
    adapter = load(tmp_path, MINIMAL.replace("[answers]", 'tool = "tool"\npaths = "files"\nfailed = "error"\nseconds = "took"\n[tools]\n'
                                             'edit = "save"\nshell = ["sh", "ps"]\n[answers]'))
    payload = {"name": "done", "chat": {"id": "s"}, "folders": ["/project"], "tool": "save", "files": ["a.py", "/elsewhere/б.py"]}
    assert adapter.parse(payload).paths == (str(Path("/project/a.py")), str(Path("/elsewhere/б.py")))
    assert adapter.parse({**payload, "files": [{"path": "a.py"}]}).paths == ()
    for error, kind in ((None, "after"), ("", "after"), (False, "after"), (0, "after"),
                        ("no such file", "failed"), (True, "failed"), (2, "failed")):
        event = adapter.parse({**payload, "tool": "ps", "error": error, "took": 1.5})
        assert (event.kind, event.tool, event.seconds) == (kind, "shell", 1.5)
    assert adapter.parse({**payload, "error": True}).paths == (), "an edit that failed changed nothing"


@pytest.mark.parametrize(("text", "named"), [
    ("title = 'a", "acme.toml"),
    (MINIMAL.replace('title = "Acme"', ""), "title"),
    (MINIMAL.replace('title = "Acme"', "title = 1"), "title"),
    (MINIMAL + "[fielts]\n", "fielts"),
    (MINIMAL.replace('start = "begin"', 'begin = "begin"'), "events: begin"),
    (MINIMAL.replace('start = "begin"', "start = 1"), "events: start"),
    (MINIMAL.replace('start = "begin"', 'start = "end"'), "events: stop"),
    (MINIMAL.replace('session = "chat.id"', ""), "fields: session"),
    (MINIMAL.replace('session = "chat.id"', 'session = ""'), "fields: session"),
    (MINIMAL.replace('cwd = "folders.0"', 'cwd = "folders.0"\nfile = "x"'), "fields: file"),
    (MINIMAL + "[tools]\nread = 'read'\n", "tools: read"),
    (MINIMAL.replace('again = "more"', ""), "fields: again"),
    (MINIMAL.replace("{text}", "text"), "answers: after"),
    (MINIMAL.replace('["{text}", 1]', "{text}"), "answers: after"),
    (MINIMAL + 'context = "{text}"', "answers: context"),
    (MINIMAL + FILE.replace('how = "json"', 'how = "append"'), "files #1: how"),
    (MINIMAL + FILE.replace('"{}"', '"{"'), "files #1: body"),
    (MINIMAL + FILE.replace('"{}"', '"[]"'), "files #1: body"),
    (MINIMAL + FILE.replace('path = ".acme/a.json"\n', ""), "files #1: path"),
    (MINIMAL + FILE + FILE.replace('how = "json"', 'how = "block"'), "files #2: start"),
    (MINIMAL + FILE + FILE, "files #2: path"),
    (MINIMAL + "[files]\npath = 'a'\n", "files"),
])
def test_a_wrong_file_names_the_key(tmp_path, text, named):
    with pytest.raises(NewflowError) as caught:
        load(tmp_path, text)
    assert "acme.toml" in caught.value.message and named in caught.value.message


@pytest.mark.parametrize("path", ["../a", "/etc/a", "C:/a", "C:a", "a/../../b", "\\\\server\\a", "//server/a",
                                  ".git/hooks/pre-commit", "a/.GIT/config",
                                  ".newflow/config.toml", "brain/a.md", "", ".", "a:b", "~/a", "a\\..\\..\\b"])
def test_files_stay_inside_the_project(tmp_path, path):
    with pytest.raises(NewflowError, match="files #1: path"):
        load(tmp_path, MINIMAL + FILE.replace('".acme/a.json"', json.dumps(path)))


@pytest.mark.parametrize("name", ["claude", "a b", "Имя", "a&b", "UP", "-x"])
def test_the_name_of_the_file_is_the_name_of_the_ide(tmp_path, name):
    with pytest.raises(NewflowError, match="name"):
        load(tmp_path, MINIMAL, name)


def test_a_missing_file(tmp_path):
    with pytest.raises(NewflowError, match=r"vim\.toml") as caught:
        custom.load(tmp_path / "vim.toml")
    assert "docs/adapters.md" in caught.value.hint


def test_the_pieces(tmp_path):
    block = 'path = "a.md"\nhow = "block"\nstart = "<!-- a -->"\nend = "<!-- b -->"\nbody = """\nТекст\n"""\n'
    adapter = load(tmp_path, MINIMAL + FILE + "[[files]]\n" + block)
    assert adapter.pieces() == [Piece(".acme/a.json", "json", {}), Piece("a.md", "block", "Текст\n", "<!-- a -->", "<!-- b -->")]
