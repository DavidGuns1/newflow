"""Measured on the real texts. `NEWFLOW_SOURCE_ECC` names an unpacked copy of the pinned version, CI provides it; Ponytail joins when
`NEWFLOW_SOURCE_PONYTAIL` is set."""

import os
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

from newflow import cli
from newflow.catalog import index, library
from newflow.commands import show
from newflow.tokens import estimate

pytestmark = pytest.mark.skipif(not os.environ.get("NEWFLOW_SOURCE_ECC"), reason="NEWFLOW_SOURCE_ECC names no copy of the ECC texts")

# Both sets of docs/superpowers/specs/2026-12-23-newflow-measurements/catalog_search.py. The first one was used for tuning
TUNED = {
    "review python code": "python-reviewer",
    "typescript build error fix": "build-error-resolver react-build-resolver",
    "write end to end browser tests": "e2e-runner e2e-testing e2e",
    "slow postgres query and schema review": "database-reviewer postgres-patterns",
    "security audit of login code": "security-reviewer security-review security-scan",
    "remove dead code": "refactor-cleaner refactor-clean",
    "api contract between frontend and backend": "contract-first",
    "kotlin gradle build fails": "kotlin-build-resolver kotlin-build gradle-build",
    "accessibility check of a page": "a11y-architect accessibility",
    "plan a large feature": "planner plan feature-dev",
    "flutter widget review": "flutter-reviewer flutter-review flutter-dart-code-review",
    "improve search engine ranking of site": "seo-specialist seo",
    "django migration conflict": "django-build-resolver django-reviewer database-migrations",
    "page is slow, optimise performance": "performance-optimizer react-performance",
    "docker compose for local development": "docker-patterns",
    "errors are swallowed silently": "silent-failure-hunter",
    "test driven development workflow": "tdd-guide tdd-workflow tdd",
    "rust borrow checker compile error": "rust-build-resolver rust-build",
    "update documentation after change": "doc-updater update-docs",
    "design a rest api": "api-design",
}
NEW = {
    "review go code for concurrency bugs": "go-reviewer golang-patterns",
    "swift app does not compile": "swift-build-resolver",
    "check sql injection and leaked secrets": "security-reviewer security-review security-scan",
    "split work into steps before coding": "planner blueprint plan plan-orchestrate",
    "vue component review": "vue-reviewer vue-review",
    "c++ linker error": "cpp-build-resolver cpp-build",
    "pytorch tensor shape mismatch crash": "pytorch-build-resolver",
    "simplify recently changed code": "code-simplifier",
    "look up library documentation": "docs-lookup documentation-lookup",
    "java spring boot review": "java-reviewer springboot-patterns springboot-verification",
    "are code comments accurate": "comment-analyzer",
    "commit messages convention": "commit-reviewer conventional-commit-review",  # neither of them is in the pinned version
    "laravel tests": "laravel-tdd laravel-verification",
    "choose architecture for a system": "architect code-architect architecture-decision-records",
    "deployment pipeline with rollback": "deployment-patterns",
    "nestjs module structure": "nestjs-patterns",
    "react hooks review": "react-reviewer react-review react-patterns",
    "test coverage quality of a pull request": "pr-test-analyzer",
    "type design and invariants": "type-design-analyzer",
    "image layout shift on web page": "performance-optimizer react-performance web/performance",
}


@pytest.fixture(scope="module")
def ecc(tmp_path_factory) -> Iterator[Path]:
    """The index of the real texts. They are read where they lie: a copy of 870 files takes up to a minute on a busy Windows."""
    folders = {name: Path(os.environ.get(f"NEWFLOW_SOURCE_{name.upper()}") or tmp_path_factory.mktemp(name))
               for name in ("ecc", "ponytail")}
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("NEWFLOW_HOME", str(tmp_path_factory.mktemp("home")))
        patch.setattr(library, "ensure", folders.get)
        patch.setattr(library, "findings", lambda name: [])
        yield folders["ecc"]


@pytest.mark.parametrize("queries", [TUNED, NEW], ids=["tuned", "new"])
def test_nine_of_ten_questions_find_the_right_entry(ecc, queries):
    missed = {query: [entry.name for entry in index.find(query)] for query, right in queries.items()
              if not {entry.name for entry in index.find(query)} & set(right.split())}
    assert len(missed) <= len(queries) / 10, missed


def test_an_answer_costs_about_170_tokens(ecc, capsys):
    costs = []
    for query in [*TUNED, *NEW]:
        assert cli.main(["find", query]) == 0
        costs.append(estimate(capsys.readouterr().out))
    assert sum(costs) / len(costs) <= 185
    assert max(costs) <= 210


def test_every_name_leads_to_exactly_its_entry(ecc):
    listed = index.names()
    assert {kind: len(names) for kind, names in listed.items() if kind != "skill"} == {"agent": 68, "command": 94, "rule": 122}
    with index._index() as (_, entries):
        for kind, names in listed.items():
            for name in names:
                assert [(entry.kind, entry.name) for entry in index._named(entries, name, kind)] == [(kind, name)]
                assert name in [entry.name for entry in index._named(entries, name, None)]


def test_the_name_as_a_question_finds_the_entry(ecc):
    for kind, names in index.names().items():
        for name in names[::12]:
            assert (kind, name) in [(entry.kind, entry.name) for entry in index.find(name)[:2]]


def test_texts_that_name_each_other_are_found_by_these_names(ecc):
    """The ways in which the files of ECC write the name of another one."""
    forms = [r"\]\((\.\./(?:common|[a-z0-9-]+)/[\w-]+\.md)\)", r"[Ss]kill: `([a-z0-9-]+)`", r"`([a-z0-9-]+)` (?:agent|skill)\b",
             r"\b(ecc:[a-z][a-z0-9-]+)", r"\b((?:agents|commands|rules/common)/[a-z0-9-]+\.md)\b", r"\b(skills/[a-z0-9-]+/SKILL\.md)\b"]
    texts = [path.read_text(encoding="utf-8") for path in ecc.rglob("*.md")]
    with index._index() as (_, entries):
        for form in forms:
            named = {name for text in texts for name in re.findall(form, text)}
            known = {name for name in named if index._named(entries, name, None)}
            print(form, len(known), "of", len(named), sorted(named - known)[:12])
            assert len(known) >= 0.6 * len(named), sorted(named - known)  # the others are examples, or are not part of the library


def test_roles_without_writing_tools(ecc):
    with index._index() as (_, entries):
        agents = [entry for entry in entries.values() if entry.kind == "agent"]
    writers = {path.stem for path in (ecc / "agents").glob("*.md")
               if re.search(r"^tools:.*\b(?:Write|Edit)\b", path.read_text(encoding="utf-8"), re.MULTILINE)}
    assert {entry.name for entry in agents if not entry.read_only} == writers
    assert len(agents) - len(writers) == 40


def test_names_the_kit_itself_relies_on_exist(ecc):
    """A new pinned version may rename them."""
    listed = index.names()
    assert {*listed["skill"], *listed["command"]} >= show.MEMORY
    flow = (Path(index.__file__).parents[1] / "data" / "flow.md").read_text(encoding="utf-8")
    roles = set(re.findall(r"as `([a-z-]+)`", flow))
    assert {"planner", "tdd-guide", "security-reviewer"} == roles
    assert roles <= set(listed["agent"])
    assert not index.get("flow")  # `newflow show flow` is ours
