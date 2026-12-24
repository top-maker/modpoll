"""Run the commands of the quickstart pages as written: every site/guide/quickstart*.md, each in an empty directory.

A comment line directly before each code block of such a page says what the block is:

    % run                  a command; it has to exit 0
    % background: TEXT     a command that keeps running, such as a simulator; the next block starts once it has
                           printed TEXT, and it has to run until the page ends; with "listening on PORT"
                           in TEXT, the port has to be free before the command starts
    % output               what the reader is told to expect, not empty: every line is in the output of the last `% run`
    % file: NAME           a file the reader saves under NAME; it is written into the page's directory
    % not-run: REASON      a block that is not run, and why

An unmarked block fails. The versions and the catalog commit are filled in as the site build does (site/conf.py).
`mise run docs:quickstart` runs the pages (needs network and uv); tests/test_quickstart_pages.py checks the marks
without network.
"""

import os
from pathlib import Path
import re
import runpy
import signal
import socket
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
# Code fences, also the colon form of the code directives.
FENCE = re.compile(r"\s*(`{3,}|~{3,}|:{3,}(?=\{(?:code|code-block|sourcecode|literalinclude)\}))")
MARK = re.compile(r"% (?:(run|output)|(background|file|not-run): *(\S.*?)) *$")
TIMEOUT = 300  # seconds for one command; the first uvx run downloads the tool


def pages() -> list[Path]:
    return sorted((ROOT / "site/guide").glob("quickstart*.md"))


def source(page: Path) -> str:
    """The page as the site shows it, with the versions filled in."""
    conf = runpy.run_path(str(ROOT / "site/conf.py"), init_globals={"tags": set()})
    text = [page.read_text(encoding="utf-8")]
    conf["insert_versions"](None, page.stem, text)
    return text[0]


def blocks(text: str) -> list[tuple[str, str, str]]:
    """The code blocks of a page as (mark, argument, content); ValueError lists what is wrong with the marks."""
    found, errors = [], []
    lines = iter(enumerate(text.splitlines(), 1))
    before, ran = "", False
    for number, line in lines:
        fence = FENCE.match(line)
        if not fence:
            if line.startswith("    "):
                errors.append(f"line {number}: indented code cannot be marked; use a fenced block")
            elif line.startswith("% ") and not MARK.match(line):
                errors.append(f"line {number}: unknown mark: {line}")
            before = line
            continue
        content = []
        for _, inner in lines:
            if inner.strip().startswith(fence[1]) and not inner.strip().strip(fence[1][0]):
                break
            content.append(inner)
        mark = MARK.match(before)
        before = ""
        if not mark:
            errors.append(f"line {number}: code block without a mark")
            continue
        kind = mark[1] or mark[2]
        if kind == "output" and not ran:
            errors.append(f"line {number}: `% output` without a `% run` before it")
        if kind == "output" and not "".join(content).strip():
            errors.append(f"line {number}: empty `% output` block")
        ran = ran or kind == "run"
        found.append((kind, mark[3] or "", "\n".join(content)))
    if ran and not any(kind == "output" for kind, _, _ in found):
        errors.append("commands are run but no result is checked: add a `% output` block")
    if errors:
        raise ValueError("\n".join(errors))
    return found


def environment() -> dict[str, str]:
    """The environment of a reader: without this checkout's virtual environment and its tools."""
    env = {name: value for name, value in os.environ.items() if name != "VIRTUAL_ENV"}
    env["PATH"] = os.pathsep.join(p for p in env["PATH"].split(os.pathsep) if not Path(p).is_relative_to(ROOT))
    return env


def start(command: str, directory: str, log) -> subprocess.Popen:
    # Its own process group, so that stop() reaches everything the command started.
    return subprocess.Popen(
        ["bash", "-euo", "pipefail", "-c", command],
        cwd=directory,
        env=environment(),
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )


def stop(process: subprocess.Popen) -> None:
    for signum in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(process.pid, signum)
            process.wait(timeout=10)
        except ProcessLookupError:
            break
        except subprocess.TimeoutExpired:
            continue
    process.wait()


def require_free(mark: str) -> None:
    """RuntimeError if the port that the mark waits for is taken: modsim prints "listening on" before it binds."""
    if port := re.search(r"listening on (\d+)", mark):
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", int(port[1]))) == 0:
                raise RuntimeError(f"port {port[1]} is already in use: stop what listens there and run again")


def run_page(found: list[tuple[str, str, str]]) -> None:
    """Run the blocks of one page; RuntimeError says which command did not do what the page tells."""
    background: list[tuple[subprocess.Popen, str, Path]] = []
    output = ""
    with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as logs:
        try:
            for index, (kind, argument, content) in enumerate(found):
                if kind == "output":
                    missing = [line for line in content.splitlines() if line.rstrip() not in output]
                    if missing:
                        raise RuntimeError("expected lines are missing:\n" + "\n".join(missing) + f"\n---\n{output}")
                    continue
                if kind == "not-run":
                    continue
                if kind == "file":
                    (Path(directory) / argument).write_text(content + "\n", encoding="utf-8")
                    continue
                if kind == "background":
                    require_free(argument)
                print(f"$ {content}", flush=True)
                path = Path(logs) / str(index)
                with path.open("wb") as log:
                    process = start(content, directory, log)
                if kind == "background":
                    background.append((process, content, path))
                    deadline = time.monotonic() + TIMEOUT
                    while argument not in path.read_text(errors="replace"):
                        if process.poll() is not None or time.monotonic() > deadline:
                            raise RuntimeError(f"did not print {argument!r}: {content}\n{path.read_text()}")
                        time.sleep(0.2)
                    continue
                try:
                    code = process.wait(timeout=TIMEOUT)
                except subprocess.TimeoutExpired:
                    code = f"none after {TIMEOUT} s"
                finally:
                    stop(process)
                output = path.read_text(errors="replace")
                if code != 0:
                    raise RuntimeError(f"exit code {code}: {content}\n{output}")
            for process, content, path in background:
                if process.poll() is not None:
                    raise RuntimeError(f"stopped before the end of the page: {content}\n{path.read_text()}")
        finally:
            for process, _, _ in background:
                stop(process)


def main() -> int:
    # A terminated run, or one whose terminal is closed, still stops the simulators it started.
    for name in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda signum, frame: sys.exit(128 + signum))
    failed = []
    for page in pages():
        name = page.relative_to(ROOT).as_posix()
        print(f"== {name}", flush=True)
        try:
            run_page(blocks(source(page)))
        except (ValueError, RuntimeError) as error:
            print(f"{name}: {error}", file=sys.stderr, flush=True)
            failed.append(name)
    if failed:
        print("quickstart pages failed: " + ", ".join(failed), file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
