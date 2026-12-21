"""Initialize this clone: check each setup step, run what is missing, then summarize.

Run by `mise run setup` in a terminal, once per clone; running it again is cheap. Each step first
runs a read-only check (no file written, no tool installed); when it passes the step is present
and skipped without asking. Steps:

- deps: `mise run deps`. Its check is `uv sync --check --offline` against the locked workspace,
  and `.env.worktree` present in a linked worktree; when uv cannot run, deps (idempotent) runs.
- hooks: enable the tracked git hooks in `.githooks` with
  `git config core.hooksPath .githooks`. Its check reads `core.hooksPath`.

Both are low-risk (idempotent, writing only ignored files in the clone or its git config, no
secrets) and run without asking. Replacing another `core.hooksPath` value overwrites existing
configuration, so that write is confirmed with `[Y/n]` (Enter accepts); nothing here can lose
data, so no question defaults to no. A command's output is captured and shown only when its
step fails (its last 20 lines). A declined or failed step affects only itself.

With WS_SETUP_SUMMARY=1 (set by a caller that initializes several repositories) no per-step
progress is printed: a question goes to stderr naming the repository, and stdout holds only a
failed command's output tail and one final line of the non-zero ready, done, skipped and missing
counts followed by the missing steps, a failed one counted as missing and marked as such:
`ready 1, done 1` or `done 1, missing 1, missing: deps (failed)` (`nothing to do` when every count
is zero). Without WS_SETUP_SUMMARY the closing line is the same, prefixed with the repository name.
A declined (skipped) step does not fail the run.

Without a terminal on stdin nothing is written: the script only reports, and exits non-zero
when a step is missing. `mise trust` is left to the caller, and no secret value is printed.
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
    # The question asked before a write that is not low-risk; None runs the write without asking.
    confirm: Optional[str] = None


@dataclass(frozen=True)
class Applied:
    ok: bool
    reason: str
    output: str


@dataclass(frozen=True)
class Step:
    name: str
    title: str
    done: str
    check: Callable[[], Check]
    apply: Callable[[], Applied]
    fix: str = ""


@dataclass(frozen=True)
class Outcome:
    name: str
    title: str
    status: str
    detail: str


@dataclass(frozen=True)
class Report:
    """Where a run's lines go. In summary mode (WS_SETUP_SUMMARY=1) per-step lines are left out."""

    summary: bool = False

    def line(self, status: str, text: str) -> None:
        if not self.summary:
            print(f"  {status:<9}{text}")

    def detail(self, status: str, name: str, reason: str, fix: str = "") -> None:
        if self.summary:
            suffix = f" (fix: {fix})" if fix else ""
            print(f"{status}: {name}: {reason}{suffix}")

    def tail(self, output: str) -> None:
        """The last lines of a failed command's output; in summary mode unindented, for the caller to indent."""
        indent = "" if self.summary else "    "
        for tail in tail_lines(output):
            print(f"{indent}{tail}")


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
    # A read-only check: a mise shim must not install a missing uv here.
    env = {**os.environ, "MISE_AUTO_INSTALL": "false"}
    try:
        result = subprocess.run([*DEPS_SYNC, "--check", "--offline"], env=env, capture_output=True, text=True)
    except OSError as error:
        # Up to date cannot be judged, so deps (idempotent) runs.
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
        # Replacing another value overwrites existing configuration, so it is confirmed.
        return Check(
            False,
            f"core.hooksPath is {current!r}, not {HOOKS_DIR}",
            confirm=f"Replace core.hooksPath {current!r} with {HOOKS_DIR} to enable the git hooks",
        )
    return Check(True, f"core.hooksPath is {HOOKS_DIR}")


def steps() -> list[Step]:
    return [
        Step(
            name="deps",
            title="install dependencies",
            done="environment in sync with uv.lock",
            check=deps_check,
            apply=lambda: run_command(["mise", "run", "deps"]),
            fix="mise run deps",
        ),
        Step(
            name="hooks",
            title=f"enable the git hooks in {HOOKS_DIR}",
            done=f"core.hooksPath is {HOOKS_DIR}",
            check=hooks_check,
            apply=lambda: run_command(HOOKS_ENABLE),
            fix=" ".join(HOOKS_ENABLE),
        ),
    ]


