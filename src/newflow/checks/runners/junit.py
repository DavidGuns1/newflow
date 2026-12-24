"""Tests out of a JUnit report. There is no standard for it, so nothing is taken for granted but the word `testcase`."""

import posixpath
from collections.abc import Iterator
from pathlib import Path
from xml.etree import ElementTree

from newflow.checks.runners import Case, merge, repo_path
from newflow.errors import NewflowError

STATUS = {"failure": "failed", "error": "failed", "skipped": "skipped"}


def read(file: Path, where: Path, cwd: Path) -> list[Case]:
    """`cwd` is the folder of the suite: the files named in the report count from there."""
    try:
        root = ElementTree.fromstring(file.read_bytes())  # noqa: S314 - the project's own tests have just written it
    except ElementTree.ParseError as error:
        raise NewflowError(f"{file} is not a JUnit report: {error}") from error
    cases: dict[str, Case] = {}
    for element, source in _elements(root):
        case = Case(_id(element, source, where, cwd), "passed", _seconds(element.get("time", "")), "")
        for child in element:
            if status := STATUS.get(_tag(child)):
                case = merge(case, Case(case.id, status, 0.0, child.get("message") or (child.text or "").strip()))
        cases[case.id] = merge(cases.get(case.id), case)
    return list(cases.values())


def _elements(root: ElementTree.Element) -> Iterator[tuple[ElementTree.Element, str]]:
    """Every test with its file, which may stand at the test or at a suite around it."""
    waiting = [(root, "")]
    while waiting:
        element, source = waiting.pop()
        source = element.get("file") or source
        if _tag(element) == "testcase":
            yield element, source
        else:
            waiting.extend((child, source) for child in reversed(element))


def _tag(element: ElementTree.Element) -> str:
    return element.tag.rpartition("}")[2]


def _id(element: ElementTree.Element, source: str, where: Path, cwd: Path) -> str:
    group = element.get("classname") or ""
    module = posixpath.splitext(source.replace("\\", "/"))[0].replace("/", ".")
    if module and f"{group}.".startswith(f"{module}."):  # pytest: tests.unit.test_cart.TestCart
        group = group[len(module) + 1:].replace(".", "::")
    file = source and (repo_path(where, cwd, source) or source)
    return "::".join(filter(None, (file, group, element.get("name")))) or "test without a name"


def _seconds(text: str) -> float:
    try:
        return float(text.replace(",", ""))
    except ValueError:
        return 0.0
