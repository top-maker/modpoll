"""Tests for `scripts/setup_clone.py`, which `mise run setup` runs.

Each test runs the script in a throwaway repository with fake `uv` and `mise`
first on PATH. The fakes log their calls and fail or succeed on request, so the
tests stay offline and never touch the real environment. Terminal behaviour is
driven through a pseudo-terminal.
"""

import contextlib
import io
import json
import os
import pty
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "setup_clone.py"
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import setup_clone  # noqa: E402

FAKE_TOOL = """#!{python}
import json, os, sys

tool = os.path.basename(sys.argv[0])
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps({{"tool": tool, "args": args, "auto_install": os.environ.get("MISE_TASK_RUN_AUTO_INSTALL")}}) + "\\n")

if tool == "uv" and "--check" in args:
    sys.exit(int(os.environ.get("FAKE_UV_CHECK", "0")))
if tool == "mise":
    print("fake-mise-progress")
    for n in range(int(os.environ.get("FAKE_MISE_LINES", "0"))):
        print(f"fake-mise-line-{{n}}")
    if int(os.environ.get("FAKE_MISE_EXIT", "0")):
        print("fake-mise-error", file=sys.stderr)
    sys.exit(int(os.environ.get("FAKE_MISE_EXIT", "0")))
sys.exit(0)
"""


class SetupCloneTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / "main"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "calls.jsonl"
        for tool in ("uv", "mise"):
            path = self.bin / tool
            path.write_text(FAKE_TOOL.format(python=sys.executable))
            path.chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "FAKE_LOG": str(self.log),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
            "GIT_AUTHOR_NAME": "test",
            "GIT_AUTHOR_EMAIL": "test@example.test",
            "GIT_COMMITTER_NAME": "test",
            "GIT_COMMITTER_EMAIL": "test@example.test",
        }
        self.git(self.root, "init", "-q", str(self.repo))
        self.git(self.repo, "commit", "-q", "--allow-empty", "-m", "init")

    def git(self, cwd, *args):
        subprocess.run(["git", *args], cwd=cwd, env=self.env, check=True, capture_output=True)

    def git_out(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, env=self.env, check=True, capture_output=True, text=True).stdout

    def hooks_path(self):
        result = subprocess.run(
            ["git", "config", "--get", "core.hooksPath"], cwd=self.repo, env=self.env, capture_output=True, text=True
        )
        return result.stdout.strip()

    def install_hook(self):
        self.git(self.repo, "config", "core.hooksPath", ".githooks")

    def snapshot(self):
        hooks_dir = Path(self.git_out("rev-parse", "--path-format=absolute", "--git-path", "hooks").strip())
        return {
            "status": self.git_out("status", "--porcelain"),
            "config": self.git_out("config", "--local", "--list"),
            "hooks": sorted(os.listdir(hooks_dir)) if hooks_dir.exists() else [],
        }

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def run_script(self, *, cwd=None, terminal_answers=None, extra_env=None):
        """Run the script; return (exit code, output). `terminal_answers` makes stdin a pseudo-terminal."""
        env = {**self.env, **(extra_env or {})}
        cwd = cwd or self.repo
        if terminal_answers is None:
            proc = subprocess.run(
                [sys.executable, str(SCRIPT)],
                cwd=cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
            )
            return proc.returncode, proc.stdout + proc.stderr
        master, slave = pty.openpty()
        proc = subprocess.Popen(
            [sys.executable, str(SCRIPT)],
            cwd=cwd,
            env=env,
            stdin=slave,
            stdout=slave,
            stderr=slave,
            close_fds=True,
        )
        os.close(slave)
        os.write(master, terminal_answers.encode())
        chunks = []
        while True:
            try:
                data = os.read(master, 4096)
            except OSError:
                break
            if not data:
                break
            chunks.append(data)
        os.close(master)
        proc.wait()
        # A pseudo-terminal returns CRLF line ends, and it does not echo a newline after an answer
        # that was written before the script read it, so a status line may follow its prompt.
        return proc.returncode, b"".join(chunks).decode(errors="replace").replace("\r\n", "\n")

    def run_summary(self, *, terminal_answers=None, extra_env=None):
        """Run the script with WS_SETUP_SUMMARY=1; return (exit code, stdout, stderr).

        With `terminal_answers` stdin is a pseudo-terminal; stdout and stderr are always captured apart.
        """
        env = {**self.env, "WS_SETUP_SUMMARY": "1", **(extra_env or {})}
        if terminal_answers is None:
            proc = subprocess.run(
                [sys.executable, str(SCRIPT)], cwd=self.repo, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True
            )
            return proc.returncode, proc.stdout, proc.stderr
        master, slave = pty.openpty()
        popen = subprocess.Popen(
            [sys.executable, str(SCRIPT)],
            cwd=self.repo,
            env=env,
            stdin=slave,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            close_fds=True,
        )
        os.close(slave)
        os.write(master, terminal_answers.encode())
        out, err = popen.communicate()
        os.close(master)
        return popen.returncode, out, err

    def test_summary_mode_prints_one_line_when_everything_is_ready(self):
        self.install_hook()

        code, out, err = self.run_summary(terminal_answers="n\nn\n")

        self.assertEqual(code, 0, out + err)
        self.assertEqual(out, "ready 2\n")
        self.assertEqual(err, "")
        self.assertEqual([c for c in self.calls() if c["tool"] == "mise"], [])

    def test_summary_mode_asks_confirmed_steps_on_stderr_naming_the_repository(self):
        self.git(self.repo, "config", "core.hooksPath", ".husky")

        code, out, err = self.run_summary(terminal_answers="n\n")

        self.assertEqual(code, 0, out + err)
        self.assertEqual(err, "main: Replace core.hooksPath '.husky' with .githooks to enable the git hooks? [Y/n] ")
        self.assertEqual(out, "ready 1, skipped 1\n")
        self.assertEqual(self.hooks_path(), ".husky")

    def test_summary_mode_runs_low_risk_steps_without_asking(self):
        code, out, err = self.run_summary(terminal_answers="n\nn\n", extra_env={"FAKE_UV_CHECK": "1"})

        self.assertEqual(code, 0, out + err)
        self.assertEqual(out, "done 2\n")
        self.assertEqual(err, "")
        self.assertEqual(self.hooks_path(), ".githooks")

    def test_summary_mode_shows_the_last_20_lines_of_a_failed_command_then_the_summary(self):
        code, out, err = self.run_summary(
            terminal_answers="",
            extra_env={"FAKE_UV_CHECK": "1", "FAKE_MISE_EXIT": "1", "FAKE_MISE_LINES": "30"},
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(err, "")
        expected = (
            ["failed: deps: exited with status 1 (fix: mise run deps)"]
            + [f"fake-mise-line-{n}" for n in range(11, 30)]
            + ["fake-mise-error", "done 1, missing 1, missing: deps (failed)"]
        )
        self.assertEqual(out.split("\n")[:-1], expected)

    def test_summary_mode_without_a_terminal_writes_nothing_and_names_the_missing_steps(self):
        before = self.snapshot()

        code, out, err = self.run_summary(extra_env={"FAKE_UV_CHECK": "1"})

        self.assertNotEqual(code, 0)
        self.assertEqual(
            out,
            "\n".join(
                [
                    "missing: deps: virtual environment is not in sync with uv.lock (fix: mise run deps)",
                    "missing: hooks: core.hooksPath is unset (fix: git config core.hooksPath .githooks)",
                    "missing 2, missing: deps, hooks",
                    "",
                ]
            ),
        )
        self.assertEqual(err, "")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual([c for c in self.calls() if "--check" not in c["args"]], [])

    def test_without_a_terminal_it_reports_and_writes_nothing_when_missing(self):
        before = self.snapshot()

        code, output = self.run_script(extra_env={"FAKE_UV_CHECK": "1"})

        self.assertNotEqual(code, 0)
        self.assertEqual(output.split("\n")[0], "== main: setup ==")
        self.assertIn("  missing  install dependencies: virtual environment is not in sync with uv.lock\n", output)
        self.assertIn("  missing  enable the git hooks in .githooks: core.hooksPath is unset\n", output)
        self.assertIn("No terminal on stdin: checked only, nothing was written", output)
        self.assertIn("main: missing 2, missing: deps, hooks", output)
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(self.calls())
        for call in self.calls():
            self.assertIn("--check", call["args"], "only the read-only uv check may run without a terminal")
            self.assertIn("--offline", call["args"], "the check does not use the network")

    def test_without_a_terminal_it_exits_zero_when_everything_is_ready(self):
        self.install_hook()

        code, output = self.run_script()

        self.assertEqual(code, 0)
        self.assertIn("  present  install dependencies: environment in sync with uv.lock\n", output)
        self.assertIn("main: ready 2", output)
        self.assertEqual([c for c in self.calls() if "--check" not in c["args"]], [])

    def test_a_linked_worktree_without_env_file_is_not_ready(self):
        self.install_hook()
        worktree = self.root / "feat-a"
        self.git(self.repo, "worktree", "add", "-q", "-b", "feat-a", str(worktree))

        code, output = self.run_script(cwd=worktree)

        self.assertNotEqual(code, 0)
        self.assertEqual(output.split("\n")[0], "== main: setup ==", "a linked worktree reports its main checkout's name")
        self.assertIn(".env.worktree is missing in this linked worktree", output)

    def test_in_a_terminal_low_risk_steps_run_without_asking(self):
        # Each answer would decline a question, so a step that asked would be skipped.
        code, output = self.run_script(terminal_answers="n\nn\n", extra_env={"FAKE_UV_CHECK": "1"})

        self.assertEqual(code, 0, output)
        self.assertNotIn("[Y/n]", output)
        self.assertIn("  done     install dependencies: environment in sync with uv.lock\n", output)
        self.assertIn("  done     enable the git hooks in .githooks: core.hooksPath is .githooks\n", output)
        self.assertIn("main: done 2", output)
        self.assertNotIn("fake-mise-progress", output, "a successful command's output is not shown")
        self.assertEqual(self.hooks_path(), ".githooks")

    def test_in_a_terminal_ready_steps_are_present_and_deps_does_not_run(self):
        self.install_hook()

        code, output = self.run_script(terminal_answers="n\nn\n")

        self.assertEqual(code, 0, output)
        self.assertNotIn("[Y/n]", output)
        self.assertIn("  present  install dependencies: environment in sync with uv.lock\n", output)
        self.assertIn("  present  enable the git hooks in .githooks: core.hooksPath is .githooks\n", output)
        self.assertEqual([c for c in self.calls() if c["tool"] == "mise"], [])

    def test_a_failed_step_does_not_stop_the_others_and_fails_the_run(self):
        code, output = self.run_script(
            terminal_answers="\n\n", extra_env={"FAKE_UV_CHECK": "1", "FAKE_MISE_EXIT": "1"}
        )

        self.assertNotEqual(code, 0)
        self.assertIn("  failed   install dependencies: exited with status 1\n", output)
        self.assertIn("    fake-mise-error\n", output, "the failed command's output is shown, indented")
        self.assertIn("  done     enable the git hooks in .githooks: core.hooksPath is .githooks\n", output)
        self.assertIn("main: done 1, missing 1, missing: deps (failed)", output)
        self.assertEqual(self.hooks_path(), ".githooks")

    def test_another_hooks_path_is_reported_and_replaced_only_when_confirmed(self):
        self.git(self.repo, "config", "core.hooksPath", ".husky")

        code, output = self.run_script()

        self.assertNotEqual(code, 0)
        self.assertIn("  missing  enable the git hooks in .githooks: core.hooksPath is '.husky', not .githooks\n", output)
        self.assertEqual(self.hooks_path(), ".husky")

        code, output = self.run_script(terminal_answers="n\n")

        self.assertEqual(code, 0, output)
        self.assertIn("Replace core.hooksPath '.husky' with .githooks to enable the git hooks? [Y/n]", output)
        self.assertIn("  skipped  enable the git hooks in .githooks (declined)\n", output)
        self.assertEqual(self.hooks_path(), ".husky")

        code, output = self.run_script(terminal_answers="\n")

        self.assertEqual(code, 0, output)
        self.assertEqual(self.hooks_path(), ".githooks")

    def test_child_mise_runs_with_auto_install_disabled(self):
        self.run_script(terminal_answers="y\ny\n", extra_env={"FAKE_UV_CHECK": "1"})

        mise_calls = [c for c in self.calls() if c["tool"] == "mise"]
        self.assertEqual(mise_calls[0]["args"], ["run", "deps"])
        self.assertEqual(mise_calls[0]["auto_install"], "false")


class ClassificationTest(unittest.TestCase):
    def step(self, ready, apply_ok=True, confirm="Run demo"):
        return setup_clone.Step(
            name="demo",
            title="demo step",
            done="demo done",
            check=lambda: setup_clone.Check(ready, "detail", confirm),
            apply=lambda: setup_clone.Applied(apply_ok, "" if apply_ok else "exited with status 1", ""),
        )

    def run_quietly(self, step, ask):
        with contextlib.redirect_stdout(io.StringIO()):
            return setup_clone.run_step(step, ask)

    def test_ready_step_is_done_and_never_asks(self):
        asked = []

        outcome = self.run_quietly(self.step(ready=True), lambda q: asked.append(q) or True)

        self.assertEqual(outcome.status, setup_clone.PRESENT)
        self.assertEqual(asked, [])

    def test_not_ready_without_a_terminal_is_missing(self):
        outcome = self.run_quietly(self.step(ready=False), None)

        self.assertEqual(outcome.status, setup_clone.MISSING)

    def test_low_risk_step_runs_without_asking(self):
        asked = []

        outcome = self.run_quietly(self.step(ready=False, confirm=None), lambda q: asked.append(q) or False)

        self.assertEqual(outcome.status, setup_clone.DONE)
        self.assertEqual(asked, [])

    def test_declined_step_is_skipped(self):
        outcome = self.run_quietly(self.step(ready=False), lambda q: False)

        self.assertEqual(outcome.status, setup_clone.SKIPPED)

    def test_applied_step_is_done(self):
        outcome = self.run_quietly(self.step(ready=False), lambda q: True)

        self.assertEqual(outcome.status, setup_clone.DONE)

    def test_failed_apply_is_failed(self):
        outcome = self.run_quietly(self.step(ready=False, apply_ok=False), lambda q: True)

        self.assertEqual(outcome.status, setup_clone.FAILED)

    def test_summary_exits_zero_only_without_missing_or_failed_steps(self):
        def outcome(status):
            return setup_clone.Outcome("x", "x", status, "x")

        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(setup_clone.summarize("demo", [outcome(setup_clone.DONE), outcome(setup_clone.SKIPPED)]), 0)
            self.assertEqual(setup_clone.summarize("demo", [outcome(setup_clone.DONE), outcome(setup_clone.MISSING)]), 1)
            self.assertEqual(setup_clone.summarize("demo", [outcome(setup_clone.DONE), outcome(setup_clone.FAILED)]), 1)

    def test_summary_line_is_nothing_to_do_without_any_counted_step(self):
        self.assertEqual(setup_clone.summary_line([]), "nothing to do")


if __name__ == "__main__":
    unittest.main()
