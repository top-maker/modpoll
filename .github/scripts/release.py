"""Release checks for the three packages of this repository (standard library only).

    release.py conditions             print each condition for the stable versions with its result

The other commands take the release tag, `<package>-v<version>` (for example `modsim-v2.0.0a14`):

    release.py version TAG [--root DIR]   the tag matches the package metadata
    release.py guard TAG                  version, commit on v2 and the release gate succeeded on that commit
    release.py pypi TAG                   PyPI has no files for the version yet, or exactly these files
    release.py download TAG --directory DIR   wait for the published wheel and verify its digest

`conditions` checks the checked-out commit (CONTRACT.md) and exits non-zero unless every condition holds; it
publishes nothing. Other scripts call `check_conditions`, which never raises because of a result.

The commands work from any directory: package paths are relative to the repository root.
"""

import argparse
from dataclasses import dataclass
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib

ROOT = Path(__file__).resolve().parents[2]
PREVIEW = r"2\.[0-9]+\.[0-9]+(?:a|b|rc)[0-9]+"
ANY = r"[0-9]+\.[0-9]+\.[0-9]+(?:(?:a|b|rc)[0-9]+)?"
REPOSITORY = "top-maker/modpoll"
# Open `bug` issues that do not describe a reading error of 2.x: [{"issue": 1, "reason": "..."}]
EXCEPTIONS = ".github/known-reading-error-exceptions.json"

FORMAT_CHANGES = "The known format changes are in: modpoll:valueOffset"
VECTORS = "The Python and the JavaScript implementation pass all shared vectors"
TRIAL_MODELS = (
    "The trial Thing Models are expressed, and each point left out names its extension"
)
CHECK_FULL = "check:full passed on the commit"
NO_READING_ERROR = "No reading error of 2.x is known (open issues labelled bug)"


# Each release workflow first runs its release gate, `<package> release gate`, which calls the check workflow:
# `mise run check:full` on the release commit. GitHub names a called workflow's check runs
# `<calling job> / <called job>`.
def gate(package, *extra):
    return frozenset({f"{package} release gate / check:full", *extra})


@dataclass(frozen=True)
class Package:
    directory: str
    versions: str
    # The check runs that must have succeeded on the release commit, by name: the release gate of the
    # package's release workflow. Check names are unique across the repository's workflows;
    # test_release.py proves each one is produced by that workflow and is needed by its publish job.
    checks: frozenset
    module: str | None = None

    def path(self, root=ROOT):
        return Path(root) / self.directory


PACKAGES = {
    "modpoll": Package("packages/modpoll", PREVIEW, gate("modpoll")),
    "modsim": Package(
        "packages/modsim",
        PREVIEW,
        # The installed-wheel acceptance on three operating systems cannot run in a local mise task.
        gate(
            "modsim",
            *(
                f"modsim release single-device / single-device ({system})"
                for system in ("ubuntu-latest", "macos-latest", "windows-latest")
            ),
        ),
        module="modsim/__init__.py",
    ),
    "modpoll-wot": Package("packages/modpoll-wot", ANY, gate("modpoll-wot")),
}


def parse_tag(tag):
    """Return the package name, its definition and the version a release tag names."""
    for name in sorted(PACKAGES, key=len, reverse=True):
        prefix = f"{name}-v"
        if tag.startswith(prefix):
            version = tag[len(prefix) :]
            if re.fullmatch(PACKAGES[name].versions, version):
                return name, PACKAGES[name], version
            raise ValueError(
                f"{tag}: {version} is not a version {name} releases from v2"
            )
    raise ValueError(
        f"{tag}: expected <package>-v<version> for one of {sorted(PACKAGES)}"
    )


def check_version(tag, root=ROOT):
    """The tag must name the version in pyproject.toml and, where there is one, the module."""
    name, package, version = parse_tag(tag)
    directory = package.path(root)
    metadata = tomllib.loads((directory / "pyproject.toml").read_text(encoding="utf-8"))
    declared = metadata.get("project", {}).get("version")
    if declared != version:
        raise ValueError(f"{tag}: {name} declares version {declared}")
    if package.module:
        text = (directory / package.module).read_text(encoding="utf-8")
        found = re.search(r'^__version__ = "([^"]+)"', text, re.M)
        if not found or found.group(1) != version:
            raise ValueError(f"{tag}: {package.module} declares another version")
    return name, package, version


def require_checks(package, runs, sha):
    """Use the newest run of each name, so a rerun can neither hide nor repair the wrong commit."""
    latest = {}
    for run in runs:
        if run["name"] not in latest or run["id"] > latest[run["name"]]["id"]:
            latest[run["name"]] = run
    missing = sorted(
        name
        for name in package.checks
        if latest.get(name, {}).get("head_sha") != sha
        or latest[name].get("conclusion") != "success"
    )
    if missing:
        raise ValueError(
            "release commit lacks successful checks: " + ", ".join(missing)
        )


