"""Check the tracked files under the given paths: JSON, TOML and YAML parse, no CRLF line ends, no case conflicts.

Run by `mise run check` on packages/modpoll and packages/modsim, the scope the pre-commit hooks covered
(check-json, check-toml, check-yaml, mixed-line-ending, check-case-conflict). Trailing whitespace and merge
conflict markers are left to `git diff --check`, formatting to ruff. No PDF may be tracked anywhere. Files are read as they are in the working
tree. Exit code 1 lists every problem.
"""

import json
import os
import subprocess
import sys
from collections import defaultdict

import yaml

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib


def tracked(*paths: str) -> list[str]:
    output = subprocess.run(["git", "ls-files", "-z", "--", *paths], capture_output=True, check=True).stdout
    return [name for name in output.decode().split("\0") if name]


def parse_error(name: str, content: bytes) -> str | None:
    try:
        if name.endswith(".json"):
            json.loads(content)
        elif name.endswith(".toml"):
            tomllib.loads(content.decode())
        elif name.endswith((".yaml", ".yml")):
            list(yaml.safe_load_all(content))
    except (ValueError, yaml.YAMLError) as error:
        return f"{name}: does not parse: {str(error).splitlines()[0]}"
    return None


def problems(paths: list[str]) -> list[str]:
    found = []
    for name in tracked(*paths):
        try:
            with open(name, "rb") as file:
                content = file.read()
        except FileNotFoundError:
            continue  # deleted in the working tree
        if b"\0" not in content and b"\r\n" in content:
            found.append(f"{name}: CRLF line ending")
        if error := parse_error(name, content):
            found.append(error)
    # A path that differs from another tracked path only in case clashes on case-insensitive file systems.
    by_case = defaultdict(list)
    for name in tracked():
        # Manufacturer documents are not ours to redistribute, so none are kept anywhere in the repository.
        if name.lower().endswith(".pdf") and os.path.exists(name):
            found.append(f"{name}: PDF files are not tracked; link the manufacturer's official copy instead")
        by_case[name.lower()].append(name)
    inside = set(tracked(*paths))
    for names in by_case.values():
        if len(names) > 1 and inside.intersection(names):
            found.append("case conflict: " + ", ".join(sorted(names)))
    return found


def main(argv: list[str]) -> int:
    found = problems(argv)
    for problem in found:
        print(f"check_files: {problem}", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
