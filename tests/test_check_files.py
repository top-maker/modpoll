"""Tests for `scripts/check_files.py`, which `mise run check` runs on the tracked files of modpoll and modsim.

Each test runs the script in a throwaway repository with a few tracked files.
"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_files.py"


class CheckFilesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve()
        self.env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
        subprocess.run(["git", "init", "-q"], cwd=self.repo, env=self.env, check=True)
        self.track("pkg/good.json", b'{"a": 1}\n')
        self.track("pkg/good.toml", b'a = 1\n')
        self.track("pkg/good.yaml", b"a: 1\n---\nb: 2\n")
        self.track("pkg/code.py", b"print('ok')\n")
        self.track("other/ignored.json", b"{not json\n")

    def track(self, name, content):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        subprocess.run(["git", "add", "--", name], cwd=self.repo, env=self.env, check=True)

    def run_script(self, *paths):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), *paths], cwd=self.repo, env=self.env, capture_output=True, text=True
        )
        return proc.returncode, proc.stdout + proc.stderr

    def test_valid_files_in_the_given_paths_pass(self):
        code, output = self.run_script("pkg")

        self.assertEqual(code, 0, output)

    def test_invalid_json_toml_and_yaml_are_each_reported(self):
        self.track("pkg/bad.json", b'{"a": }\n')
        self.track("pkg/bad.toml", b"a = \n")
        self.track("pkg/bad.yml", b"a: [1\n")

        code, output = self.run_script("pkg")

        self.assertEqual(code, 1)
        for name in ("pkg/bad.json", "pkg/bad.toml", "pkg/bad.yml"):
            self.assertIn(name, output)
        self.assertNotIn("other/ignored.json", output, "only the given paths are checked")

    def test_crlf_line_endings_are_reported(self):
        self.track("pkg/windows.txt", b"one\r\ntwo\n")

        code, output = self.run_script("pkg")

        self.assertEqual(code, 1)
        self.assertIn("pkg/windows.txt: CRLF line ending", output)

    def test_binary_files_are_not_checked_for_line_endings(self):
        self.track("pkg/image.png", b"\x89PNG\r\n\x1a\n\x00\x00")

        code, output = self.run_script("pkg")

        self.assertEqual(code, 0, output)

    def test_paths_differing_only_in_case_are_reported(self):
        self.track("pkg/Readme.md", b"a\n")
        self.track("pkg/README.md", b"b\n")

        code, output = self.run_script("pkg")

        self.assertEqual(code, 1)
        self.assertIn("case conflict", output)
        self.assertIn("pkg/README.md", output)

    def test_tracked_pdfs_are_reported_anywhere_in_the_repository(self):
        self.track("pkg/manual.pdf", b"%PDF-1.4\n")
        self.track("other/Manual.PDF", b"%PDF-1.4\n")

        code, output = self.run_script("pkg")

        self.assertEqual(code, 1)
        self.assertIn("pkg/manual.pdf: PDF", output)
        self.assertIn("other/Manual.PDF: PDF", output)

    def test_a_changed_working_tree_file_is_checked_as_it_is_now(self):
        (self.repo / "pkg/good.json").write_text("{broken\n")

        code, output = self.run_script("pkg")

        self.assertEqual(code, 1)
        self.assertIn("pkg/good.json", output)


if __name__ == "__main__":
    unittest.main()
