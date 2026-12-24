"""The release rehearsal. `check:full` runs a complete one; these cover what needs no build or container."""

import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / ".github/scripts")]
import rehearse_release as rehearsal  # noqa: E402
import release  # noqa: E402

STABLE = ("1.0.0", "2.0.0", "2.0.0")
PREVIEW = ("1.1.0a1", "2.1.0a1", "2.1.0a1")


def git_status():
    return subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT)


@pytest.mark.parametrize("versions", [STABLE, PREVIEW])
def test_the_prepared_copy_has_the_versions_of_the_set(tmp_path, versions):
    rehearsal.copy_checkout(ROOT, tmp_path)
    rehearsal.set_versions(tmp_path, versions)

    for plan in rehearsal.plan_set(versions, [], "2030-01-01T00:00:00Z"):
        release.check_version(plan.tag, tmp_path)
        if plan.stable:
            assert release.tree_problems(plan, tmp_path) == []
    for name in ("modpoll", "modsim"):
        assert release.wot_version(name, tmp_path) == versions[0]


def test_each_plan_counts_the_releases_before_it():
    wot, modpoll, modsim = rehearsal.plan_set(STABLE, [], "2030-01-01T00:00:00Z")

    assert (wot.package, modpoll.package, modsim.package) == rehearsal.ORDER
    assert modpoll.latest
    assert modpoll.image_tags == ("2.0.0", "2.0", "2", "latest")
    assert modsim.docs_paths == ("/", "/v2/")


def test_the_environment_keeps_nothing_that_can_publish(tmp_path):
    secrets = (
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "UV_PUBLISH_TOKEN",
        "TWINE_PASSWORD",
        "PYPI_TOKEN",
        "ACTIONS_ID_TOKEN_REQUEST_TOKEN",
        "DOCKER_AUTH_CONFIG",
        "SSH_AUTH_SOCK",
    )
    environment = rehearsal.safe_environment(
        {**{name: "secret" for name in secrets}, "PATH": "/bin", "HOME": "/me"},
        tmp_path,
        {},
    )

    assert not set(secrets) & set(environment)
    assert environment["PATH"] == "/bin"
    for name in ("HOME", "DOCKER_CONFIG", "GH_CONFIG_DIR"):
        assert Path(environment[name]).parent == tmp_path
        assert list(Path(environment[name]).iterdir()) == []


def test_a_wrong_pin_between_the_packages_fails_and_changes_nothing(tmp_path):
    before = git_status()
    result = subprocess.run(
        [sys.executable, "scripts/rehearse_release.py", "--wot-pin", "0.9.9"],
        cwd=ROOT,
        env={**os.environ, "UV_OFFLINE": "1", "TMPDIR": str(tmp_path)},
        capture_output=True,
        text=True,
    )

    assert result.returncode == 1
    assert "modpoll-wot==0.9.9" in result.stderr
    assert git_status() == before
    assert list(tmp_path.glob("modpoll-rehearsal.*")) == []


def test_a_missing_gh_pages_reference_says_how_to_get_it(tmp_path, monkeypatch):
    monkeypatch.setattr(rehearsal, "PAGES", "refs/remotes/origin/no-such-branch")

    with pytest.raises(RuntimeError, match="git fetch origin gh-pages:"):
        rehearsal.extract_pages(tmp_path / "pages")
