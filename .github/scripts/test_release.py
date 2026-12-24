"""The release checks every package's release workflow runs (.github/scripts/release.py)."""

import hashlib
import importlib.util
import io
import itertools
from pathlib import Path
import re
import shutil
import urllib.error

import pytest
import yaml

spec = importlib.util.spec_from_file_location(
    "release", Path(__file__).with_name("release.py")
)
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)

WORKFLOWS = release.ROOT / ".github/workflows"


def expand(key, job):
    """The names of one job, with matrix values expanded."""
    name = job.get("name", key)
    matrix = job.get("strategy", {}).get("matrix", {})
    rows = (
        matrix.get("include")
        or [
            dict(zip(matrix, values))
            for values in itertools.product(
                *(v for v in matrix.values() if isinstance(v, list))
            )
        ]
        or [{}]
    )
    for row in rows:
        expanded = name
        for field, value in row.items():
            expanded = expanded.replace("${{ matrix.%s }}" % field, str(value))
        yield expanded


def checks_of(path):
    """(check name, job key) for every check run a workflow produces. A job that calls a workflow of this
    repository produces that workflow's checks as `<job name> / <called job name>`."""
    for key, job in yaml.safe_load(path.read_text())["jobs"].items():
        for name in expand(key, job):
            if job.get("uses", "").startswith("./.github/workflows/"):
                called = release.ROOT / job["uses"]
                for inner, _ in checks_of(called):
                    yield f"{name} / {inner}", key
            elif "uses" not in job:
                yield name, key


def job_names():
    """Every check name the repository's workflows produce, with the workflow producing it."""
    return [
        (name, path.name)
        for path in sorted(WORKFLOWS.glob("*.yml"))
        for name, _ in checks_of(path)
    ]


def test_job_names_are_unique_across_workflows():
    # The guard finds checks by name; a second job with the same name could stand in for it.
    seen = {}
    for name, workflow in job_names():
        assert name not in seen, f"{name!r} in both {seen.get(name)} and {workflow}"
        seen[name] = workflow


@pytest.mark.parametrize("package", sorted(release.PACKAGES))
def test_the_release_runs_check_full_before_publishing(package):
    # The guard requires the release gate of the package's own release workflow: check:full on the
    # release commit, run by the release itself rather than by pushes to v2.
    workflow = WORKFLOWS / f"{package}-release.yml"
    produced = dict(checks_of(workflow))
    checks = release.PACKAGES[package].checks
    assert checks <= produced.keys()
    assert f"{package} release gate / check:full" in checks
    assert f"{package} release conditions / conditions" in checks
    assert "${{" not in " ".join(checks)
    needs = yaml.safe_load(workflow.read_text())["jobs"]["publish"]["needs"]
    assert {produced[name] for name in checks} <= set(
        [needs] if isinstance(needs, str) else needs
    )


def test_docs_publish_runs_only_for_a_release_tag():
    # Without a tag, the reusable docs workflow must publish nothing: an empty ref would check out the
    # default branch and replace /v2/ on gh-pages with its build.
    jobs = yaml.safe_load((WORKFLOWS / "docs.yml").read_text())["jobs"]
    assert jobs["publish"]["if"] == "${{ inputs.tag }}"


def test_the_check_workflow_names_the_release_branch():
    # GitHub allows no expression in a branch filter, so check.yml repeats the setting.
    workflow = yaml.safe_load((WORKFLOWS / "check.yml").read_text())
    branch = release.release_branch()
    assert workflow[True]["pull_request"]["branches"] == [branch, "main"]
    assert workflow["jobs"]["check"]["if"] == f"github.base_ref == '{branch}'"
    assert workflow["jobs"]["check-full"]["if"] == f"github.base_ref != '{branch}'"


def test_the_documentation_shares_the_lock_of_the_1x_release_flow():
    # The 1.x flow on main writes back a whole copy of gh-pages in the group `modpoll-pages`.
    job = yaml.safe_load((WORKFLOWS / "docs.yml").read_text())["jobs"]["publish"]
    assert job["concurrency"] == {
        "group": "modpoll-pages",
        "queue": "max",
        "cancel-in-progress": False,
    }


def test_modsim_is_also_accepted_on_every_operating_system():
    checks = release.PACKAGES["modsim"].checks
    for system in ("ubuntu-latest", "macos-latest", "windows-latest"):
        assert f"modsim release single-device / single-device ({system})" in checks


def test_tags_name_their_package_and_a_version_it_releases():
    assert release.parse_tag("modpoll-v2.0.0a12")[::2] == ("modpoll", "2.0.0a12")
    assert release.parse_tag("modsim-v2.0.0a14")[::2] == ("modsim", "2.0.0a14")
    # The longest package name wins: this is modpoll-wot, not modpoll.
    assert release.parse_tag("modpoll-wot-v0.7.0a1")[::2] == ("modpoll-wot", "0.7.0a1")
    assert release.parse_tag("modpoll-wot-v1.0.0")[::2] == ("modpoll-wot", "1.0.0")
    assert release.parse_tag("modpoll-v2.0.0")[::2] == ("modpoll", "2.0.0")
    for tag in (
        "v2.0.0a12",
        "modpoll-v1.6.2",
        "modsim-v1.0.2",
        "modsim-v2.0.0a1-extra",
        "other-v1.0.0",
    ):
        with pytest.raises(ValueError):
            release.parse_tag(tag)


