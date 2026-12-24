"""Release checks for the three packages of this repository (standard library only).

    release.py conditions             print each condition for the stable versions with its result

The other commands take the release tag, `<package>-v<version>` (for example `modsim-v2.0.0a14`):

    release.py plan TAG [--releases FILE] print as JSON everything the release publishes
    release.py version TAG [--root DIR]   the tag matches the package metadata
    release.py branch TAG                 the tagged commit is on the release branch
    release.py accept TAG                 a stable release fulfils its conditions; a preview has none
    release.py guard TAG                  version, branch and the release gate succeeded on that commit
    release.py pypi TAG                   which of the built files PyPI does not hold yet
    release.py download TAG --directory DIR   wait for the published wheel and verify its digest

`conditions` checks the checked-out commit (CONTRACT.md) and exits non-zero unless every condition holds; it
publishes nothing. Other scripts call `check_conditions`, which never raises because of a result.

`plan_release` takes every decision of a release from the tag and the existing GitHub releases; publish.py and the
workflows only carry the plan out. `--releases` reads the list from a file with the JSON of GitHub's releases API.

The commands work from any directory: package paths are relative to the repository root.
"""

import argparse
from dataclasses import asdict, dataclass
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
SUFFIX = r"(?:(?:a|b|rc)[0-9]+)?"
TWO = r"2\.[0-9]+\.[0-9]+" + SUFFIX
ANY = r"[0-9]+\.[0-9]+\.[0-9]+" + SUFFIX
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
# `mise run check:full` on the release commit. Then `<package> release conditions` runs `release.py accept`.
# GitHub names a called workflow's check runs `<calling job> / <called job>`.
def gate(package, *extra):
    return frozenset(
        {
            f"{package} release gate / check:full",
            f"{package} release conditions / conditions",
            *extra,
        }
    )


@dataclass(frozen=True)
class Package:
    directory: str
    versions: str
    # The check runs that must have succeeded on the release commit, by name: the release gate of the
    # package's release workflow. Check names are unique across the repository's workflows;
    # test_release.py proves each one is produced by that workflow and is needed by its publish job.
    checks: frozenset
    title: str
    preview_title: str
    module: str | None = None
    image: bool = False
    # The output of a container without arguments, checked before the image is published.
    image_prints: str | None = None
    vocabulary: bool = False

    def path(self, root=ROOT):
        return Path(root) / self.directory


PACKAGES = {
    "modpoll": Package(
        "packages/modpoll",
        TWO,
        gate("modpoll"),
        title="Modpoll {version}",
        preview_title="Modpoll {version} — WoT configuration preview",
        image=True,
        image_prints="v{version}",
    ),
    "modsim": Package(
        "packages/modsim",
        TWO,
        # The installed-wheel acceptance on three operating systems cannot run in a local mise task.
        gate(
            "modsim",
            *(
                f"modsim release single-device / single-device ({system})"
                for system in ("ubuntu-latest", "macos-latest", "windows-latest")
            ),
        ),
        title="Modsim {version}",
        preview_title="Modsim {version}",
        module="modsim/__init__.py",
        image=True,
    ),
    "modpoll-wot": Package(
        "packages/modpoll-wot",
        ANY,
        gate("modpoll-wot"),
        title="modpoll-wot {version}",
        preview_title="modpoll-wot {version}",
        vocabulary=True,
    ),
}
WOT_PREVIEW_NOTES = "See packages/modpoll-wot/CONTRACT.md and profile.md at this tag."


def parse_tag(tag):
    """Return the package name, its definition and the version a release tag names."""
    for name in sorted(PACKAGES, key=len, reverse=True):
        prefix = f"{name}-v"
        if tag.startswith(prefix):
            version = tag[len(prefix) :]
            if re.fullmatch(PACKAGES[name].versions, version):
                return name, PACKAGES[name], version
            raise ValueError(
                f"{tag}: {version} is not a version {name} releases from this branch"
            )
    raise ValueError(
        f"{tag}: expected <package>-v<version> for one of {sorted(PACKAGES)}"
    )


