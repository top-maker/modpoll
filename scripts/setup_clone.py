"""Initialize this clone: check each setup step, confirm before writing, then summarize.

Run by `mise run setup` in a terminal, once per clone. Steps:

- deps: `mise run deps`. Its check is read-only: `uv sync --check` against the
  locked workspace, and `.env.worktree` present in a linked worktree.
- hooks: enable the tracked git hooks in `.githooks` with
  `git config core.hooksPath .githooks`. Its check reads `core.hooksPath`.

Each confirmation is `[Y/n]`: Enter accepts. No step here can lose data (none
overwrites or deletes a file, key or uncommitted work), so none defaults to no.
A command's output is captured and shown only when its step fails.
Without a terminal on stdin nothing is written: the script only reports, and
exits non-zero when a step is missing. A declined or failed step affects only
itself. `mise trust` is left to the caller, and no secret value is printed.
"""

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from worktree_env import ENV_FILE, is_linked_worktree, rev_parse

HOOKS_DIR = ".githooks"
DEPS_SYNC = ["uv", "sync", "--locked", "--all-packages", "--all-extras", "--group", "dev"]
HOOKS_ENABLE = ["git", "config", "core.hooksPath", HOOKS_DIR]
# Lines of a failed command's output shown under its step.
TAIL_LINES = 20

PRESENT = "present"
DONE = "done"
SKIPPED = "skipped"
MISSING = "missing"
FAILED = "failed"


@dataclass(frozen=True)
class Check:
    ready: bool
    detail: str


@dataclass(frozen=True)
class Applied:
    ok: bool
    reason: str
    output: str


@dataclass(frozen=True)
class Step:
    name: str
    title: str
    question: str
    done: str
    check: Callable[[], Check]
    apply: Callable[[], Applied]


@dataclass(frozen=True)
class Outcome:
    name: str
    title: str
    status: str
    detail: str


def line(status: str, text: str) -> None:
    print(f"  {status:<9}{text}")


def repository_name() -> str:
    """The parent of the common Git directory, so a linked worktree reports its main checkout's name."""
    return Path(rev_parse("--git-common-dir")).parent.name


def run_command(cmd: list[str]) -> Applied:
    """Run a write command with its output captured, without auto-installing mise tools."""
    env = {**os.environ, "MISE_TASK_RUN_AUTO_INSTALL": "false"}
    try:
        result = subprocess.run(cmd, env=env, capture_output=True, text=True)
    except OSError as error:
        return Applied(False, f"could not start: {error.strerror or error}", "")
    output = "\n".join(part.rstrip() for part in (result.stdout, result.stderr) if part and part.strip())
    if result.returncode != 0:
        return Applied(False, f"exited with status {result.returncode}", output)
    return Applied(True, "", "")


def deps_check() -> Check:
    try:
        result = subprocess.run([*DEPS_SYNC, "--check"], capture_output=True, text=True)
    except OSError as error:
        return Check(False, f"cannot run uv: {error}")
    if result.returncode != 0:
        return Check(False, "virtual environment is not in sync with uv.lock")
    if is_linked_worktree() and not Path(ENV_FILE).exists():
        return Check(False, f"{ENV_FILE} is missing in this linked worktree")
    return Check(True, "environment in sync with uv.lock")


def hooks_check() -> Check:
    result = subprocess.run(["git", "config", "--get", "core.hooksPath"], capture_output=True, text=True)
    current = result.stdout.strip()
    if not current:
        return Check(False, "core.hooksPath is unset")
    if current != HOOKS_DIR:
        return Check(False, f"core.hooksPath is {current!r}, not {HOOKS_DIR}")
    return Check(True, f"core.hooksPath is {HOOKS_DIR}")


def steps() -> list[Step]:
    return [
        Step(
            name="deps",
            title="install dependencies",
            question="Install dependencies",
            done="environment in sync with uv.lock",
            check=deps_check,
            apply=lambda: run_command(["mise", "run", "deps"]),
        ),
        Step(
            name="hooks",
            title=f"enable the git hooks in {HOOKS_DIR}",
            question=f"Enable the git hooks in {HOOKS_DIR} (git config core.hooksPath {HOOKS_DIR})",
            done=f"core.hooksPath is {HOOKS_DIR}",
            check=hooks_check,
            apply=lambda: run_command(HOOKS_ENABLE),
        ),
    ]


def ask_yes(question: str) -> bool:
    """Enter accepts; EOF on the terminal is a no."""
    try:
        answer = input(question).strip().lower()
    except EOFError:
        return False
    return answer in ("", "y", "yes")


def tail_lines(output: str) -> list[str]:
    return output.split("\n")[-TAIL_LINES:] if output else []


def run_step(step: Step, ask: Optional[Callable[[str], bool]]) -> Outcome:
    """Apply the step only if it is not ready, may be applied and is confirmed.

    `ask` is None without a terminal: the step is then only reported.
    """
    check = step.check()
    if check.ready:
        line(PRESENT, f"{step.title}: {check.detail}")
        return Outcome(step.name, step.title, PRESENT, check.detail)
    if ask is None:
        line(MISSING, f"{step.title}: {check.detail}")
        return Outcome(step.name, step.title, MISSING, check.detail)
    if not ask(f"  {step.question}? [Y/n] "):
        line(SKIPPED, f"{step.title} (declined)")
        return Outcome(step.name, step.title, SKIPPED, "declined")
    applied = step.apply()
    if not applied.ok:
        line(FAILED, f"{step.title}: {applied.reason}")
        for tail in tail_lines(applied.output):
            print(f"    {tail}")
        return Outcome(step.name, step.title, FAILED, applied.reason)
    line(DONE, f"{step.title}: {step.done}")
    return Outcome(step.name, step.title, DONE, step.done)


def summarize(name: str, outcomes: list[Outcome]) -> int:
    counts = {status: sum(o.status == status for o in outcomes) for status in (DONE, SKIPPED, MISSING, FAILED)}
    print(f"{name}: done {counts[DONE]}, skipped {counts[SKIPPED]}, missing {counts[MISSING]}, failed {counts[FAILED]}")
    for outcome in outcomes:
        if outcome.status in (MISSING, FAILED):
            line(outcome.status, f"{outcome.title}: {outcome.detail}")
    return 1 if counts[MISSING] or counts[FAILED] else 0


def main() -> int:
    os.chdir(rev_parse("--show-toplevel"))
    name = repository_name()
    print(f"== {name}: setup ==")
    interactive = sys.stdin.isatty()
    ask = ask_yes if interactive else None
    outcomes = [run_step(step, ask) for step in steps()]
    if not interactive:
        print("No terminal on stdin: checked only, nothing was written. Run `mise run setup` in a terminal to apply the missing steps.")
    return summarize(name, outcomes)


if __name__ == "__main__":
    sys.exit(main())
