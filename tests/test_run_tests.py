"""Tests for `scripts/run_tests.py`, which `mise run test` runs.

A fake `uv` first on PATH logs each call (its arguments) and exits with a code chosen per package directory, so
the tests only observe which test runs the script starts and how it reports them.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "run_tests.py"

FAKE_UV = """#!{python}
import json, os, sys

args = sys.argv[1:]
directory = args[args.index("--directory") + 1] if "--directory" in args else "."
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps({{"directory": directory, "args": args}}) + "\\n")
sys.exit(json.loads(os.environ.get("FAKE_EXIT", "{{}}")).get(directory, 0))
"""


class RunTestsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "bin").mkdir()
        uv = root / "bin" / "uv"
        uv.write_text(FAKE_UV.format(python=sys.executable))
        uv.chmod(0o755)
        self.log = root / "calls.jsonl"
        self.env = {**os.environ, "PATH": f"{root / 'bin'}{os.pathsep}{os.environ['PATH']}", "FAKE_LOG": str(self.log)}

    def run_script(self, *args, exits=None):
        env = {**self.env, "FAKE_EXIT": json.dumps(exits or {})}
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), *args], cwd=REPO_ROOT, env=env, capture_output=True, text=True
        )
        return proc.returncode, proc.stdout + proc.stderr

    def calls(self):
        if not self.log.exists():
            return []
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        # What follows `pytest` is what the test run is given.
        return [(c["directory"], c["args"][c["args"].index("pytest") + 1 :]) for c in calls]

    def test_without_arguments_every_suite_runs_in_full(self):
        code, output = self.run_script()

        self.assertEqual(code, 0, output)
        self.assertEqual(
            self.calls(),
            [
                (".", ["tests", ".github/scripts"]),
                ("packages/modpoll", ["tests"]),
                ("packages/modsim", ["--doctest-modules"]),
                ("packages/modpoll-wot", ["--cov"]),
            ],
        )

    def test_a_package_test_file_runs_only_in_its_package(self):
        code, output = self.run_script("packages/modsim/tests/test_codec.py")

        self.assertEqual(code, 0, output)
        self.assertEqual(self.calls(), [("packages/modsim", ["tests/test_codec.py"])])

    def test_paths_are_grouped_by_package_and_options_reach_every_run(self):
        code, output = self.run_script(
            "tests/test_run_tests.py", "packages/modpoll/tests", "packages/modpoll-wot/tests/test_session.py", "-k", "tcp"
        )

        self.assertEqual(code, 0, output)
        self.assertEqual(
            self.calls(),
            [
                (".", ["tests/test_run_tests.py", "-k", "tcp"]),
                ("packages/modpoll", ["tests", "-k", "tcp"]),
                ("packages/modpoll-wot", ["tests/test_session.py", "-k", "tcp"]),
            ],
        )

    def test_a_pattern_without_paths_runs_every_suite_and_tolerates_suites_without_a_match(self):
        code, output = self.run_script("-k", "codec", exits={".": 5, "packages/modpoll": 5, "packages/modpoll-wot": 5})

        self.assertEqual(code, 0, output)
        self.assertEqual([directory for directory, _ in self.calls()], [".", "packages/modpoll", "packages/modsim", "packages/modpoll-wot"])
        self.assertEqual(self.calls()[2], ("packages/modsim", ["-k", "codec"]))

    def test_a_pattern_that_matches_nothing_anywhere_fails(self):
        everywhere = {d: 5 for d in (".", "packages/modpoll", "packages/modsim", "packages/modpoll-wot")}

        code, output = self.run_script("-k", "nothing", exits=everywhere)

        self.assertNotEqual(code, 0)
        self.assertIn("no tests", output)

    def test_a_failing_suite_fails_the_run_after_the_others_ran(self):
        code, output = self.run_script(exits={"packages/modpoll": 1})

        self.assertEqual(code, 1)
        self.assertEqual(len(self.calls()), 4)
        self.assertIn("packages/modpoll", output)


if __name__ == "__main__":
    unittest.main()