def get_json(url, token=None):
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def check_runs(sha, fetch=get_json):
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    repository = os.environ.get("GITHUB_REPOSITORY", REPOSITORY)
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    runs, page = [], 1
    while True:
        data = fetch(
            f"{api}/repos/{repository}/commits/{sha}/check-runs?per_page=100&page={page}",
            token,
        )
        runs += data["check_runs"]
        if len(runs) >= data["total_count"] or not data["check_runs"]:
            return runs
        page += 1


def guard(tag):
    name, package, version = check_version(tag)
    sha = (
        os.environ.get("GITHUB_SHA")
        or subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True, cwd=ROOT
        ).strip()
    )
    subprocess.run(
        ["git", "merge-base", "--is-ancestor", sha, "origin/v2"], check=True, cwd=ROOT
    )
    require_checks(package, check_runs(sha), sha)
    print(f"Accepted {name} {version} at {sha}")


@dataclass(frozen=True)
class Condition:
    name: str
    status: str  # "holds", "fails" or "unknown"
    details: tuple = ()


# What `check_conditions` reports instead of raising when GitHub or a local file cannot be read.
UNREADABLE = (OSError, http.client.HTTPException, ValueError, KeyError, TypeError)


def run_command(command, root, run):
    return run(
        command,
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    )


def run_checks(name, commands, root, run):
    """A condition that holds when the repository's own checks succeed."""
    status, details = "holds", []
    for command in commands:
        label = " ".join(command)
        try:
            result = run_command(command, root, run)
        except OSError as exc:
            status = "unknown" if status == "holds" else status
            details.append(f"{label} could not be run: {exc}")
            continue
        if result.returncode:
            status = "fails"
            details += [f"{label} failed", *result.stdout.strip().splitlines()[-10:]]
    return Condition(name, status, tuple(details))


def check_full(root, sha, fetch, run):
    """The newest `check:full` run of each name on the commit; a release gate prefixes the name."""
    try:
        changes = run_command(
            ["git", "status", "--porcelain", "--untracked-files=no"], root, run
        )
        if changes.returncode or changes.stdout.strip():
            return Condition(
                CHECK_FULL,
                "unknown",
                ("the checkout has uncommitted changes, which no run has checked",),
            )
        latest = {}
        for item in check_runs(sha, fetch):
            name = item["name"]
            if name != "check:full" and not name.endswith(" / check:full"):
                continue
            if name not in latest or item["id"] > latest[name]["id"]:
                latest[name] = item
        results = [f"{name}: {item['conclusion']}" for name, item in latest.items()]
        conclusions = {item["conclusion"] for item in latest.values()}
    except UNREADABLE as exc:
        hint = " (is the commit pushed?)" if getattr(exc, "code", None) == 422 else ""
        return Condition(CHECK_FULL, "unknown", (f"cannot be looked up: {exc}{hint}",))
    if conclusions & {"failure", "timed_out"}:
        status = "fails"
    elif "success" in conclusions:
        status = "holds"
    else:
        status = "unknown"
        results = results or ["GitHub has no check:full run for this commit"]
    return Condition(CHECK_FULL, status, (f"commit {sha}", *sorted(results)))


def read_exceptions(root):
    """Return {issue number: reason} from the tracked list."""
    entries = json.loads((Path(root) / EXCEPTIONS).read_text(encoding="utf-8"))
    problem = f"{EXCEPTIONS}: expected a list of " + '{"issue": number, "reason": text}'
    if not isinstance(entries, list):
        raise ValueError(problem)
    reasons = {}
    for entry in entries:
        if (
            not isinstance(entry, dict)
            or set(entry) != {"issue", "reason"}
            or type(entry["issue"]) is not int
            or entry["issue"] < 1
            or entry["issue"] in reasons
            or not isinstance(entry["reason"], str)
            or not entry["reason"].strip()
        ):
            raise ValueError(f"{problem}, one per issue; got {entry}")
        reasons[entry["issue"]] = entry["reason"].strip()
    return reasons


def open_issues(fetch):
    """Every open issue; GitHub lists pull requests among them."""
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    repository = os.environ.get("GITHUB_REPOSITORY", REPOSITORY)
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    issues, page = [], 1
    while True:
        data = fetch(
            f"{api}/repos/{repository}/issues?state=open&per_page=100&page={page}",
            token,
        )
        issues += [item for item in data if "pull_request" not in item]
        if len(data) < 100:
            return issues
        page += 1


def reading_errors(root, fetch):
    try:
        reasons = read_exceptions(root)
        status, details, reminders = "holds", [], []
        for issue in sorted(open_issues(fetch), key=lambda item: item["number"]):
            number, line = issue["number"], f"#{issue['number']} {issue['title']}"
            labels = {label["name"] for label in issue["labels"]}
            if not labels:
                reminders.append(f"reminder, no label: {line}")
            elif "bug" in labels and number in reasons:
                details.append(f"{line} (excepted: {reasons[number]})")
            elif "bug" in labels:
                status = "fails"
                details.append(line)
    except UNREADABLE as exc:
        return Condition(NO_READING_ERROR, "unknown", (f"cannot be read: {exc}",))
    return Condition(NO_READING_ERROR, status, (*details, *reminders))


