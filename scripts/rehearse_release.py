"""Rehearse a release of the three packages without publishing anything (docs/release-process.md).

The work happens in temporary copies of the checkout. What a release publishes is decided by
.github/scripts/release.py and .github/scripts/publish.py, as in a real release.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".github/scripts"))
import publish  # noqa: E402
import release  # noqa: E402

ORDER = ("modpoll-wot", "modpoll", "modsim")  # the order the tags are pushed in
DEFAULT = ("1.0.0", "2.0.0", "2.0.0")
PAGES = "refs/remotes/origin/gh-pages"
HEAVY_AT_ONCE = 3
# Variables that hold a credential, or lead to one, that could publish.
CREDENTIALS = re.compile(
    r"(?:GH|GITHUB)_(?:.*_)?TOKEN|UV_PUBLISH_.*|TWINE_.*|.*PYPI.*|FLIT_.*|HATCH_INDEX_.*|ACTIONS_ID_TOKEN_.*"
    r"|ACTIONS_RUNTIME_TOKEN|DOCKER_AUTH_CONFIG|NPM_TOKEN|NODE_AUTH_TOKEN|SSH_AUTH_SOCK"
)
# Settings of the caller that would change what is installed or built.
OVERRIDES = re.compile(
    r"GIT_.*|VIRTUAL_ENV|UV_PROJECT.*|UV_OVERRIDE|UV_FROZEN|UV_LOCKED|UV_PRERELEASE"
    r"|BUILDX_BUILDER|DOCKER_CONTEXT|DOCKER_DEFAULT_PLATFORM|XDG_CONFIG_HOME|NETRC"
)


def safe_environment(environment, work, keep):
    """The environment without publishing credentials, with empty configuration directories below `work`."""
    result = {
        name: value
        for name, value in environment.items()
        if not CREDENTIALS.fullmatch(name) and not OVERRIDES.fullmatch(name)
    }
    for name, folder in (
        ("HOME", "home"),  # ~/.pypirc, ~/.netrc, ~/.config/gh, ~/.ssh
        ("DOCKER_CONFIG", "docker"),
        ("GH_CONFIG_DIR", "gh"),
    ):
        (work / folder).mkdir()
        result[name] = str(work / folder)
    return {**result, **keep}


def run(*command, cwd=None, env=None):
    """Run a command and return its output; show the output when it fails."""
    result = subprocess.run(
        [str(part) for part in command],
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    )
    if result.returncode:
        line = " ".join(str(part) for part in command)
        tail = "\n".join(result.stdout.strip().splitlines()[-30:])
        raise RuntimeError(f"{line} failed:\n{tail}")
    return result.stdout


def copy_checkout(source, target):
    """Copy the files git does not ignore, as they are in the working tree."""
    listed = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=source,
        text=True,
    )
    for name in filter(None, listed.split("\0")):
        path = Path(source) / name
        if path.is_file():
            (Path(target) / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, Path(target) / name)


def plan_set(versions, releases, created_at):
    """The plan of each package in publish order, where the earlier ones of the set are published."""
    releases, plans = list(releases), []
    for name, version in zip(ORDER, versions):
        tag = f"{name}-v{version}"
        item = {
            "tag_name": tag,
            "draft": False,
            "prerelease": not release.is_stable(version),
            "created_at": created_at,
        }
        releases = [other for other in releases if other["tag_name"] != tag] + [item]
        plans.append(release.plan_release(tag, releases))
    return plans


def edit(path, pattern, replacement, count=0):
    text = path.read_text(encoding="utf-8")
    path.write_text(
        re.sub(pattern, replacement, text, count=count, flags=re.M), encoding="utf-8"
    )


def set_versions(root, versions, wot_pin=None):
    """Make the files of a copy those of a release of these versions; `wot_pin` overrides the pins."""
    plans = plan_set(versions, [], "")
    for plan in plans:
        package = release.PACKAGES[plan.package]
        directory = package.path(root)
        edit(
            directory / "pyproject.toml",
            r'^version = "[^"]+"',
            f'version = "{plan.version}"',
            count=1,
        )
        edit(
            directory / "pyproject.toml",
            r'"modpoll-wot==[^"]+"',
            f'"modpoll-wot=={wot_pin or versions[0]}"',
        )
        if package.module:
            edit(
                directory / package.module,
                r'^__version__ = "[^"]+"',
                f'__version__ = "{plan.version}"',
            )
        readme = directory / "README.md"
        for name, version in zip(ORDER, versions):
            edit(readme, rf"\b{name}==[0-9][0-9a-z.]*[0-9a-z]", f"{name}=={version}")
        if plan.stable:
            edit(readme, r"(?:--prerelease[ =]allow|--pre\b) ?", "")
            edit(readme, r"2\.x preview", "2.x")
        if plan.notes_file:
            edit(Path(root) / plan.notes_file, r"\A.*", f"# {plan.title}")


def prepare(versions, directory, wot_pin, env):
    source = directory / "source"
    source.mkdir(parents=True)
    copy_checkout(ROOT, source)
    set_versions(source, versions, wot_pin)
    for name in ("modpoll", "modsim"):
        pin = release.wot_version(name, source)
        if pin != versions[0]:
            raise RuntimeError(f"{name} needs modpoll-wot=={pin}, not {versions[0]}")
    run("uv", "lock", cwd=source, env=env)
    for plan in plan_set(versions, [], ""):
        release.check_version(plan.tag, source)
        if plan.stable and not wot_pin:
            problems = release.tree_problems(plan, source)
            if problems:
                raise RuntimeError(f"{plan.tag}: " + "; ".join(problems))
    return source


def describe(plan):
    marks = [
        "stable" if plan.stable else "preview",
        "pre-release" if plan.prerelease else "normal release",
        "Latest" if plan.latest else 'not "Latest"',
    ]
    return "\n".join(
        [
            plan.tag,
            f"  title:         {plan.title}",
            f"  marks:         {', '.join(marks)}",
            f"  text:          {plan.notes_file or plan.notes}",
            f"  files:         {', '.join(plan.files)}",
            f"  Docker tags:   {', '.join(plan.image_tags) or 'none'}",
            f"  documentation: {', '.join(plan.docs_paths) or 'none'}",
        ]
    )


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def install_and_read(plans, directory, env):
    """Build the packages, install them together from a local index and read a simulated device."""
    source, index = directory / "source", directory / "index"
    for plan in plans:
        dist = index / plan.package
        run(
            *("uv", "build", "--no-sources", "--package", plan.package),
            *("--out-dir", dist),
            cwd=source,
            env=env,
        )
        built = sorted(release.local_artifacts(dist))
        if built != sorted(plan.files):
            raise RuntimeError(f"expected {sorted(plan.files)}, built {built}")
        links = "".join(f'<a href="{name}">{name}</a>\n' for name in built)
        (dist / "index.html").write_text(links, encoding="utf-8")
    venv = directory / "venv"
    run("uv", "venv", "--python", sys.executable, venv, env=env)
    # uv takes a package only from the first index that has it, so these three never come from PyPI.
    run(
        *("uv", "pip", "install", "--python", venv / "bin/python"),
        *("--index", index.as_uri()),
        *(f"{plan.package}=={plan.version}" for plan in plans),
        cwd=directory,
        env=env,
    )
    code = (
        "import sys; sys.path.append(sys.argv[1]); import offline_check as check; "
        "check.PORT, check.LIMIT = int(sys.argv[2]), 60; check.exercise()"
    )
    path = f"{venv / 'bin'}{os.pathsep}{env['PATH']}"
    run(
        *(venv / "bin/python", "-I", "-c", code, source / "scripts", free_port()),
        cwd=directory,
        env={**env, "PATH": path},
    )


def build_image(plan, directory, tag, env):
    """Build the image for this platform from its Dockerfile; nothing is pushed."""
    package = release.PACKAGES[plan.package]
    source = directory / "source"
    run(
        *("docker", "build", "-f", package.path(source) / "Dockerfile"),
        *("-t", tag, source),
        env=env,
    )
    if package.image_prints:
        expected = package.image_prints.format(version=plan.version)
        publish.check_image(tag, expected, subprocess.run)


def snapshot(folder):
    """{name: digest} of the files below a folder."""
    return {
        path.relative_to(folder).as_posix(): hashlib.sha256(
            path.read_bytes()
        ).hexdigest()
        for path in folder.rglob("*")
        if path.is_file()
    }


def assemble(plans, directory, published, sphinx, env):
    """Build the site and put it into a copy of gh-pages as the releases would, then compare the tree."""
    source, html, pages = (directory / name for name in ("source", "html", "pages"))
    run(
        *(sphinx, "-W", "--keep-going", "-b", "html"),
        *("-d", directory / "doctrees", source / "site", html),
        env=env,
    )
    shutil.copytree(published, pages)
    before = snapshot(pages)
    vocabulary = publish.vocabulary_files(source)
    paths = set()
    for plan in plans:
        if plan.docs_paths:
            publish.assemble_docs(html, pages, plan.docs_paths, vocabulary)
            paths.update(plan.docs_paths)
    after, built = snapshot(pages), snapshot(html)

    def below(tree, prefix):
        return {
            k.removeprefix(prefix): v for k, v in tree.items() if k.startswith(prefix)
        }

    def require(holds, path):
        if not holds:
            raise RuntimeError(f"the documentation tree is wrong at {path}")

    require(below(after, "1.x/") == below(before, "1.x/"), "/1.x/")
    require(
        below(after, "v2/") == (built if "/v2/" in paths else below(before, "v2/")),
        "/v2/",
    )
    root_index = built if "/" in paths else before
    require(after.get("index.html") == root_index.get("index.html"), "/")
    if "/vocab/wot-modbus/" in paths:
        for file, name in vocabulary:
            digest = hashlib.sha256(file.read_bytes()).hexdigest()
            require(after.get(f"vocab/wot-modbus/{name}") == digest, f"/vocab/{name}")
    else:
        require(below(after, "vocab/") == below(before, "vocab/"), "/vocab/")


def extract_pages(target):
    """A copy of the published documentation, read from the checkout without changing it."""
    found = subprocess.run(
        ["git", "rev-parse", "--verify", "-q", f"{PAGES}^{{commit}}"],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
    )
    if found.returncode:
        raise RuntimeError(
            f"{PAGES} is missing: run `git fetch origin gh-pages:{PAGES}`, then repeat"
        )
    archive = target.with_suffix(".tar")
    run("git", "archive", "--output", archive, PAGES, cwd=ROOT)
    with tarfile.open(archive) as tar:
        tar.extractall(target, filter="data")


def published_releases():
    try:
        return release.fetch_releases()
    except release.UNREADABLE as exc:
        print(f"The published releases cannot be read ({exc}): planned as if none")
        return []


def timed(label, function, *arguments):
    started = time.monotonic()
    function(*arguments)
    print(f"done: {label} ({time.monotonic() - started:.0f}s)", flush=True)


def rehearse(sets, wot_pin, work, env, images):
    directories = [work / f"set{number}" for number in range(len(sets))]
    for versions, directory in zip(sets, directories):
        prepare(versions, directory, wot_pin, env)

    releases = published_releases()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    planned = [plan_set(versions, releases, now) for versions in sets]
    for plans in planned:
        print(f"\n== release of {' / '.join(plan.version for plan in plans)} ==")
        for plan in plans:
            print(describe(plan))
    print("\nKnown reading errors (only a real stable release is refused for them):")
    errors = release.reading_errors(ROOT, release.get_json)
    print(release.format_conditions([errors]), flush=True)

    published = work / "gh-pages"
    extract_pages(published)
    docs = {**env, "UV_PROJECT_ENVIRONMENT": str(work / "docs-env")}
    run(
        *("uv", "sync", "--quiet", "--locked", "--only-group", "docs"),
        *("--python", "3.14"),
        cwd=directories[0] / "source",
        env=docs,
    )
    sphinx = work / "docs-env/bin/sphinx-build"

    jobs = []
    for number, (plans, directory) in enumerate(zip(planned, directories)):
        name = " / ".join(plan.version for plan in plans)
        jobs.append(
            (f"{name}: install and read", install_and_read, plans, directory, env)
        )
        jobs.append(
            (
                f"{name}: documentation",
                assemble,
                plans,
                directory,
                published,
                sphinx,
                env,
            )
        )
        for plan in plans:
            if release.PACKAGES[plan.package].image:
                tag = f"{plan.package}-rehearsal:{os.getpid()}-{number}"
                images.append(tag)
                jobs.append(
                    (
                        f"{name}: {plan.package} image",
                        build_image,
                        plan,
                        directory,
                        tag,
                        env,
                    )
                )
    with ThreadPoolExecutor(HEAVY_AT_ONCE) as pool:
        futures = [pool.submit(timed, *job) for job in jobs]
        try:
            for future in as_completed(futures):
                future.result()
        except BaseException:
            pool.shutdown(cancel_futures=True)
            raise


def checkout_status():
    return subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "versions",
        nargs="*",
        help="versions of modpoll-wot, modpoll and modsim; three more rehearse a second set "
        f"(default {' '.join(DEFAULT)})",
    )
    parser.add_argument(
        "--wot-pin",
        help="pin this modpoll-wot version in modpoll and modsim instead, to see the rehearsal fail",
    )
    args = parser.parse_args(argv)
    versions = tuple(args.versions) or DEFAULT
    if len(versions) % 3:
        parser.error("give three versions for each set")
    sets = [versions[start : start + 3] for start in range(0, len(versions), 3)]

    # Termination must still remove the temporary files and images.
    signal.signal(signal.SIGTERM, lambda number, frame: sys.exit(128 + number))
    started = time.monotonic()
    images = []
    try:
        for name in [name for name in os.environ if name.startswith("GIT_")]:
            del os.environ[name]
        before = checkout_status()
        for one in sets:
            plan_set(one, [], "")  # refuses a version a package cannot release
        keep = {
            "UV_CACHE_DIR": run("uv", "cache", "dir").strip(),
            "UV_PYTHON_INSTALL_DIR": run("uv", "python", "dir").strip(),
        }
        if "DOCKER_HOST" not in os.environ and shutil.which("docker"):
            # The empty Docker configuration has no context: keep the daemon the current one names.
            endpoint = "{{.Endpoints.docker.Host}}"
            keep["DOCKER_HOST"] = run(
                "docker", "context", "inspect", "-f", endpoint
            ).strip()
        with tempfile.TemporaryDirectory(prefix="modpoll-rehearsal.") as folder:
            work = Path(folder)
            env = safe_environment(os.environ, work, keep)
            os.environ.clear()
            os.environ.update(env)
            try:
                rehearse(sets, args.wot_pin, work, env, images)
            finally:
                for tag in images:
                    subprocess.run(["docker", "rmi", tag], capture_output=True)
        if checkout_status() != before:
            raise RuntimeError("the checkout changed during the rehearsal")
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f"rehearsal failed: {exc}", file=sys.stderr)
        return 1
    print(
        f"\nThe rehearsal passed in {time.monotonic() - started:.0f}s. Nothing was published."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
