"""Run the repository's test suites, or only the given tests: `mise run test [PATH...] [PYTEST OPTION...]`.

Without arguments every suite runs in full: the repository tests (`tests`, `.github/scripts`) and each package's
suite in its own directory, with every marker. Paths come first: a path under `packages/<package>/` runs in that
package's directory, any other path in the repository root, and only suites with a path run. Every argument from
the first option on (for example `-k tcp`) is passed to each run; with options but no paths every suite runs with
them, and a suite that collects nothing is not a failure unless none collects anything. Each run is
`uv run --locked --no-sync [--directory DIR] pytest ...`; all of them run, and the exit code is non-zero when one
failed.
"""

import subprocess
import sys

NO_TESTS_COLLECTED = 5
# (directory, the paths it collects by default, the options only a full run adds)
SUITES = [
    (".", ["tests", ".github/scripts"], []),
    ("packages/modpoll", ["tests"], []),
    ("packages/modsim", [], ["--doctest-modules"]),
    ("packages/modpoll-wot", [], ["--cov"]),
]


def split(argv: list[str]) -> tuple[list[str], list[str]]:
    for index, arg in enumerate(argv):
        if arg.startswith("-"):
            return argv[:index], argv[index:]
    return argv, []


def suite_of(path: str) -> tuple[str, str]:
    """The suite directory a path belongs to, and the path relative to it."""
    for directory, _, _ in SUITES:
        if directory != "." and (path == directory or path.startswith(directory + "/")):
            return directory, path[len(directory) + 1 :] or "."
    return ".", path


def plan(argv: list[str]) -> list[tuple[str, list[str]]]:
    paths, options = split(argv)
    if not paths:
        # Coverage thresholds and doctests belong to the full run; a filtered run keeps only the default paths.
        return [(directory, defaults if options else defaults + full) for directory, defaults, full in SUITES]
    grouped: dict[str, list[str]] = {}
    for path in paths:
        directory, relative = suite_of(path)
        grouped.setdefault(directory, []).append(relative)
    return [(directory, grouped[directory]) for directory, _, _ in SUITES if directory in grouped]


def main(argv: list[str]) -> int:
    _, options = split(argv)
    failed, empty = [], []
    runs = plan(argv)
    for directory, args in runs:
        where = [] if directory == "." else ["--directory", directory]
        command = ["uv", "run", "--locked", "--no-sync", *where, "pytest", *args, *options]
        print(f"== test: {directory}: pytest {' '.join(args + options)}", flush=True)
        code = subprocess.run(command).returncode
        if code == NO_TESTS_COLLECTED and options:
            empty.append(directory)
        elif code != 0:
            failed.append(f"{directory} (exit {code})")
    if failed:
        print("test: failed: " + ", ".join(failed), file=sys.stderr)
        return 1
    if empty and len(empty) == len(runs):
        print("test: no tests matched in any suite", file=sys.stderr)
        return NO_TESTS_COLLECTED
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
