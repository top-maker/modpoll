"""Tests for `scripts/check_commit_messages.py`, which `mise run check:full` runs.

Each test runs the script in a throwaway repository with a `main` branch and a feature branch on top.
"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_commit_messages.py"


class CheckCommitMessagesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve()
        self.env = {
            **os.environ,
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
            "GIT_AUTHOR_NAME": "test",
            "GIT_AUTHOR_EMAIL": "test@example.test",
            "GIT_COMMITTER_NAME": "test",
            "GIT_COMMITTER_EMAIL": "test@example.test",
        }
        self.env.pop("MODPOLL_COMMIT_FORMAT_SINCE", None)
        self.git("init", "-q", "-b", "main")
        self.commit("initial import without a type")
        self.git("checkout", "-q", "-b", "v2")

    def git(self, *args):
        return subprocess.run(
            ["git", *args], cwd=self.repo, env=self.env, check=True, capture_output=True, text=True
        ).stdout.strip()

    def commit(self, subject):
        self.git("commit", "-q", "--allow-empty", "-m", subject)
        return self.git("rev-parse", "HEAD")

    def run_script(self, *args, since=None):
        env = dict(self.env)
        if since is not None:
            env["MODPOLL_COMMIT_FORMAT_SINCE"] = since
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), *args], cwd=self.repo, env=env, capture_output=True, text=True
        )
        return proc.returncode, proc.stdout + proc.stderr

    def test_conventional_subjects_after_the_base_pass(self):
        self.commit("feat(modsim): add a register")
        self.commit("fix!: drop the old flag")

        code, output = self.run_script()

        self.assertEqual(code, 0, output)

    def test_each_non_conventional_subject_is_listed_and_fails(self):
        self.commit("feat: fine")
        bad = self.commit("update README")

        code, output = self.run_script()

        self.assertEqual(code, 1)
        self.assertIn(f"not a Conventional Commits header: {bad[:7]}", output)
        self.assertIn("update README", output)
        self.assertNotIn("feat: fine", output)

    def test_merge_commits_are_not_checked(self):
        self.git("checkout", "-q", "-b", "side")
        self.commit("docs: side change")
        self.git("checkout", "-q", "v2")
        self.commit("test: main line")
        self.git("merge", "-q", "--no-ff", "-m", "Merge branch 'side'", "side")

        code, output = self.run_script()

        self.assertEqual(code, 0, output)

    def test_the_base_argument_replaces_the_default(self):
        base = self.commit("chore: base of the pull request")
        self.git("branch", "-f", "target", base)
        self.commit("ci: after the target")

        self.assertEqual(self.run_script("target")[0], 0)
        self.git("branch", "-D", "main")
        self.assertEqual(self.run_script("target")[0], 0)

    def test_a_missing_base_is_an_error(self):
        code, output = self.run_script("no-such-branch")

        self.assertEqual(code, 2)
        self.assertIn("base no-such-branch not found", output)

    def test_commits_up_to_the_starting_commit_are_not_checked(self):
        self.commit("pushed long ago")
        since = self.commit("feat: the starting commit")
        self.commit("refactor: after the starting commit")

        self.assertEqual(self.run_script(since=since)[0], 0)
        self.commit("not conventional after the start")
        code, output = self.run_script(since=since)
        self.assertEqual(code, 1)
        self.assertIn("not conventional after the start", output)
        self.assertNotIn("pushed long ago", output)

    def test_an_unresolvable_starting_commit_is_an_error(self):
        code, output = self.run_script(since="0123456789abcdef0123456789abcdef01234567")

        self.assertEqual(code, 2)
        self.assertIn("MODPOLL_COMMIT_FORMAT_SINCE", output)


if __name__ == "__main__":
    unittest.main()