def test_the_tag_must_match_the_package_metadata():
    for name, package in release.PACKAGES.items():
        version = release.tomllib.loads(
            (package.path() / "pyproject.toml").read_text()
        )["project"]["version"]
        assert release.check_version(f"{name}-v{version}")[::2] == (name, version)
    with pytest.raises(ValueError, match="declares version"):
        release.check_version("modsim-v2.9.9a1")


def test_modsim_must_also_declare_the_version_in_its_module(tmp_path):
    package = release.PACKAGES["modsim"]
    target = package.path(tmp_path)
    (target / "modsim").mkdir(parents=True)
    shutil.copy(package.path() / "pyproject.toml", target)
    version = release.tomllib.loads((target / "pyproject.toml").read_text())["project"][
        "version"
    ]
    (target / package.module).write_text('__version__ = "2.0.0a1"\n')
    with pytest.raises(ValueError, match="modsim/__init__.py"):
        release.check_version(f"modsim-v{version}", tmp_path)
    (target / package.module).write_text(f'__version__ = "{version}"\n')
    release.check_version(f"modsim-v{version}", tmp_path)


def run(name, run_id, conclusion="success", sha="abc"):
    return {"name": name, "id": run_id, "conclusion": conclusion, "head_sha": sha}


def test_every_required_check_must_have_succeeded_on_the_commit():
    package = release.PACKAGES["modsim"]
    names = sorted(package.checks)
    passing = [run(name, index) for index, name in enumerate(names)]
    release.require_checks(package, passing, "abc")
    with pytest.raises(ValueError, match=re.escape(names[0])):
        release.require_checks(package, passing[1:], "abc")
    with pytest.raises(ValueError, match="lacks successful checks"):
        release.require_checks(package, passing, "other")
    # The newest run of a name decides: a later failure is not hidden by an earlier success,
    # and a later success after a failure is accepted.
    with pytest.raises(ValueError, match=re.escape(names[0])):
        release.require_checks(package, passing + [run(names[0], 99, "failure")], "abc")
    retried = passing[:-1] + [
        run(names[-1], 50, "failure"),
        run(names[-1], 51),
    ]
    release.require_checks(package, retried, "abc")


def not_found():
    return urllib.error.HTTPError(
        "https://pypi.org", 404, "Not Found", {}, io.BytesIO()
    )


def test_pypi_holds_nothing_or_exactly_the_built_files(tmp_path):
    (tmp_path / "pkg-1.0-py3-none-any.whl").write_bytes(b"wheel")
    (tmp_path / "pkg-1.0.tar.gz").write_bytes(b"sdist")
    local = release.local_artifacts(tmp_path)

    def missing(url):
        raise not_found()

    assert release.missing_files("pkg", "1.0", local, fetch=missing) == sorted(local)
    published = {
        "urls": [{"filename": n, "digests": {"sha256": d}} for n, d in local.items()]
    }
    assert release.missing_files("pkg", "1.0", local, fetch=lambda url: published) == []
    # An upload that broke off after the first file continues with the other one.
    first = {"urls": published["urls"][:1]}
    assert release.missing_files("pkg", "1.0", local, fetch=lambda url: first) == [
        published["urls"][1]["filename"]
    ]
    other = {"urls": [{"filename": "pkg-1.0.tar.gz", "digests": {"sha256": "0" * 64}}]}
    with pytest.raises(ValueError, match="other files"):
        release.missing_files("pkg", "1.0", local, fetch=lambda url: other)
    (tmp_path / "pkg-1.0-py3-none-any.whl").unlink()
    with pytest.raises(ValueError, match="one wheel and one sdist"):
        release.local_artifacts(tmp_path)


def test_waiting_retries_only_what_pypi_does_not_serve_yet():
    answers = iter([None, not_found(), "ready"])

    def fetch():
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    clock = itertools.count()
    assert (
        release.wait_for(
            fetch, "x", 100, sleep=lambda s: None, clock=lambda: next(clock)
        )
        == "ready"
    )

    def refused():
        raise urllib.error.HTTPError(
            "https://pypi.org", 403, "Forbidden", {}, io.BytesIO()
        )

    with pytest.raises(urllib.error.HTTPError, match="403"):
        release.wait_for(refused, "x", 100, sleep=lambda s: None)
    with pytest.raises(TimeoutError):
        release.wait_for(lambda: None, "x", 0, sleep=lambda s: None, clock=lambda: 1)


def test_a_downloaded_wheel_must_match_pypis_digest(tmp_path):
    content = b"the wheel"
    item = {
        "filename": "pkg-1.0-py3-none-any.whl",
        "url": "https://files.example/pkg.whl",
        "digests": {"sha256": hashlib.sha256(content).hexdigest()},
    }
    data = {"urls": [item]}
    saved = release.download_wheel(
        "pkg", "1.0", tmp_path, fetch=lambda url: data, read=lambda: content
    )
    assert saved.read_bytes() == content
    with pytest.raises(ValueError, match="SHA-256"):
        release.download_wheel(
            "pkg", "1.0", tmp_path, fetch=lambda url: data, read=lambda: b"tampered"
        )
