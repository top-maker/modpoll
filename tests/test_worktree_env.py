"""Tests for `scripts/worktree_env.py`, which `mise run deps` runs.

Each test drives the script in a throwaway repository, once in its main
checkout and once in linked worktrees.
"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "worktree_env.py"
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import worktree_env  # noqa: E402


def cksum(name):
    out = subprocess.run(["cksum"], input=name.encode(), capture_output=True, check=True).stdout
    return int(out.split()[0])


class WorktreeEnvTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.env = {
            **os.environ,
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
            "GIT_AUTHOR_NAME": "test",
            "GIT_AUTHOR_EMAIL": "test@example.test",
            "GIT_COMMITTER_NAME": "test",
            "GIT_COMMITTER_EMAIL": "test@example.test",
        }
        self.main = self.root / "main"
        self.git(self.root, "init", "-q", str(self.main))
        self.git(self.main, "commit", "-q", "--allow-empty", "-m", "init")

    def git(self, cwd, *args):
        subprocess.run(["git", *args], cwd=cwd, env=self.env, check=True)

    def worktree(self, name):
        path = self.root / name
        self.git(self.main, "worktree", "add", "-q", "-b", name, str(path))
        return path

    def run_script(self, cwd):
        subprocess.run([sys.executable, str(SCRIPT)], cwd=cwd, env=self.env, check=True)
        file = cwd / worktree_env.ENV_FILE
        if not file.exists():
            return None
        return dict(line.split("=", 1) for line in file.read_text().splitlines() if "=" in line)

    def test_main_checkout_keeps_the_defaults_and_gets_no_file(self):
        self.assertIsNone(self.run_script(self.main))

    def test_linked_worktree_gets_project_names_and_ports_from_its_directory(self):
        path = self.worktree("feat-a")

        values = self.run_script(path)

        step = 10 * (1 + cksum("feat-a") % 99)
        self.assertEqual(values["MODPOLL_PROJECT"], "modpoll-feat-a")
        self.assertEqual(values["MODSIM_LAB_PROJECT"], "modsim-lab-feat-a")
        self.assertEqual(values["MODPOLL_MODSIM_PORT"], str(5020 + step))
        self.assertEqual(values["MODPOLL_MQTT_PORT"], str(18883 + step))
        self.assertEqual(values["MODSIM_LAB_PORT"], str(5020 + step))

    def test_port_step_is_the_offset_of_every_derived_port(self):
        step = worktree_env.port_step("feat-a")

        self.assertEqual(step, 10 * (1 + cksum("feat-a") % 99))
        self.assertEqual(worktree_env.derive("feat-a")["MODPOLL_MQTT_PORT"], str(18883 + step))

    def test_different_worktrees_get_different_project_names(self):
        a, b = self.worktree("feat-a"), self.worktree("feat-b")

        self.assertNotEqual(self.run_script(a)["MODPOLL_PROJECT"], self.run_script(b)["MODPOLL_PROJECT"])

    def test_project_name_is_valid_for_compose(self):
        path = self.worktree("Feat.A")

        self.assertEqual(self.run_script(path)["MODPOLL_PROJECT"], "modpoll-feat-a")

    def test_an_existing_file_keeps_its_manual_overrides(self):
        path = self.worktree("feat-a")
        (path / worktree_env.ENV_FILE).write_text("MODSIM_LAB_PORT=9999\n")

        self.assertEqual(self.run_script(path), {"MODSIM_LAB_PORT": "9999"})

    def test_the_env_file_is_ignored_by_git(self):
        ignored = (REPO_ROOT / ".gitignore").read_text().split()

        self.assertIn(worktree_env.ENV_FILE, ignored)

    def test_non_git_directory_exits_nonzero_with_git_error(self):
        non_git = self.root / "non-git"
        non_git.mkdir()
        env = {**self.env, "LC_ALL": "C", "GIT_CEILING_DIRECTORIES": str(self.root)}

        result = subprocess.run(
            [sys.executable, str(SCRIPT)],
            cwd=non_git,
            env=env,
            capture_output=True,
            text=True,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("worktree_env:", result.stderr)
        self.assertIn("not a git repository", result.stderr)


if __name__ == "__main__":
    unittest.main()