def release_branch(root=ROOT):
    """The branch the three packages are released from: `[tool.release]` in the root pyproject.toml."""
    text = (Path(root) / "pyproject.toml").read_text(encoding="utf-8")
    return tomllib.loads(text)["tool"]["release"]["branch"]


def is_stable(version):
    return re.fullmatch(r"[0-9.]+", version) is not None


def version_key(version):
    """Order versions; a preview comes before its stable version."""
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:(a|b|rc)(\d+))?", version)
    major, minor, patch, phase, number = match.groups()
    return int(major), int(minor), int(patch), phase or "stable", int(number or 0)


@dataclass(frozen=True)
class Plan:
    """Everything one release publishes."""

    tag: str
    package: str
    version: str
    stable: bool
    files: tuple  # on PyPI and as assets of the GitHub release
    title: str
    notes_file: str | None  # from the repository root
    notes: str | None  # the text, when there is no file
    prerelease: bool
    latest: bool  # GitHub "Latest"
    image_tags: tuple  # the exact version first
    docs_paths: tuple  # below the documentation site
    first_stable: bool
    # The last preview, which the first stable version may differ from only as `changes_since` allows.
    last_preview: str | None


def published_versions(package, releases):
    """The published versions of a package with their releases, as two dicts: stable versions and previews."""
    stable, previews = {}, {}
    for item in releases:
        match = re.fullmatch(f"{package}-v({ANY})", item["tag_name"])
        if not match or item.get("draft"):
            continue
        version = match[1]
        if not is_stable(version):
            previews[version] = item
        elif not item.get("prerelease"):
            stable[version] = item
    return stable, previews


def plan_release(tag, releases):
    """Decide what the release of a tag publishes.

    `releases` holds GitHub's releases: `tag_name`, `draft`, `prerelease` and `created_at`, the date of the tagged
    commit. It may contain the release itself, so a repeated run gets the same plan unless a newer version was
    released in between.
    """
    name, package, version = parse_tag(tag)
    stable = is_stable(version)
    published, previews = published_versions(name, releases)
    key = version_key(version)
    others = [version_key(other) for other in published]

    def highest(digits):
        return stable and all(
            other <= key for other in others if other[:digits] == key[:digits]
        )

    image_tags = [version] if package.image else []
    if package.image:
        major, minor = key[:2]
        for alias, digits in ((f"{major}.{minor}", 2), (f"{major}", 1), ("latest", 0)):
            if highest(digits):
                image_tags.append(alias)

    # The site describes all three packages, so a release of any of them from a later commit is newer too. For a stable
    # version only stable releases count.
    dates = {item["tag_name"]: item.get("created_at") or "" for item in releases}
    outdated = dates.get(tag) and any(
        dates[item["tag_name"]] > dates[tag]
        for other in PACKAGES
        for group in published_versions(other, releases)[: 1 if stable else 2]
        for item in group.values()
    )
    docs_paths = []
    if not outdated:
        if not stable:
            docs_paths = ["/v2/"]
        elif highest(0):
            docs_paths = ["/", "/v2/"]
    if docs_paths and package.vocabulary:
        docs_paths.append("/vocab/wot-modbus/")

    first_stable = stable and not any(other < key for other in others)
    last_preview = None
    if first_stable:
        earlier = [item for item in previews if version_key(item) < key]
        if earlier:
            last_preview = f"{name}-v{max(earlier, key=version_key)}"

    notes_file = f"{package.directory}/docs/stable-notes.md"
    if not stable:
        notes_file = f"{package.directory}/docs/preview-notes.md"
    text_only = not stable and name == "modpoll-wot"
    file_name = f"{name.replace('-', '_')}-{version}"
    return Plan(
        tag=tag,
        package=name,
        version=version,
        stable=stable,
        files=(f"{file_name}-py3-none-any.whl", f"{file_name}.tar.gz"),
        title=(package.title if stable else package.preview_title).format(
            version=version
        ),
        notes_file=None if text_only else notes_file,
        notes=WOT_PREVIEW_NOTES if text_only else None,
        prerelease=not stable,
        latest=name == "modpoll" and highest(0),
        image_tags=tuple(image_tags),
        docs_paths=tuple(docs_paths),
        first_stable=first_stable,
        last_preview=last_preview,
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


def fetch_releases(fetch=get_json):
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    repository = os.environ.get("GITHUB_REPOSITORY", REPOSITORY)
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    releases, page = [], 1
    while True:
        data = fetch(
            f"{api}/repos/{repository}/releases?per_page=100&page={page}", token
        )
        releases += data
        if len(data) < 100:
            return releases
        page += 1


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


def check_branch(revision):
    branch = release_branch()
    result = subprocess.run(
        ["git", "merge-base", "--is-ancestor", revision, f"origin/{branch}"], cwd=ROOT
    )
    if result.returncode:
        raise ValueError(f"{revision} is not on {branch}")


def guard(tag):
    name, package, version = check_version(tag)
    sha = (
        os.environ.get("GITHUB_SHA")
        or subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True, cwd=ROOT
        ).strip()
    )
    check_branch(sha)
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


