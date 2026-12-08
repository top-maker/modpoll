#!/usr/bin/env python3
"""Check that every commit subject of <base>..HEAD is a Conventional Commits header.

Run by `mise run check:full`. Changes reach main with "Rebase and merge", so each commit lands on main as it
is; merge commits are not carried over and are not checked. The base is the first argument (the pull request
target), else origin/main, else main. When MODPOLL_COMMIT_FORMAT_SINCE names a starting commit, that commit
and its ancestors are excluded: history pushed before the check existed is left as it is instead of being
rewritten. Standard library only.

Exit codes: 0 all subjects conform, 1 some do not (each is listed), 2 the base or the starting commit cannot
be resolved.
"""

import os
import re
import subprocess
import sys

TYPES = "feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert"
HEADER = re.compile(rf"^(?:{TYPES})(?:\([^()\s]+\))?!?: \S")
DEFAULT_BASES = ("origin/main", "main")
SINCE_VARIABLE = "MODPOLL_COMMIT_FORMAT_SINCE"


def resolves(ref: str) -> bool:
    command = ["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"]
    return subprocess.run(command, capture_output=True).returncode == 0


def main(argv: list[str]) -> int:
    candidates = argv[:1] or list(DEFAULT_BASES)
    base = next((ref for ref in candidates if resolves(ref)), None)
    if base is None:
        print(
            f"commit format: base {' or '.join(candidates)} not found; fetch it or pass the pull request target",
            file=sys.stderr,
        )
        return 2
    revisions = [f"{base}..HEAD"]
    since = os.environ.get(SINCE_VARIABLE, "").strip()
    if since:
        if not resolves(since):
            print(
                f"commit format: starting commit {SINCE_VARIABLE}={since} not found; fetch it or correct the setting",
                file=sys.stderr,
            )
            return 2
        revisions.append(f"^{since}")
    log = subprocess.run(
        ["git", "log", "--no-merges", "--format=%h %s", *revisions],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    bad = [line for line in log.splitlines() if not HEADER.match(line.partition(" ")[2])]
    for line in bad:
        print(f"commit format: not a Conventional Commits header: {line}", file=sys.stderr)
    if bad:
        after = f" (checked after {since[:12]})" if since else ""
        print(f"commit format: {len(bad)} commit(s) of {base}..HEAD need rewording{after}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
