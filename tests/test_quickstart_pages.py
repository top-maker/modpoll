"""The quickstart pages without network: each code block is marked and the tested set is complete.

`mise run docs:quickstart` runs the commands (scripts/quickstart_pages.py).
"""

from pathlib import Path
import re
import runpy
import tomllib

import pytest

ROOT = Path(__file__).resolve().parents[1]
script = runpy.run_path(str(ROOT / "scripts/quickstart_pages.py"))


def test_the_tested_set_names_two_versions_and_a_full_commit():
    tested = tomllib.loads((ROOT / "site/tested-set.toml").read_text())
    assert set(tested) == {"modpoll", "modsim", "catalog"}
    for name in ("modpoll", "modsim"):
        assert re.fullmatch(r"\d+\.\d+\.\d+((a|b|rc)\d+)?", tested[name])
    assert re.fullmatch("[0-9a-f]{40}", tested["catalog"])


@pytest.mark.parametrize("page", script["pages"](), ids=lambda page: page.name)
def test_every_code_block_is_run_or_marked_and_takes_the_tested_set(page):
    text = script["source"](page)
    script["blocks"](text)
    assert not re.search(r"@[a-z-]+@", text), "unknown placeholder"
    # A version or commit written into the page would not move with the set.
    written = page.read_text()
    assert not re.search(r"(modpoll|modsim)==\d|/open-modbus-catalog/(tree/)?[0-9a-f]{7}", written)


def test_the_pages_are_found():
    assert ROOT / "site/guide/quickstart-read.md" in script["pages"]()


@pytest.mark.parametrize(
    "text, error",
    [
        ("```bash\nls\n```\n", "without a mark"),
        ("% run\n\n```bash\nls\n```\n", "without a mark"),
        ("% skip\n```bash\nls\n```\n", "unknown mark"),
        ("% not-run:\n```bash\nls\n```\n", "unknown mark"),
        ("::::{only} preview\n~~~\nls\n~~~\n::::\n", "without a mark"),
        (":::{code-block} bash\nls\n:::\n", "without a mark"),
        ("Text:\n\n    ls\n", "indented code"),
        ("% output\n```text\na\n```\n", "without a `% run`"),
        ("% run\n```bash\nls\n```\n", "no result is checked"),
    ],
)
def test_a_wrong_mark_is_refused(text, error):
    with pytest.raises(ValueError, match=error):
        script["blocks"](text)


def test_a_page_that_keeps_its_promise_passes_and_its_background_command_is_stopped(tmp_path):
    marker = tmp_path / "stopped"
    server = f"trap 'touch {marker}; exit' TERM; echo ready; while :; do sleep 0.1; done"
    script["run_page"]([("background", "ready", server), ("run", "", "echo 1 V"), ("output", "", "1 V")])
    assert marker.exists()


def test_a_file_block_is_written_into_the_directory_of_the_page():
    found = script["blocks"]("% file: a.txt\n```text\n1 V\n```\n% run\n```bash\ncat a.txt\n```\n% output\n```\n1 V\n```\n")
    assert found[0] == ("file", "a.txt", "1 V")
    script["run_page"](found)


@pytest.mark.parametrize(
    "found, error",
    [
        ([("run", "", "false")], "exit code 1"),
        ([("run", "", "echo 2 V"), ("output", "", "1 V")], "expected lines are missing"),
        ([("background", "ready", "echo no")], "did not print"),
        ([("background", "ready", "echo ready"), ("run", "", "sleep 0.5")], "stopped before the end"),
    ],
)
def test_a_broken_command_fails_the_page(found, error):
    with pytest.raises(RuntimeError, match=error):
        script["run_page"](found)