# What may differ between the last preview and the first stable version, besides the version numbers and the pins
# between the packages: documents, the lock file and the list of excepted issues.
DOCUMENT = re.compile(
    r".*\.(?:md|rst)|site/.*|packages/modpoll-wot/vocab/.*\.html|uv\.lock"
    + "|"
    + re.escape(EXCEPTIONS)
)
VERSIONED = {
    f"{package.directory}/{file}"
    for package in PACKAGES.values()
    for file in ("pyproject.toml", package.module)
    if file
}


def without_versions(text):
    text = re.sub(rf'(?m)^((?:__)?version(?:__)? = )"{ANY}"', r'\1"*"', text)
    return re.sub(rf'"(modpoll|modsim|modpoll-wot)=={ANY}"', r'"\1==*"', text)


def changes_since(preview, root=ROOT, run=subprocess.run):
    """Files that keep the checked-out commit from being the stable version of this preview tag."""

    def git(*arguments):
        result = run_command(["git", *arguments], root, run)
        if result.returncode:
            raise ValueError(f"git {arguments[0]}: {result.stdout.strip()}")
        return result.stdout

    refused = []
    output = git(
        "diff", "--name-status", "--no-renames", "-z", f"refs/tags/{preview}", "HEAD"
    )
    fields = output.split("\0")
    for status, path in zip(fields[::2], fields[1::2]):
        if DOCUMENT.fullmatch(path):
            continue
        if status == "M" and path in VERSIONED:
            before = git("show", f"refs/tags/{preview}:{path}")
            if without_versions(before) == without_versions(
                git("show", f"HEAD:{path}")
            ):
                continue
        refused.append(path)
    return refused


def tree_problems(plan, root=ROOT):
    """What the checked-out files still lack for this stable release."""
    root, problems = Path(root), []
    metadata = {
        name: tomllib.loads(
            (package.path(root) / "pyproject.toml").read_text(encoding="utf-8")
        )["project"]
        for name, package in PACKAGES.items()
    }
    # The documentation root describes all three packages with their versions.
    for name, project in metadata.items():
        if not is_stable(project["version"]):
            problems.append(f"{name} is still a preview: {project['version']}")
    version = wot_version(plan.package, root)
    if version and not is_stable(version):
        problems.append(f"{plan.package} needs a preview: modpoll-wot {version}")
    notes = root / plan.notes_file
    heading = f"# {plan.title}"
    if (
        not notes.is_file()
        or notes.read_text(encoding="utf-8").split("\n")[0] != heading
    ):
        problems.append(f"{plan.notes_file} must start with: {heading}")
    readme = f"{PACKAGES[plan.package].directory}/README.md"
    text = (root / readme).read_text(encoding="utf-8")
    if re.search(r"--prerelease|--pre\b|2\.x preview", text):
        problems.append(f"{readme} still describes a preview")
    return problems


def wot_version(name, root=ROOT):
    """The exact modpoll-wot version a package needs, or None for modpoll-wot itself."""
    if name == "modpoll-wot":
        return None
    path = PACKAGES[name].path(root) / "pyproject.toml"
    project = tomllib.loads(path.read_text(encoding="utf-8"))["project"]
    for requirement in project["dependencies"]:
        match = re.fullmatch(rf"modpoll-wot==({ANY})", requirement)
        if match:
            return match[1]
    raise ValueError(f"{name} does not pin an exact modpoll-wot version")