def ask_yes(question: str) -> bool:
    """Enter accepts; EOF on the terminal is a no."""
    try:
        answer = input(f"  {question}").strip().lower()
    except EOFError:
        return False
    return answer in ("", "y", "yes")


def ask_on_stderr(name: str) -> Callable[[str], bool]:
    """Summary mode: the question names the repository and goes to stderr, so stdout holds only the summary."""

    def ask(question: str) -> bool:
        print(f"{name}: {question}", end="", file=sys.stderr, flush=True)
        answer = sys.stdin.readline()
        if not answer:
            return False
        return answer.strip().lower() in ("", "y", "yes")

    return ask


def tail_lines(output: str) -> list[str]:
    return output.split("\n")[-TAIL_LINES:] if output else []


def run_step(step: Step, ask: Optional[Callable[[str], bool]], report: Optional[Report] = None) -> Outcome:
    """Apply the step only if it is not ready and may be applied; confirm it first unless it is low-risk.

    `ask` is None without a terminal: the step is then only reported.
    """
    report = report or Report()
    check = step.check()
    if check.ready:
        report.line(PRESENT, f"{step.title}: {check.detail}")
        return Outcome(step.name, step.title, PRESENT, check.detail)
    if ask is None:
        report.line(MISSING, f"{step.title}: {check.detail}")
        report.detail(MISSING, step.name, check.detail, step.fix)
        return Outcome(step.name, step.title, MISSING, check.detail)
    if check.confirm is not None and not ask(f"{check.confirm}? [Y/n] "):
        report.line(SKIPPED, f"{step.title} (declined)")
        return Outcome(step.name, step.title, SKIPPED, "declined")
    applied = step.apply()
    if not applied.ok:
        report.line(FAILED, f"{step.title}: {applied.reason}")
        report.detail(FAILED, step.name, applied.reason, step.fix)
        report.tail(applied.output)
        return Outcome(step.name, step.title, FAILED, applied.reason)
    report.line(DONE, f"{step.title}: {step.done}")
    return Outcome(step.name, step.title, DONE, step.done)


def summary_line(outcomes: list[Outcome]) -> str:
    """`ready N, done N, skipped N, missing N` (non-zero counts only, a failed step counted as missing),
    then `missing:` and the names of the missing steps, a failed one marked `<name> (failed)`;
    `nothing to do` when every count is zero."""
    parts = [
        f"{label} {count}"
        for label, statuses in (("ready", (PRESENT,)), ("done", (DONE,)), ("skipped", (SKIPPED,)), ("missing", (MISSING, FAILED)))
        if (count := sum(o.status in statuses for o in outcomes))
    ]
    missing = [f"{o.name} (failed)" if o.status == FAILED else o.name for o in outcomes if o.status in (MISSING, FAILED)]
    if missing:
        parts.append(f"missing: {', '.join(missing)}")
    return ", ".join(parts) or "nothing to do"


def summarize(name: str, outcomes: list[Outcome], summary: bool = False) -> int:
    """Print the summary line (prefixed with the repository name outside summary mode); non-zero when a
    step is missing or failed. A declined (skipped) step does not fail the run."""
    unmet = [o for o in outcomes if o.status in (MISSING, FAILED)]
    if summary:
        print(summary_line(outcomes))
        return 1 if unmet else 0
    print(f"{name}: {summary_line(outcomes)}")
    for outcome in unmet:
        Report().line(outcome.status, f"{outcome.title}: {outcome.detail}")
    return 1 if unmet else 0


def main() -> int:
    os.chdir(rev_parse("--show-toplevel"))
    name = repository_name()
    report = Report(summary=os.environ.get("WS_SETUP_SUMMARY") == "1")
    if not report.summary:
        print(f"== {name}: setup ==")
    interactive = sys.stdin.isatty()
    ask: Optional[Callable[[str], bool]] = None
    if interactive:
        ask = ask_on_stderr(name) if report.summary else ask_yes
    outcomes = [run_step(step, ask, report) for step in steps()]
    if not interactive and not report.summary:
        print("No terminal on stdin: checked only, nothing was written. Run `mise run setup` in a terminal to apply the missing steps.")
    return summarize(name, outcomes, report.summary)


if __name__ == "__main__":
    sys.exit(main())
