"""The conditions for the stable versions (.github/scripts/release.py conditions)."""

import importlib.util
import json
from pathlib import Path
import subprocess
import urllib.error

import pytest

spec = importlib.util.spec_from_file_location(
    "release", Path(__file__).with_name("release.py")
)
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)

SHA = "a" * 40
BUG = {"number": 7, "title": "Wrong value", "labels": [{"name": "bug"}]}


class GitHub:
    """A fake issue and check-run service, paged like GitHub's."""

    def __init__(self, issues=(), runs=(), error=None):
        self.issues, self.runs, self.error = list(issues), list(runs), error

    def __call__(self, url, token=None):
        if self.error:
            raise self.error
        page = int(url.rsplit("&page=", 1)[1])
        if "/check-runs" in url:
            assert f"/commits/{SHA}/" in url
            return {
                "total_count": len(self.runs),
                "check_runs": page_of(self.runs, page),
            }
        assert "/issues?state=open" in url
        return page_of(self.issues, page)


def page_of(items, page):
    return items[(page - 1) * 100 : page * 100]


def check_run(conclusion, name="check:full", id=1):
    return {"id": id, "name": name, "head_sha": SHA, "conclusion": conclusion}


class Commands:
    """git and mise: every command succeeds unless its task is named in `failing`."""

    def __init__(self, failing=(), missing=(), dirty=""):
        self.failing, self.missing, self.dirty = failing, missing, dirty
        self.tasks = []

    def __call__(self, command, **kwargs):
        if command[0] in self.missing:
            raise FileNotFoundError(command[0])
        out = ""
        if command[:2] == ["git", "rev-parse"]:
            out = SHA + "\n"
        elif command[:2] == ["git", "status"]:
            out = self.dirty
        elif command[0] != "npm":
            assert command[:2] == ["mise", "run"]
            self.tasks.append(" ".join(command[2:]))
        code = int(any(task in command for task in self.failing))
        return subprocess.CompletedProcess(command, code, out or "boom\n" * code)


def exceptions(tmp_path, content="[]"):
    path = tmp_path / release.EXCEPTIONS
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return tmp_path


def conditions(root, github=None, commands=None):
    github = github or GitHub(runs=[check_run("success")])
    result = release.check_conditions(root, fetch=github, run=commands or Commands())
    return {item.name: item for item in result}


def readings(root, **github):
    return conditions(root, GitHub(**github))[release.NO_READING_ERROR]


def test_all_conditions_hold_and_the_existing_checks_are_run(tmp_path, capsys):
    commands = Commands()
    result = conditions(exceptions(tmp_path), commands=commands)
    assert [item.status for item in result.values()] == ["holds"] * 5
    assert commands.tasks == [
        "test packages/modpoll-wot/tests/test_value_offset.py",
        "wot:test",
        "wot:js",
        "wot:js-schemas",
        "test packages/modpoll-wot/tests/test_trial_models.py",
    ]


def test_a_failing_check_and_a_missing_tool_are_told_apart(tmp_path):
    root = exceptions(tmp_path)
    failed = conditions(root, commands=Commands(failing=["wot:js"]))[release.VECTORS]
    assert failed.status == "fails"
    assert "mise run wot:js failed" in failed.details
    assert "boom" in "\n".join(failed.details)
    unknown = conditions(root, commands=Commands(missing=["mise"]))[release.VECTORS]
    assert unknown.status == "unknown"


@pytest.mark.parametrize(
    "runs, status",
    [
        ([], "unknown"),
        ([check_run("skipped")], "unknown"),
        ([check_run(None)], "unknown"),
        ([check_run("success", name="check")], "unknown"),
        ([check_run("success", name="modsim release gate / check:full")], "holds"),
        ([check_run("failure")], "fails"),
        ([check_run("failure", id=1), check_run("success", id=2)], "holds"),
        (
            [check_run("success"), check_run("failure", name="x / check:full", id=2)],
            "fails",
        ),
    ],
)
def test_check_full_must_have_succeeded_on_the_commit(tmp_path, runs, status):
    result = conditions(exceptions(tmp_path), GitHub(runs=runs))
    assert result[release.CHECK_FULL].status == status


def test_uncommitted_changes_leave_check_full_unknown(tmp_path):
    result = conditions(exceptions(tmp_path), commands=Commands(dirty=" M a\n"))
    assert result[release.CHECK_FULL].status == "unknown"


def test_no_open_bug_issue(tmp_path):
    other = {"number": 1, "title": "Idea", "labels": [{"name": "enhancement"}]}
    assert readings(exceptions(tmp_path), issues=[other]).status == "holds"


def test_an_open_bug_issue_fails_also_on_a_later_page_and_pull_requests_do_not(
    tmp_path,
):
    labelled = {"labels": [{"name": "chore"}], "title": "t"}
    issues = [{**labelled, "number": n} for n in range(100, 200)]
    pull = {**BUG, "number": 8, "pull_request": {}}
    result = readings(exceptions(tmp_path), issues=[*issues, BUG, pull])
    assert result.status == "fails"
    assert result.details == ("#7 Wrong value",)


def test_an_excepted_bug_issue_is_printed_with_its_reason(tmp_path):
    root = exceptions(tmp_path, json.dumps([{"issue": 7, "reason": "1.x only"}]))
    result = readings(root, issues=[BUG])
    assert result.status == "holds"
    assert result.details == ("#7 Wrong value (excepted: 1.x only)",)


def test_a_closed_issue_in_the_list_is_ignored(tmp_path):
    root = exceptions(tmp_path, json.dumps([{"issue": 7, "reason": "1.x only"}]))
    result = readings(root)
    assert result.status == "holds" and result.details == ()


def test_open_issues_without_a_label_are_only_a_reminder(tmp_path):
    result = readings(
        exceptions(tmp_path), issues=[{"number": 3, "title": "Help", "labels": []}]
    )
    assert result.status == "holds"
    assert result.details == ("reminder, no label: #3 Help",)


def test_no_answer_from_github_is_not_success(tmp_path):
    result = conditions(
        exceptions(tmp_path), GitHub(error=urllib.error.URLError("offline"))
    )
    assert result[release.NO_READING_ERROR].status == "unknown"
    assert result[release.CHECK_FULL].status == "unknown"


@pytest.mark.parametrize(
    "content",
    [
        None,
        "{",
        "{}",
        '[{"issue": 7}]',
        '[{"issue": 7, "reason": " "}]',
        '[{"issue": "7", "reason": "x"}]',
        '[{"issue": true, "reason": "x"}]',
        '[{"issue": 7, "reason": "x"}, {"issue": 7, "reason": "y"}]',
        '[{"issue": 7, "reason": "x", "note": "y"}]',
    ],
)
def test_an_unreadable_exception_list_is_not_success(tmp_path, content):
    if content is not None:
        exceptions(tmp_path, content)
    assert readings(tmp_path).status == "unknown"


def test_the_tracked_exception_list_is_valid():
    release.read_exceptions(release.ROOT)


@pytest.mark.parametrize("status, code", [("holds", 0), ("fails", 1), ("unknown", 1)])
def test_the_command_prints_each_condition_and_fails_unless_all_hold(
    monkeypatch, capsys, status, code
):
    result = [release.Condition("Something", status, ("detail",))]
    monkeypatch.setattr(release, "check_conditions", lambda: result)
    assert release.main(["conditions"]) == code
    assert (
        capsys.readouterr().out == f"{status.upper():7}  Something\n         detail\n"
    )
