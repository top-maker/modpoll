"""The quickstart pages without network: each code block is marked and the tested set is complete.

`mise run docs:quickstart` runs the commands (scripts/quickstart_pages.py).
"""

from pathlib import Path
import re
import runpy
import signal
import socket
import subprocess
import sys
import time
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
        ("% run\n```bash\nls\n```\n% output\n```\n\n```\n", "empty `% output`"),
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


def test_a_port_that_is_taken_fails_the_page_before_the_command_starts(tmp_path):
    started = tmp_path / "started"
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        mark = f"listening on {taken.getsockname()[1]}"
        with pytest.raises(RuntimeError, match="already in use"):
            script["run_page"]([("background", mark, f"touch {started}; echo {mark}; sleep 30")])
    assert not started.exists()


@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP"])
def test_a_terminated_run_stops_the_commands_it_started(tmp_path, name):
    if not hasattr(signal, name):
        pytest.skip(f"no {name} on this platform")
    started, stopped = tmp_path / "started", tmp_path / "stopped"
    server = f"trap 'touch {stopped}; exit' TERM; echo ready; while :; do sleep 0.1; done"
    found = [("background", "ready", server), ("run", "", f"touch {started}; sleep 30")]
    code = f"""
import runpy, sys
main = runpy.run_path({str(ROOT / "scripts/quickstart_pages.py")!r})["main"]
main.__globals__.update(source=lambda page: "", blocks=lambda text: {found!r})
main.__globals__["pages"] = lambda: [main.__globals__["ROOT"] / "page.md"]
sys.exit(main())
"""
    run = subprocess.Popen([sys.executable, "-c", code])
    try:
        deadline = time.monotonic() + 20
        while not started.exists():
            assert run.poll() is None and time.monotonic() < deadline
            time.sleep(0.05)
        run.send_signal(getattr(signal, name))
        assert run.wait(timeout=20) == 128 + getattr(signal, name)
        assert stopped.exists()
    finally:
        run.kill()