def check_conditions(root=ROOT, sha=None, fetch=get_json, run=subprocess.run):
    """The conditions for the stable versions (CONTRACT.md) for the commit checked out in `root`."""
    if sha is None:
        sha = run_command(["git", "rev-parse", "HEAD"], root, run).stdout.strip()

    def tests(path):
        return ["mise", "run", "test", f"packages/modpoll-wot/tests/{path}"]

    return [
        run_checks(FORMAT_CHANGES, [tests("test_value_offset.py")], root, run),
        run_checks(
            VECTORS,
            [
                ["mise", "run", "wot:test"],
                ["mise", "run", "wot:js"],
                # Looked up first, so that a missing npm is not reported as a failed check.
                ["npm", "--version"],
                ["mise", "run", "wot:js-schemas"],
            ],
            root,
            run,
        ),
        run_checks(TRIAL_MODELS, [tests("test_trial_models.py")], root, run),
        check_full(root, sha, fetch, run),
        reading_errors(root, fetch),
    ]


def format_conditions(conditions):
    lines = []
    for condition in conditions:
        lines.append(f"{condition.status.upper():7}  {condition.name}")
        lines += [f"         {detail}" for detail in condition.details]
    return "\n".join(lines)


def local_artifacts(directory):
    artifacts = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in Path(directory).iterdir()
        if path.is_file()
        and (path.name.endswith(".whl") or path.name.endswith(".tar.gz"))
    }
    if len(artifacts) != 2 or sum(name.endswith(".whl") for name in artifacts) != 1:
        raise ValueError("exactly one wheel and one sdist are required")
    return artifacts


def pypi_state(name, version, artifacts, fetch=get_json):
    """`absent` when PyPI has no such version, `identical` when it holds exactly these files."""
    try:
        data = fetch(
            f"https://pypi.org/pypi/{name}/{version}/json?cache_bust={time.time_ns()}"
        )
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return "absent"
        raise
    published = {item["filename"]: item["digests"]["sha256"] for item in data["urls"]}
    if published != artifacts:
        raise ValueError(
            f"PyPI already holds {name} {version} with other files; "
            "publish the original artifacts or a new version"
        )
    return "identical"


def wait_for(fetch, label, deadline, sleep=time.sleep, clock=time.monotonic):
    """Retry a resource PyPI may not serve yet, without masking any other failure."""
    attempts = 0
    while True:
        attempts += 1
        try:
            value = fetch()
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
            value = None
        if value is not None:
            return value
        remaining = deadline - clock()
        if remaining <= 0:
            raise TimeoutError(
                f"PyPI {label} still unavailable after {attempts} attempts"
            )
        delay = min(20, remaining)
        print(
            f"PyPI {label} not available yet; retrying in {delay:.0f}s",
            file=sys.stderr,
            flush=True,
        )
        sleep(delay)


def download_wheel(name, version, directory, fetch=get_json, read=None):
    """Wait up to ten minutes for the published wheel and verify its digest."""
    deadline = time.monotonic() + 600

    def find_wheel():
        data = fetch(
            f"https://pypi.org/pypi/{name}/{version}/json?cache_bust={time.time_ns()}"
        )
        wheels = [item for item in data["urls"] if item["filename"].endswith(".whl")]
        if len(wheels) > 1:
            raise ValueError("expected exactly one published wheel")
        return wheels[0] if wheels else None

    item = wait_for(find_wheel, "wheel metadata", deadline)

    def fetch_wheel():
        separator = "&" if "?" in item["url"] else "?"
        with urllib.request.urlopen(
            f"{item['url']}{separator}cache_bust={time.time_ns()}", timeout=60
        ) as response:
            return response.read()

    content = wait_for(read or fetch_wheel, "wheel file", deadline)
    if hashlib.sha256(content).hexdigest() != item["digests"]["sha256"]:
        raise ValueError("downloaded wheel does not match PyPI's SHA-256")
    destination = Path(directory) / item["filename"]
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(content)
    return destination


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "command", choices=("conditions", "version", "guard", "pypi", "download")
    )
    parser.add_argument("tag", nargs="?")
    parser.add_argument(
        "--root", type=Path, default=ROOT, help="checkout to read (version)"
    )
    parser.add_argument(
        "--directory", type=Path, help="where to save the wheel (download)"
    )
    args = parser.parse_args(argv)
    if args.command == "conditions":
        conditions = check_conditions()
        print(format_conditions(conditions))
        return int(any(item.status != "holds" for item in conditions))
    if not args.tag:
        parser.error(f"{args.command} requires a release tag")
    if args.command == "version":
        name, _, version = check_version(args.tag, args.root)
        print(f"{name} {version}")
    elif args.command == "guard":
        guard(args.tag)
    elif args.command == "pypi":
        name, package, version = check_version(args.tag)
        state = pypi_state(name, version, local_artifacts(package.path() / "dist"))
        if "GITHUB_OUTPUT" in os.environ:
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                output.write(f"state={state}\n")
        print(f"PyPI {name} {version}: {state}")
    else:
        if not args.directory:
            parser.error("download requires --directory")
        name, _, version = parse_tag(args.tag)
        print(download_wheel(name, version, args.directory))


if __name__ == "__main__":
    sys.exit(main())