def stable_problems(plan, root=ROOT, fetch=get_json, run=subprocess.run):
    """Why this stable release is refused, apart from the conditions; an empty list accepts it."""
    problems = tree_problems(plan, root)
    version = wot_version(plan.package, root)
    if (
        version
        and is_stable(version)
        and not published_files("modpoll-wot", version, fetch)
    ):
        problems.append(f"modpoll-wot {version} is not on PyPI")
    if plan.last_preview:
        problems += [
            f"changed since {plan.last_preview}: {path}"
            for path in changes_since(plan.last_preview, root, run)
        ]
    elif plan.first_stable:
        problems.append(
            f"no preview is published to compare {plan.package} {plan.version} with"
        )
    return problems


def accept(plan, root=ROOT, conditions=check_conditions, problems=stable_problems):
    """Refuse a stable release that does not fulfil its conditions. A preview has none."""
    if not plan.stable:
        print(f"{plan.tag} is a preview: no conditions")
        return
    results = conditions(root)
    print(format_conditions(results), flush=True)
    refused = [item.name for item in results if item.status != "holds"]
    refused += problems(plan, root)
    if refused:
        raise ValueError(f"{plan.tag} is refused:\n  " + "\n  ".join(refused))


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


def published_files(name, version, fetch=get_json):
    """The files PyPI holds for a version, with their digests."""
    try:
        data = fetch(
            f"https://pypi.org/pypi/{name}/{version}/json?cache_bust={time.time_ns()}"
        )
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return {}
        raise
    return {item["filename"]: item["digests"]["sha256"] for item in data["urls"]}


def missing_files(name, version, artifacts, fetch=get_json):
    """The files PyPI does not hold yet, so a repeated run uploads only those."""
    published = published_files(name, version, fetch)
    if not published.items() <= artifacts.items():
        raise ValueError(
            f"PyPI already holds {name} {version} with other files; "
            "publish the original artifacts or a new version"
        )
    return sorted(artifacts.keys() - published.keys())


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


def write_output(name, value):
    if "GITHUB_OUTPUT" in os.environ:
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write(f"{name}={value}\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "command",
        choices=(
            "conditions",
            "plan",
            "version",
            "branch",
            "accept",
            "guard",
            "pypi",
            "download",
        ),
    )
    parser.add_argument("tag", nargs="?")
    parser.add_argument(
        "--root", type=Path, default=ROOT, help="checkout to read (version)"
    )
    parser.add_argument(
        "--releases", type=Path, help="JSON file with the existing releases (plan)"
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
    if args.command == "plan":
        releases = (
            json.loads(args.releases.read_text(encoding="utf-8"))
            if args.releases
            else fetch_releases()
        )
        plan = asdict(plan_release(args.tag, releases))
        write_output("plan", json.dumps(plan))
        print(json.dumps(plan, indent=2, ensure_ascii=False))
    elif args.command == "version":
        name, _, version = check_version(args.tag, args.root)
        print(f"{name} {version}")
    elif args.command == "branch":
        parse_tag(args.tag)
        check_branch(f"refs/tags/{args.tag}^{{commit}}")
    elif args.command == "accept":
        check_version(args.tag)
        accept(plan_release(args.tag, fetch_releases()))
    elif args.command == "guard":
        guard(args.tag)
    elif args.command == "pypi":
        name, package, version = check_version(args.tag)
        directory = package.path() / "dist"
        missing = missing_files(name, version, local_artifacts(directory))
        write_output("files", " ".join(str(directory / file) for file in missing))
        print(f"PyPI {name} {version} lacks: {', '.join(missing) or 'nothing'}")
    else:
        if not args.directory:
            parser.error("download requires --directory")
        name, _, version = parse_tag(args.tag)
        print(download_wheel(name, version, args.directory))


if __name__ == "__main__":
    sys.exit(main())
